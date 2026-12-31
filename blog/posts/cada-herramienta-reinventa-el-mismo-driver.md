---
title: "Cada herramienta reinventa el mismo driver: por qué ADBC y Arrow"
date: 2026-12-29
lang: es
tags: [ADBC, Apache Arrow, Airflow, Superset, dbt, Open Source]
series: "La revolución ADBC, herramienta por herramienta"
series_order: 1
translation: adbc-every-tool-same-driver
excerpt: "En el dbt Summit 2026 vi la charla de Matt Topol sobre un año construyendo drivers ADBC, y me quedé con una idea: mucho código cliente todavía mueve los datos fila por fila, y cada herramienta termina resolviendo eso por su cuenta."
draft: false
---

En el dbt Summit 2026 vi la sesión de Matt Topol, "ADBC in production: zero-copy, non-zero problems" [1][2]. Contó un año construyendo drivers ADBC en Columnar, y hubo una parte que me quedó dando vueltas. Las bases de datos se vectorizaron hace años, pero mucho del código cliente que habla con ellas todavía mueve los datos fila por fila. El resumen que publicó dbt Labs lo dice bien: los protocolos cliente orientados a filas se convirtieron, sin hacer ruido, en el verdadero cuello de botella [2].

ADBC (Arrow Database Connectivity) es un estándar neutral respecto del proveedor que le da a las aplicaciones una sola API para hablar con muchos drivers de bases de datos, y cada driver devuelve los datos en el formato columnar de Apache Arrow, en lugar de las APIs de ODBC y JDBC, en su mayoría orientadas a filas [2][3][17]. dbt v2 lo usa como capa central de comunicación de sus adapters, y Airflow, dltHub y Power BI también lo adoptaron [2]. Dos años antes, el libro de Topol todavía describía a ADBC como a la espera de ese tipo de adopción por parte de apps grandes como Airflow y dbt [17]. Si ADBC es nuevo para vos, la introducción de Hoyt Emerson recorre conexiones, cursores y carga masiva en Python [18].

Lo que me llevé de la charla tuvo menos que ver con una herramienta puntual y más con el ecosistema. Airflow, Superset, JupySQL, DBeaver y los scripts que armamos alrededor de dbt leen resultados o escriben filas, y cada uno tiene sus propios drivers, sus propias conversiones y su propia idea de cómo debería verse un resultado en memoria. Cuando uno aprende a mantener los datos en Arrow, los demás no se benefician solos. Así que arranqué lo que llamo, medio en broma, una revolución ADBC: llevar la misma idea a cada comunidad y ver dónde encaja, en vez de mirar cómo cada proyecto resuelve el mismo problema por separado.

Esta serie es la bitácora de ese trabajo.

## Dónde se va el tiempo

El patrón se repite entre herramientas. Corre una consulta, el driver decodifica el resultado en filas, el cliente convierte cada fila en objetos de Python o Java, y después la capa siguiente vuelve a convertir esos objetos en lo que necesite: un DataFrame, JSON para un navegador, filas para insertar en otro lado. Ese último paso a menudo vuelve a pasar las filas a columnas para pandas, Polars o un gráfico, así que los consumidores pagan dos veces. Con un almacén en filas como Postgres la conversión no desaparece; se mueve al driver, y por eso el `COPY` en streaming sigue apareciendo más adelante en esta serie [17].

En Superset, por ejemplo, `SupersetResultSet` normalmente se arma a partir de filas de Python, incluso cuando el motor ya puede producir una `pyarrow.Table` [4]. En Airflow, `GenericTransfer` lee con `get_records` y escribe con `insert_rows`, así que los datos pasan por listas de filas de Python entre dos bases [5]. En JupySQL, los resultados de una conexión ADBC todavía pasaban por `fetchmany()` / `fetchall()` y se convertían en filas de Python antes de que corriera `.PolarsDataFrame()` [6].

Cada conversión cuesta CPU y memoria, y el costo crece con la cantidad de filas y columnas. Con Arrow, el resultado llega en columnas, en un formato que pandas, Polars, DuckDB y muchas otras librerías pueden leer directamente.

## En qué trabajé

En los últimos dos meses armé prototipos y benchmarks en varios lugares, y llevé algunos upstream:

- **Airflow.** Cambié `AdbcHook.insert_rows` para que use por default la carga masiva del driver. Se mergeó y salió en el provider apache-arrow 0.2.0 [7][8]. También comparé ADBC contra libpq y ODBC en operadores de transferencia [9].
- **Superset.** Propuse el SIP-242, un camino Arrow opcional desde los motores de consulta hasta el navegador [10], y abrí el primer PR de implementación, que arma `SupersetResultSet` desde Arrow [11].
- **JupySQL.** Abrí un issue y un PR para que los resultados de `%sql` sobre conexiones ADBC se lean como record batches de Arrow [6][12].
- **DBeaver.** Armé un prototipo de plugin de fuente de datos ADBC en Java y lo comparé contra JDBC [13].
- **dbt.** Comparé las formas de cargar datos crudos antes de `dbt build`, incluida la carga con ADBC [14].
- **arrow-adbc.** Reporté que el driver de PostgreSQL del wheel para macOS se compila sin optimización [15].

## ADBC es una opción entre varias

Trabajando en estas herramientas aprendí que ADBC es un buen default para mover datos entre sistemas, y que cada motor igual tiene su propio camino rápido. El `read_parquet` propio de DuckDB carga más rápido que la carga con ADBC hacia DuckDB [14]. Para mover datos de Postgres a Postgres, en otro proyecto vi que el `COPY` de Postgres en streaming le ganó a ADBC, tanto en CPU como en memoria. En parte es porque el driver ADBC de PostgreSQL también lee los resultados con `COPY`, y hay margen para hacerlo más rápido; un maintainer de ADBC lo dijo así en un issue de Airflow [16].

Así que la pregunta interesante en cada herramienta es dónde ocurre la conversión a filas y si Arrow puede saltearla, y la respuesta depende del driver, de los tipos y de lo que la herramienta hace después con los datos.

## La instalación de los drivers también se puede compartir

Cada herramienta también tiene su propia forma de llevar los drivers a una máquina. Columnar tiene una herramienta de línea de comandos que puede reemplazar eso, `dbc`: corrés algo como `dbc install postgresql`, y registra el driver con un manifiesto de driver ADBC [19][20]. Una herramienta que busca los drivers a través del driver manager de ADBC puede después abrirlo por nombre, por ejemplo con `driver="postgresql"` en Python [20]. Algunos de los drivers disponibles con `dbc`, como el de Teradata, necesitan una licencia [19].

## El resto de la serie

- [Parte 2: Airflow ya tenía AdbcHook. Solo que no usaba la carga masiva](airflow-ya-tenia-adbchook.md)
- [Parte 3: De filas a Arrow al leer: Superset, JupySQL y DBeaver](de-filas-a-arrow-al-leer.md)
- [Parte 4: Qué dicen realmente los benchmarks, y qué sigue abierto upstream](que-dicen-realmente-los-benchmarks.md)

## Referencias

- [1] [ADBC in production: zero-copy, non-zero problems](https://www.youtube.com/watch?v=ZRYPAtL-Q5I) — Matt Topol, sesión breakout del dbt Summit 2026 (dbt Labs en YouTube).
- [2] [What a year of building ADBC drivers taught Columnar about zero-copy's non-zero problems](https://www.getdbt.com/blog/columnar-adbc-drivers-zero-copy-lessons) — dbt Labs, Daniel Poppy, 27 de octubre de 2026.
- [3] [Documentación de ADBC](https://arrow.apache.org/adbc/) — Apache Arrow.
- [4] [aoelvp94/superset-adbc-arrow-demo](https://github.com/aoelvp94/superset-adbc-arrow-demo) — prototipo de un camino de resultados nativo en Arrow para Superset.
- [5] [Código de GenericTransfer, apache/airflow](https://github.com/apache/airflow/blob/main/providers/common/sql/src/airflow/providers/common/sql/operators/generic_transfer.py) — lee con `get_records` y escribe con `insert_rows`.
- [6] [ploomber/jupysql#1083: Add Arrow-native results for ADBC DBAPI connections](https://github.com/ploomber/jupysql/issues/1083) — issue, 16 de noviembre de 2026.
- [7] [apache/airflow#76363: Use bulk ingest in AdbcHook.insert_rows when fast_executemany is set](https://github.com/apache/airflow/pull/76363) — mergeado el 3 de noviembre de 2026.
- [8] [Changelog de apache-airflow-providers-apache-arrow](https://airflow.apache.org/docs/apache-airflow-providers-apache-arrow/stable/changelog.html) — 0.2.0, 9 de noviembre de 2026.
- [9] [aoelvp94/airflow-adbc-vs-odbc-bench](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) — benchmarks de carga masiva y transferencias con AdbcHook vs OdbcHook en Airflow.
- [10] [SIP-242: An opt-in Apache Arrow path from query engines to the browser](https://github.com/apache/superset/discussions/48023) — discusión de Apache Superset.
- [11] [apache/superset#46353: feat(db): add opt-in Arrow ingest via SupersetResultSet.from_arrow](https://github.com/apache/superset/pull/46353) — pull request.
- [12] [ploomber/jupysql#1084: Read ADBC DBAPI results as Arrow record batches](https://github.com/ploomber/jupysql/pull/1084) — pull request, 16 de noviembre de 2026.
- [13] [aoelvp94/dbeaver-adbc-demo](https://github.com/aoelvp94/dbeaver-adbc-demo) — prototipo de plugin de DBeaver para ADBC.
- [14] [aoelvp94/dbt-adbc-ingestion-bench](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/tree/04-results-and-readme) — benchmark de formas de carga para dbt (README y resultados en la rama `04-results-and-readme`).
- [15] [apache/arrow-adbc#5183: PostgreSQL driver in the macOS wheel is built without optimization](https://github.com/apache/arrow-adbc/issues/5183) — issue, 25 de diciembre de 2026.
- [16] [apache/airflow#77606: Idea: streaming COPY-based transfer operator for PostgreSQL → PostgreSQL](https://github.com/apache/airflow/issues/77606) — ver el comentario de zeroshade del 2 de diciembre de 2026 sobre mejoras de COPY en el driver ADBC de PostgreSQL.
- [17] Matthew Topol, *In-Memory Analytics with Apache Arrow*, 2nd ed., Packt, 2024, cap. 8, pp. 265–269; cap. 12, p. 369.
- [18] [ADBC: An Intro to NextGen Database Connections](https://thefulldatastack.substack.com/p/adbc-an-intro-to-nextgen-database) — Hoyt Emerson, The Full Data Stack, 15 de enero de 2026. Hecho en colaboración con Columnar.
- [19] [Documentación de dbc](https://docs.columnar.tech/dbc/) — Columnar, incluidos los [drivers privados](https://docs.columnar.tech/dbc/guides/private_drivers/).
- [20] [Manifiestos de drivers ADBC](https://arrow.apache.org/adbc/current/format/driver_manifests.html) — Apache Arrow.
