---
title: "De filas a Arrow al leer: Superset, JupySQL y DBeaver"
date: 2026-12-29
lang: es
tags: [Superset, JupySQL, DBeaver, ADBC, Apache Arrow, Open Source]
series: "La revolución ADBC, herramienta por herramienta"
series_order: 3
translation: adbc-rows-to-arrow-reads
excerpt: "Airflow mueve datos entre sistemas. Superset, JupySQL y DBeaver están del otro lado: leen resultados de consultas y se los muestran a una persona. La misma conversión a filas aparece ahí, en Python y en Java."
draft: false
---

Airflow mueve datos entre sistemas. Superset, JupySQL y DBeaver están del otro lado: leen resultados de consultas y se los muestran a una persona, en un gráfico, un notebook o una grilla. La misma conversión a filas aparece ahí, en Python y en Java, así que probé la misma idea en los tres: mantener el resultado en Arrow el mayor tiempo posible, detrás de un switch opcional, y chequear que los valores coincidan con lo que la herramienta devuelve hoy.

## Superset: SIP-242 y from_arrow

En Superset, `SupersetResultSet` normalmente se arma a partir de filas de Python, incluso cuando el motor ya puede producir una `pyarrow.Table` [1]. Escribí un prototipo que agrega `SupersetResultSet.from_arrow`, que arma el result set directamente desde una `pyarrow.Table`, con un feature flag y un opt-in por motor, y vuelve al camino de filas si no se puede [1].

En la corrida del 14 de noviembre (Apple M4, 1M de filas, mediana del tiempo total hasta Arrow IPC), `from_arrow` comparado con el camino de filas dio esto [1]:

| Backend | Camino de filas | `from_arrow` | Speedup |
|---|---:|---:|---:|
| Postgres | 13.36 s | 1.25 s | 10.7× |
| DuckDB | 5.83 s | 0.22 s | 26.8× |
| Flight SQL | 11.09 s | 0.59 s | 18.7× |

Un detalle de ese benchmark marcó cómo hablo de ADBC. El repo también mide un camino `adbc_rows`, que usa el driver ADBC pero sigue llamando a `fetchall()` y al constructor actual. Suele ser más lento que el driver de filas clásico, porque el driver ADBC tiene que convertir Arrow a filas de Python para el constructor de hoy [1]. Usar un driver ADBC rinde cuando el resto del código mantiene los datos Arrow como Arrow.

El 18 de noviembre presenté el SIP-242, "An opt-in Apache Arrow path from query engines to the browser" [2], y lo anuncié en la lista dev@superset [3]. Se apoya en la discusión de diseño y el PR borrador de Evan Rusackas para mandar Arrow al navegador [2], y suma el paso anterior: mantener Arrow desde el motor hasta `SupersetResultSet`, para que el formato de red no se alimente de un result set que ya pagó el `fetchall`. El SIP deja ADBC como opcional, porque `from_arrow` acepta una Table de cualquier origen [2].

La primera implementación es [apache/superset#46353](https://github.com/apache/superset/pull/46353), abierto el 19 de noviembre [4]. DuckDB es el único motor que hace opt-in ahí, y Postgres sobre ADBC está listo como continuación en mi fork [4]. La mayor parte del trabajo de review se fue en la paridad de tipos: los tipos de DuckDB cuya exportación a Arrow no coincide con sus filas de Python, como UHUGEINT, INTERVAL o los tipos anidados, pasan por el camino de filas, y los maps salen como objetos, igual que hoy [4]. El mapeo de tipos es donde los caminos Arrow suelen necesitar ese cuidado [14].

Después medí el PR real con el flag apagado y prendido, adentro de un contenedor de Superset. El 23 de diciembre, con 1M de filas, `Database.get_df` de DuckDB (el DataFrame que usan los gráficos) pasó de 7.13 s a 1.32 s (5.4×), y la vista previa de Postgres de 4.94 s a 1.92 s (2.6×). SQL Lab ganó menos, 1.5× con 100,000 filas, porque convertir filas a JSON para el navegador se lleva buena parte de su tiempo [5]. El desglose por paso muestra por qué ganan los gráficos: con 1M de filas en DuckDB, armar el result set baja de 2.54 s a 0.001 s [5].

Al 29 de diciembre, la discusión del SIP está en etapa de votación [2], y Evan llamó a la votación en la lista dev el 23 de diciembre [6].

## JupySQL: resultados de %sql como record batches

JupySQL ya acepta conexiones DBAPI, y tiene un camino nativo de DuckDB para convertir a DataFrame más rápido. Con conexiones ADBC, los resultados todavía pasaban por `fetchmany()` / `fetchall()` y se convertían en filas de Python [7]. Mi [PR #1084](https://github.com/ploomber/jupysql/pull/1084) envuelve una conexión ADBC en `ADBCConnection`, lee record batches con un `ArrowCursor` nuevo, y deja que `.PolarsDataFrame()` y un nuevo `.ArrowTable()` se salteen la conversión a filas [8].

Dos detalles llevaron más cuidado que el cambio principal. Las columnas de intervalo se convierten a `datetime.timedelta` para que el camino ADBC devuelva los mismos tipos de Python que SQLAlchemy. Y el driver ADBC de PostgreSQL lee los resultados en streaming con `COPY`, mientras que el camino DBAPI de JupySQL llama a `commit()` después de `execute`, lo que cancela ese stream, así que el wrapper activa el autocommit a nivel driver [8].

En `.PolarsDataFrame()`, el camino ADBC fue entre 29 y 78x más rápido que el camino SQLAlchemy en DuckDB y entre 5.5 y 6.4x en PostgreSQL, con entre 3 y 9x menos memoria pico. En la tabla ancha de Postgres con 1M de filas, eso fue 4.667 s y 1172 MB contra 0.728 s y 243 MB [8][9]. Hay un notebook solo con DuckDB en Colab si lo querés probar [9].

## DBeaver: la misma idea en Java

DBeaver habla con las bases a través de JDBC, así que armé un prototipo de plugin de fuente de datos ADBC sobre el modelo no-JDBC. Los resultados llegan como record batches de Arrow a través de `adbc-driver-jni`, y `AdbcResultSet` implementa el `DBCResultSet` de DBeaver [10]. Se conecta a DuckDB, SQLite, MySQL, MariaDB, Databricks, Redshift, ClickHouse, Trino, Spark y DataFusion, además de drivers custom [10]. Para MySQL, ClickHouse, Trino, Spark y DataFusion, también podés instalar el driver con `dbc` y dejar vacío el campo de la librería del driver, y el plugin encuentra el driver instalado por nombre [10][15].

Del lado de Java aprendí que buena parte de la ganancia depende de cómo el plugin convierte Arrow a objetos Java. Convertir las columnas numéricas de a un batch por vez, en lugar de celda por celda, dejó el caso angosto de DuckDB a la par de JDBC [11].

Con el Java 25 que trae DBeaver 26.3.1, leyendo 1M de filas, plugin vs JDBC [11]:

| Base | Tabla ancha (11 columnas) | Tabla angosta (4 columnas numéricas) |
|---|---|---|
| DuckDB | 194 vs 1370 ms (7.0x) | 33 vs 37 ms (1.1x) |
| SQLite | 1066 vs 1600 ms (1.5x) | 200 vs 221 ms (1.1x) |
| PostgreSQL | 881 vs 1183 ms (1.3x) | 171 vs 328 ms (1.9x) |

PostgreSQL llegó ahí después de que cambié el plugin para leer todas las filas con `COPY` cuando DBeaver pide todo, por ejemplo en un export. Antes de ese cambio daba 0.8x y 1.1x. Con el driver publicado, la primera fila ahora llega en 5 ms en vez de más de 1 s, y la memoria pico bajó de unos 930 MB a unos 250 MB [11][12].

Los números de PostgreSQL también me llevaron al driver mismo. El driver de PostgreSQL del wheel para macOS arm64 se compila sin optimización, porque el script de build setea `CMAKE_BUILD_TYPE` sin pasárselo a CMake. Lo reporté en [apache/arrow-adbc#5183](https://github.com/apache/arrow-adbc/issues/5183) y probé un arreglo en los wheels de Linux arm64: leer 1M de filas numeric tardó 319 ms con el wheel 1.13.0 de PyPI y 106 ms con un build `Release` [13].

## Lo que tienen en común los tres

En las tres herramientas el cambio tiene la misma forma: un camino Arrow al lado del camino de filas, apagado por default, con tests de paridad que dejan fijadas las diferencias de tipos. El speedup cambia con el driver, los datos y lo que pasa después de leer. Cuando el paso siguiente convierte todo a JSON o a objetos Java, parte de la ganancia se gasta ahí, y ahí está la próxima vuelta de trabajo.

Sigue: [Qué dicen realmente los benchmarks, y qué sigue abierto upstream](que-dicen-realmente-los-benchmarks.md).

## Referencias

- [1] [README de aoelvp94/superset-adbc-arrow-demo](https://github.com/aoelvp94/superset-adbc-arrow-demo) — prototipo y benchmark, corrida del 14 de noviembre de 2026.
- [2] [SIP-242: An opt-in Apache Arrow path from query engines to the browser](https://github.com/apache/superset/discussions/48023) — discusión de Apache Superset, presentada el 18 de noviembre de 2026.
- [3] [[DISCUSS] An opt-in Apache Arrow path from query engines to the browser](https://lists.apache.org/thread/CAHc01btZN1ChBFfLm91K10EZsgAqwpGdZ22Cy9SR_BZsW3Q-Hg@mail.gmail.com) — dev@superset, 18 de noviembre de 2026.
- [4] [apache/superset#46353: feat(db): add opt-in Arrow ingest via SupersetResultSet.from_arrow](https://github.com/apache/superset/pull/46353) — pull request, y la [continuación Postgres/ADBC en mi fork](https://github.com/aoelvp94/superset/tree/feat/arrow-postgres-adbc).
- [5] [superset-adbc-arrow-demo, sección "Current PR"](https://github.com/aoelvp94/superset-adbc-arrow-demo/blob/10-current-pr-results/README.md) — mediciones con el flag apagado y prendido sobre apache/superset#46353, 23 de diciembre de 2026 (PR #9 abierto).
- [6] [[VOTE] SIP-242: An opt-in Apache Arrow path from query engines to the browser](https://lists.apache.org/thread/06DED1EB-580E-425D-9D14-E4E1D0EC71E4@preset.io) — dev@superset, Evan Rusackas.
- [7] [ploomber/jupysql#1083: Add Arrow-native results for ADBC DBAPI connections](https://github.com/ploomber/jupysql/issues/1083) — issue, 16 de noviembre de 2026.
- [8] [ploomber/jupysql#1084: Read ADBC DBAPI results as Arrow record batches](https://github.com/ploomber/jupysql/pull/1084) — pull request, 16 de noviembre de 2026.
- [9] [aoelvp94/jupysql-adbc-demo](https://github.com/aoelvp94/jupysql-adbc-demo) — prototipo, benchmark y notebook de Colab.
- [10] [README de aoelvp94/dbeaver-adbc-demo](https://github.com/aoelvp94/dbeaver-adbc-demo) — prototipo de plugin de DBeaver para ADBC.
- [11] [dbeaver-adbc-demo, bench/BENCH.md](https://github.com/aoelvp94/dbeaver-adbc-demo/blob/main/bench/BENCH.md) — mediciones con Java 25 (28 de diciembre de 2026) y "All rows through COPY" (29 de diciembre de 2026).
- [12] [dbeaver-adbc-demo PR #24: Read all rows from PostgreSQL through COPY](https://github.com/aoelvp94/dbeaver-adbc-demo/pull/24) — abierto, 29 de diciembre de 2026.
- [13] [apache/arrow-adbc#5183: PostgreSQL driver in the macOS wheel is built without optimization](https://github.com/apache/arrow-adbc/issues/5183) — issue, 25 de diciembre de 2026, y mi comentario del 26 de diciembre de 2026.
- [14] Matthew Topol, *In-Memory Analytics with Apache Arrow*, 2nd ed., Packt, 2024, cap. 8, p. 287.
- [15] [Documentación de dbc](https://docs.columnar.tech/dbc/) — la herramienta de línea de comandos de Columnar para instalar drivers ADBC.
