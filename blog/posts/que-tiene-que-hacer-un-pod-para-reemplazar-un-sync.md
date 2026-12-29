---
title: "Qué tiene que hacer un pod para reemplazar un sync"
date: 2026-12-29
lang: es
tags: [Airflow, Kubernetes, Postgres, Confiabilidad]
series: ingestion-pods
series_order: 2
translation: pod-failures
excerpt: "La primera versión de un sync en un pod la escribís en una tarde: un SELECT en el origen, un INSERT en el destino y listo. Anda bárbaro hasta el día en que el pod se cae a mitad de camino."
draft: false
---

La primera versión de un sync en un pod la escribís en una tarde: un `SELECT` en el origen, un `INSERT` en el destino y listo. Anda bárbaro hasta el día en que el pod se cae a mitad de camino.

Para que un sync incremental sirva de verdad, después de cualquier corte la tabla tiene que quedar exactamente igual que si no hubiera pasado nada. *(Si querés leer primero por qué me puse a probar esto, está en [Tu orquestador ya sabe lanzar pods](/blog/tu-orquestador-ya-sabe-lanzar-pods/).)*

## El orden importa

Cada corrida tiene que respetar tres pasos en este orden:

1. Leer el estado anterior para saber hasta dónde llegó el último sync (por ejemplo, el último `updated_at`).
2. Leer desde ese punto y escribir los datos en el destino.
3. Guardar el estado nuevo, recién cuando los datos ya quedaron publicados.

Como el pod desaparece apenas termina, no puede guardar nada adentro. El cursor tiene que vivir afuera, ya sea en una tabla chica de tu base o en el store de estado del orquestador (en Airflow 3.4 lo guardé en el estado de los *assets*).

Si das vuelta los pasos 2 y 3, perdés filas sin que nadie se entere. Si guardás el cursor antes de publicar y el pod muere en el medio, esas filas no vuelven más y la corrida siguiente termina en verde como si todo estuviera bien.

## Que nadie vea una tabla a medias

Para evitar lecturas a medio cargar, las filas entran primero en una tabla de staging y recién cuando están todas se publican en la tabla final dentro de una sola transacción. Si el pod se cae mientras copia, cualquiera que consulte la tabla sigue viendo la versión anterior.

Acá me comí dos bugs bien concretos antes de dejarlo prolijo:

- Al principio usaba una tabla de staging fija por stream. Cuando se cayó una corrida, se cayó también la siguiente y alguien relanzó la primera, esa primera terminó publicando lo que había dejado a medias la segunda y se perdieron filas. La tabla de staging tiene que ser única por corrida.
- El otro fue con el cursor: si alguien relanzaba una corrida vieja, pisaba el cursor nuevo con uno anterior y el sync siguiente volvía a leer datos que ya estaban cargados. El cursor nunca puede retroceder.

## El hueco entre publicar y guardar el cursor

Por más prolijo que seas, entre hacer commit en la tabla final y guardar el cursor nuevo siempre queda una ventanita mínima.

En un reintento de la misma corrida eso se puede tapar: antes de publicar, la task anota afuera (en un checkpoint de esa corrida) qué tabla de staging está por promover. Si muere y Airflow la reintenta, el reintento ve ese checkpoint y termina esa carga en lugar de arrancar otra desde cero.

Si se agotaron los reintentos y arranca una corrida nueva, vuelve a leer desde el último cursor guardado. Con deduplicación no se nota; en modo *append* quedan filas duplicadas. Es la misma garantía *at-least-once* que tiene Airbyte.

## Que la memoria no crezca con la tabla

Al pod le ponés un límite de memoria antes de saber cuánto va a crecer la tabla en seis meses. Si cargás el resultado entero en RAM antes de escribir, el día que la tabla crezca el pod muere por OOM. No queda otra que leer y escribir en streaming.

Midiendo el proceso de copia de Postgres a Postgres con `COPY`, el pico de memoria dio 156 MB con un millón de filas y 155 MB con cinco millones: la memoria en tránsito queda plana sin importar el tamaño de la tabla.

## Romperlo a propósito para ver qué pasa

Lo que más bugs sacó a la luz no fue revisar el código sino armar un script que corriera el sync y lo matara a propósito en cada punto posible (en cada query, en cada commit, en cada escritura de estado), dejara correr el reintento y después comparara la tabla resultante contra una corrida limpia. Los dos bugs de staging y cursor salieron directamente de ahí.

Primero lo corrí matando procesos en local: 6.422 cortes a mitad de camino sobre 7.079 casos entre Postgres, MySQL, S3, Delta, Iceberg y APIs, y todos recuperaron en el reintento sin perder ni repetir filas. Después llevé el sync incremental de Postgres a Postgres a pods reales en un cluster `kind` y maté 68 en pleno sync (66 contenedores con `SIGKILL` y 2 pods borrados a la fuerza). El reintento de Airflow terminó los 68 sin perder ni duplicar una fila, con una mediana de 85 segundos desde el corte hasta el cierre (60 de esos segundos son el `retry_delay` del DAG). En esa misma prueba, un millón de filas pasó por un pod con 512 MB de límite.

También corrí la misma prueba contra Airbyte OSS 2.5.0: 46 syncs cortados en Postgres a Postgres (25 en *append* y 21 en *dedup*). Airbyte tampoco pierde filas; la única diferencia apareció en *append* cuando el corte cae justo entre publicar y guardar el estado, donde su reintento repite el lote (2 casos de 25).

## El bug que recién apareció al apagar el nodo

Matar pods y contenedores no alcanza para probar Kubernetes. Faltaba apagar un nodo entero, y ahí saltó un problema bastante feo.

Armé un cluster `kind` con dos nodos worker y bajé el nodo donde estaban corriendo los syncs (primero le corté la red, después apagué la máquina). Cuando un nodo desaparece así, nadie manda un cierre de conexión TCP. Para Postgres, el cliente sigue conectado, con la transacción abierta y la tabla de staging bloqueada. Airflow detectó la caída y lanzó el reintento en el segundo nodo, pero ese reintento se quedó esperando un lock que tenía un pod que ya no existía.

En una de las pruebas el reintento seguía clavado a los 20 minutos, hasta que el script cerró la sesión muerta a mano. En otra esperó casi 10 minutos a que TCP se diera por vencido. Con los defaults de Linux, si no hay tráfico pendiente de envío, una conexión muda puede tardar más de dos horas en caerse.

Lo resolví seteando cuatro parámetros **por sesión** al abrir la conexión con Postgres para que el servidor dé de baja a un cliente mudo a los ~2 minutos: `tcp_keepalives_idle`, `tcp_keepalives_interval`, `tcp_keepalives_count` y `tcp_user_timeout`. Con eso el reintento dejó de quedar trabado y el sync se recuperó solo en poco más de 6 minutos (6 min 15–18 s): algo más de 5 minutos es lo que tarda Airflow en declarar muerta la task por defecto (`task_instance_heartbeat_timeout`, 300 s), 1 minuto es el `retry_delay`, y el reintento en sí llevó entre 4 y 6 segundos.

```chart
title: Recuperación tras pérdida de nodo
bars:
  - label: Colgado hasta kill manual · 20 min
    value: 20
  - label: Timeout TCP · ~10 min
    value: 10
    color: gray
  - label: Params por sesión · ~6 min
    value: 6
    color: green
```

Con esto queda cubierta la parte pesada de correr un sync en un pod. Si todavía no leíste el contexto de costos y cuándo conviene, está en [Tu orquestador ya sabe lanzar pods](/blog/tu-orquestador-ya-sabe-lanzar-pods/); en la tercera nota cuento [De una plataforma de ingesta a pods en tu orquestador: cómo migrar sin recargar todo](/blog/como-mudarse-sin-recargar-todo/).
