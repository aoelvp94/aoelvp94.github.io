---
title: "De una plataforma de ingesta a pods en tu orquestador: cómo migrar sin recargar todo"
date: 2026-12-29
lang: es
tags: [Airflow, Airbyte, Migración]
series: ingestion-pods
series_order: 3
translation: migration-without-reload
excerpt: "En la práctica nadie apaga su plataforma de ingesta un viernes a la tarde para prender otra cosa el lunes. Hay dashboards mirando esas tablas y hay tablas grandes que nadie tiene ganas de recargar desde cero."
draft: false
---

En la práctica nadie apaga su plataforma de ingesta un viernes a la tarde para prender otra cosa el lunes. Hay dashboards mirando esas tablas y hay tablas grandes que nadie tiene ganas de recargar desde cero.

En las dos notas anteriores conté [por qué tiene sentido mirar pods del orquestador](/blog/tu-orquestador-ya-sabe-lanzar-pods/) y [qué pasa adentro del pod cuando algo se rompe](/blog/que-tiene-que-hacer-un-pod-para-reemplazar-un-sync/). Acá va el paso a paso que armé para pasar conexiones de Airbyte a Airflow sin romper lo que ya anda.

## 1. Inventario, con salvedades

Arranqué exportando las definiciones de conexiones desde la API de Airbyte (sin contraseñas) y clasificando cada stream: qué se puede pasar directo, qué se pasa con salvedades, qué conviene dejar en Airbyte y qué no está soportado.

Las salvedades terminaron siendo lo más valioso del inventario. Enterarte antes de migrar que una columna cambia de tipo te ahorra descubrirlo el lunes cuando falla un modelo de dbt.

## 2. Generar los DAGs en vez de mantenerlos a mano

Escribir un DAG a mano no cuesta nada, pero cuando tenés cincuenta terminás con cincuenta variantes un poco distintas entre sí. Como las definiciones ya estaban en Airbyte, generar los DAGs a partir de ese export me ahorró copiar y pegar código, y además permite cambiar un timeout o una política de reintentos en un solo lugar.

Ese paso de generación es también donde entra un ciclo de desarrollo agéntico (Agentic Development Lifecycle, ADLC). En vez de mantener a mano cada DAG y sus dependencias, agentes y skills reutilizables pueden armar o actualizar los pods de transferencia y los DAGs a partir de las definiciones exportadas, instalar dependencias cuando un origen las necesita, y revisar el changelog de una API o de una base antes de sacar un cambio.

## 3. Comparar tablas, no logs

Que los dos pipelines terminen en verde no te garantiza que hayan cargado lo mismo. La única verificación que me dejó tranquilo fue poner las dos herramientas a leer el mismo origen y comparar las tablas finales fila por fila: valores, tipos, nulos y metadatos.

Con filas comunes casi siempre coincide todo. Las diferencias aparecen cuando metés casos incómodos:

- dos filas con el mismo valor de cursor, justo en el corte entre un sync y el siguiente;
- una fila que llega tarde;
- un cursor nulo;
- un `VACUUM FULL` en la tabla origen entre syncs;
- un `NaN` en una columna numérica (que de hecho me rompió un snapshot en una prueba de CDC hasta que lo arreglé).

En una comparación contra Airbyte OSS 2.5.0 con un millón de filas (1.000.005 filas, dos conexiones incrementales y dos syncs cada una, corriendo con `LocalExecutor`), las 8 comparaciones de tablas dieron exactamente igual. En la carga inicial, el pipeline nuevo tardó entre un tercio y un cuarto del tiempo y usó cerca de un décimo del CPU.

## 4. Llevarse el cursor

Para no recargar una tabla grande desde cero, hace falta llevarse el cursor. Airbyte ya guarda hasta dónde leyó cada stream y ese estado se puede sacar por API, así que el pipeline nuevo arranca desde ahí sobre las mismas tablas.

Lo probé contra un Airbyte real: Airbyte corrió los primeros 3 syncs, después el DAG de Airflow tomó la posta y corrió los 9 siguientes. Después de cada sync comparé la tabla contra un escenario donde Airbyte seguía solo: 24 comparaciones sobre 24 sin diferencias (18 después del traspaso, tanto en `append` como en `dedup`).

Esto funciona directo para streams de Postgres con cursor (`cursor_based`); si usás CDC, `xmin` o `ctid` conviene arrancar de cero. Y antes de prender el stream nuevo, apagá el viejo: dos herramientas escribiendo a la vez en la misma tabla es la forma más rápida de arruinar la migración.

## 5. Migrar de a poco, sabiendo cuándo llega el ahorro

Todo lo que no conviene mover (por ejemplo, conectores de SaaS) puede quedar en Airbyte disparado desde el mismo DAG de Airflow. Eso te da un solo lugar donde mirar desde el primer día, aunque la plataforma siga prendida.

Lo que hay que tener claro es que mientras quede un solo stream en Airbyte, la plataforma se sigue pagando igual. Recién ahorrás cuando la podés apagar del todo, así que antes de empezar conviene mirar qué streams te van a impedir dar ese paso.

## Lo que se extraña cuando apagás la UI

Cuando sacás Airbyte, lo primero que se nota que falta es la pantalla. Ahí abrís una conexión y al toque ves cuántas filas trajo cada sync, cuánto tardó y en qué cursor quedó. En Airflow eso no viene resuelto, hay que armarlo. En mi prueba lo cubrí con plugins de Airflow pensados tanto para seguir cada ingesta como para tener las mismas funciones operativas del día a día que te da una plataforma de ingesta, todo sobre herramientas open source y sin sumar costos extra de licencias ni de otra plataforma aparte. Si alguna vez hacés esta migración, no lo dejaría para el final porque la persona que miraba esa pantalla todos los días la va a pedir el primer lunes.

El otro punto antes de apagar la plataforma vieja es la metadata y el historial de corridas anteriores. Además del último cursor para seguir desde donde quedó cada stream, conviene llevarse las definiciones, los estados y el registro de syncs previos (fechas, filas movidas, duraciones y errores), ya sea importándolos a tus propias tablas y plugins de Airflow para no perder trazabilidad, o dejando al menos un dump de solo lectura por auditoría antes de dar de baja la base interna.

## Dónde quedó el experimento

Hasta acá todo corrió punta a punta en Airflow con Postgres y MySQL como orígenes hacia Postgres y S3, y de Postgres hacia Iceberg y Delta Lake. El próximo paso pendiente es validar los DAGs de BigQuery, Snowflake y Databricks contra un warehouse real.

Lo que podés esperar de este flujo es bastante concreto: las conexiones se mueven stream por stream, las tablas basadas en cursor conservan su historia en vez de recargarse, las tablas de destino coinciden con el pipeline viejo cuando las comparás fila por fila, y la operación del día a día queda en el orquestador que ya corrés. El trabajo que sigue después de la mudanza es sobre todo mantener dependencias y cambios aguas arriba, y esa es la parte que los skills y los agentes vuelven más liviana.

Si ya tenés Airflow corriendo y la mayoría de tus fuentes son bases de datos, lo que me quedó claro después de romperlo bastante es que el trabajo real no está en lanzar el pod sino en todos esos bordes: reintentos limpios, sesiones que Postgres no suelta cuando muere un nodo, cursors que no retrocedan y alguna forma de ver qué corrió sin extrañar la pantalla de Airbyte.
