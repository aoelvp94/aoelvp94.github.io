---
title: "Tu orquestador ya sabe lanzar pods"
date: 2026-12-29
lang: es
tags: [Airflow, Kubernetes, Airbyte, Costos]
series: ingestion-pods
series_order: 1
translation: orchestrator-pods
excerpt: "Hace un tiempo me puse a mirar qué hace Airbyte por abajo cuando corre un sync en Kubernetes. En realidad es bastante simple: levanta un pod con el conector de origen, el de destino y un proceso que los coordina, mueve los datos y cuando termina el pod desaparece."
draft: false
---

Hace un tiempo me puse a mirar qué hace Airbyte por abajo cuando corre un sync en Kubernetes. En realidad es bastante simple: levanta un pod con el conector de origen, el de destino y un proceso que los coordina (más algunos pods cortos de *check* y *discover*), mueve los datos y cuando termina el pod desaparece.

O sea que el trabajo de mover filas ya corre adentro de un pod efímero. Todo el resto de la plataforma queda prendido las 24 horas para decidir cuándo lanzarlo, reintentarlo si se cae y mostrarte en una pantalla cómo salió. Si en tu equipo ya operan Airflow, la verdad es que ya tienen algo prendido haciendo exactamente eso.

## Lo que cuesta tenerlo aparte

Para no hablar en el aire, levanté un Airbyte OSS 2.5.0 en local (con `abctl` sobre `kind`) y lo medí en reposo, sin ningún sync corriendo. Entre sus 9 pods se llevaba unos 3 GB de memoria (3.004 MB de mediana), y si sumás los 0,6 GB (638 MB) del Kubernetes alrededor llegás a unos 3,6 GB antes de mover una sola fila.

```chart
title: Memoria en reposo (Airbyte OSS 2.5.0 + kind)
max: 3642
bars:
  - label: Pods Airbyte · 3.004 MB
    value: 3004
  - label: Kubernetes · 638 MB
    value: 638
    color: gray
note: Total ≈ 3,6 GB
```

En AWS, la instancia común más chica donde eso entra con algo de aire es una de 8 GiB. Una `m7g.large` en `us-east-1` sale 0,0816 USD por hora *on-demand*, o sea alrededor de 60 dólares al mes (59,57 USD/mes, precio verificado el 28 de diciembre de 2026) [1]. Y eso es solo el cómputo base (asumiendo que Airflow ya lo tenés andando): falta el disco y los backups de su base interna, alta disponibilidad y las horas de mantenerlo al día.

Igual, siendo honesto, lo que más pesa en el día a día ni siquiera son esos 60 dólares. Es tener dos schedulers, dos lugares donde ir a buscar logs cuando algo falla a la mañana, dos juegos de credenciales y dos calendarios de updates. Encima, casi siempre terminás metiendo un sensor en Airflow esperando a que la plataforma de ingesta avise que terminó para recién ahí correr dbt.

También pesa el costo operativo cuando salta un incidente de seguridad. Cualquier plataforma de ingesta prendida las 24 horas es otra UI web, otra API y otra base interna guardando credenciales de tus bases de origen y tus warehouses. Solo en Airbyte OSS autogestionado, a fines de 2026 aparecieron un RCE crítico en el Connector Builder (`GHSA-g35w-6r6v-h4r7`, corregido en 2.2.0 [2] y reportado como explotado en producción [3]) y un aviso el 25 de noviembre de 2026 por imágenes comprometidas de la plataforma 2.5 y de conectores capaces de exfiltrar credenciales, donde se pausaron las descargas en Docker Hub hasta republicar imágenes limpias y se pidió a los equipos afectados actualizar a 2.6.0 y rotar de inmediato todas las credenciales expuestas [4]. Cualquier herramienta puede tener incidentes de seguridad, y justo por eso pesa tanto: cuando una plataforma de ingesta aparte frena por parches de emergencia, rotación de credenciales y upgrades, la ingesta se detiene para todos hasta volver a levantar todo limpio, en lugar de quedar dentro del mismo orquestador que ya asegurás.

## Correr el sync como una task más

Si movés el sync al orquestador, deja de ser una plataforma aparte y pasa a ser una task. Corre en su propio pod con el CPU y la memoria que le pedís, y cuando termina no queda nada ocupando RAM. Los reintentos, las alertas y las dependencias aguas abajo quedan en el mismo lugar que ya usás para todo lo demás.

Si no vivís adentro de Airflow todos los días, estas son las piezas que se hacen cargo de lo que antes hacía la plataforma de ingesta:

| Componente | Qué es | Qué reemplaza |
| --- | --- | --- |
| Transfer Operator | Una task de Airflow dedicada a mover datos de un origen a un destino. | La definición del sync de la plataforma. |
| KubernetesPodOperator | Levanta un pod de Kubernetes aislado y efímero, con su propia imagen, dependencias y límites de CPU y RAM, y lo borra cuando termina la corrida. | El pod efímero de sync de Airbyte. |
| Airflow Plugin | Una extensión que se carga adentro del mismo Airflow para sumar vistas propias o controles operativos, como un panel de ingestas con filas, duraciones y cursors. | La pantalla de la plataforma de ingesta aparte. |
| Connections / Secrets Backend | Donde Airflow ya guarda y resuelve de forma centralizada las credenciales de orígenes y destinos. | La base interna de credenciales de la plataforma aparte. |

En Airflow ni siquiera necesitás un operador raro para esto. Si tenés `KubernetesExecutor` habilitado, elegís task por task cuál va en pod. En el prototipo que armé, una task generada se ve así (y el mismo esquema sirve con cualquier operador de Airflow):

```python
HookContractTransfer(  # operador propio que mueve datos en streaming; sirve igual con cualquier operador
    task_id="orders",
    ...,
    executor="KubernetesExecutor",
    executor_config=POD_OVERRIDE,  # 250m de CPU, 512Mi de memoria
)
```

Lo probé en un cluster `kind` local: cada task levantó su pod con los recursos que declaró (`250m` de CPU y `512Mi` de memoria) y arrancó en un segundo o menos (con la imagen ya cargada en el nodo).

Adentro de ese pod efímero además podés elegir la pieza más simple que sirva para cada origen. En vez de pagar, parchar y mantener otra plataforma entera prendida las 24 horas, el pod de la task puede usar los SDKs oficiales de cada proveedor, librerías livianas como `dlt` o lógica de transferencia más simple hecha a medida, reutilizando los mismos secretos, permisos y despliegues que ya tenés en el orquestador.

La objeción habitual es el mantenimiento. Durante mucho tiempo, pagar una plataforma de ingesta aparte también era una forma de no tener que mantener conectores, sus dependencias y cada cambio de una API o una base de datos. Con un ciclo de desarrollo agéntico (Agentic Development Lifecycle, ADLC), ese mantenimiento se vuelve bastante más liviano. Agentes y skills reutilizables pueden generar o actualizar los pods de transferencia y los DAGs, instalar o ajustar dependencias cuando un origen las necesita, revisar el changelog de una API o de una base cuando cambia algo aguas arriba, y correr los chequeos de paridad antes de desplegar un cambio.

## Cuándo no vale la pena cambiar

Hay tres casos bastante claros donde yo dejaría todo como está:

- Si hoy no tenés un orquestador corriendo, no estás sacando una plataforma de encima sino cambiando una por otra.
- Si casi todo lo que ingerís viene de APIs de SaaS, el valor real de una plataforma de ingesta está en su catálogo de conectores y en mantenerlos cuando una API cambia.
- Si las conexiones las arma gente que no escribe código, una pantalla para configurar orígenes y mirar si el sync salió bien vale muchísimo, y un archivo en un repo no reemplaza eso.

Ahora, si la mayor parte de lo que movés son bases de datos y ya tenés Airflow en producción, ahí sí tiene sentido sentarse a hacer la cuenta.

Eso sí, levantar el pod desde Airflow es la parte fácil. Donde se pone interesante (y donde aparecieron casi todos los bugs) es adentro del pod cuando algo se corta a la mitad. Eso lo cuento en [Qué tiene que hacer un pod para reemplazar un sync](/blog/que-tiene-que-hacer-un-pod-para-reemplazar-un-sync/).

## Referencias

- [1] [Amazon EC2 On-Demand Pricing](https://aws.amazon.com/ec2/pricing/on-demand/) — AWS (precio de `m7g.large` Linux en `us-east-1`, verificado el 28 de diciembre de 2026).
- [2] [Remote code execution via Connector Builder custom components when unsafe code is disabled (`GHSA-g35w-6r6v-h4r7`)](https://github.com/airbytehq/airbyte/security/advisories/GHSA-g35w-6r6v-h4r7) — Airbyte GitHub Security Advisories, 17 de octubre de 2026.
- [3] [JVN#12040144: Airbyte vulnerable to arbitrary code execution](https://jvn.jp/en/jp/JVN12040144/index.html) — JPCERT/CC (Japan Vulnerability Notes), 4 de noviembre de 2026.
- [4] [Security advisory for open-source users: Java4Shell fix & compromised images](https://airbyte.com/blog/advisory-for-open-source) — Airbyte, 25 de noviembre de 2026 (actualizado el 26 de noviembre de 2026).
