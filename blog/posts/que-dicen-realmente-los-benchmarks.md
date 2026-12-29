---
title: "Qué dicen realmente los benchmarks, y qué sigue abierto upstream"
date: 2026-12-29
lang: es
tags: [ADBC, Apache Arrow, dbt, Benchmarks, Open Source]
series: "La revolución ADBC, herramienta por herramienta"
series_order: 4
translation: adbc-benchmarks-open-upstream
excerpt: "Después de medir ADBC en Airflow, Superset, JupySQL, DBeaver y las cargas para dbt, quise poner los números uno al lado del otro y ver qué tienen en común."
draft: true
---

Después de medir ADBC en Airflow, Superset, JupySQL, DBeaver y las cargas para dbt, quise poner los números uno al lado del otro y ver qué tienen en común. Cada corrida tiene su máquina, sus versiones y su carga de trabajo, así que comparo caminos dentro de cada corrida y miro el tamaño de la diferencia.

## Cargar datos antes de dbt build

La pregunta detrás de [dbt-adbc-ingestion-bench](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/tree/04-results-and-readme) es cómo deberían llegar los datos crudos al warehouse antes de `dbt build`. Carga el mismo dataset sintético de una tienda en DuckDB y Postgres con `dbt seed`, `executemany` de DB-API, el camino masivo propio de cada motor y la carga con ADBC, y después corre el mismo proyecto dbt arriba de cada carga [1].

Con 1,050,000 filas, mediana de 3 rondas [1]:

| Camino de carga | DuckDB | Postgres | ¿Mismo código en los dos motores? |
|---|---:|---:|---|
| `dbt seed` (CSV) | 7.99 s | 449 s | sí |
| `executemany` de DB-API | salteado (proyectado ~1250 s desde 100k) | 11.15 s | sí |
| Nativo del motor: `COPY` CSV (Postgres), `read_parquet` (DuckDB) | 0.29 s | 0.95 s | no |
| ADBC `adbc_ingest`, Parquet en streaming | 0.57 s | 0.62 s | sí |

`dbt seed` hacia Postgres tardó 449 s para 1m de filas, ~720x más lento que la carga ADBC en streaming con 0.62 s [1]. El mismo `dbt build` (5 modelos, 20 tests) pasó arriba de los 14 caminos de carga, y cada tabla cruda y cada mart tuvo el mismo sha256 entre caminos de carga y entre DuckDB y Postgres [1]. El camino de carga cambia cuánto esperás, y dbt arma los mismos modelos en cualquier caso.

El `read_parquet` propio de DuckDB es más rápido que la carga ADBC hacia DuckDB: 0.29 s vs 0.57 s con 1m, y 1.38 s vs 4.00 s con 10m [1][2]. Lo que te da ADBC es una sola API que funciona igual en los dos motores y queda cerca del camino nativo.

```chart
title: Cargar 1,050,000 filas en Postgres antes de dbt build
bars:
  - label: dbt seed · 449 s
    value: 449
    color: gray
  - label: executemany de psycopg · 11.15 s
    value: 11.15
    color: gray
  - label: COPY CSV · 0.95 s
    value: 0.95
  - label: ADBC Parquet en streaming · 0.62 s
    value: 0.62
    color: green
note: dbt-adbc-ingestion-bench, results/BENCH.md, 10 de noviembre de 2026
```

## Los números entre herramientas

| Herramienta | Comparación | Resultado | Fuente |
|---|---|---|---|
| `AdbcHook.insert_rows` de Airflow | bind vs carga masiva, 1M de filas, Postgres 16, `commit_every` 10000 | 17.68 s → 1.11 s | [#76363](https://github.com/apache/airflow/pull/76363) [3] |
| `GenericTransfer` de Airflow | de stock sobre ADBC vs Arrow en las dos puntas, 1M de filas | 28.443 s → 2.765 s (11.35×) | [airflow-adbc-vs-odbc-bench](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) [4] |
| Prototipo de Superset | camino de filas vs `from_arrow`, 1M de filas, hasta IPC | 10.7× Postgres, 26.8× DuckDB, 18.7× Flight SQL | [superset-adbc-arrow-demo](https://github.com/aoelvp94/superset-adbc-arrow-demo) [5] |
| PR #46353 de Superset | flag apagado vs prendido, `Database.get_df` de DuckDB, 1M de filas | 7.13 s → 1.32 s (5.4×) | [PR #9 del repo demo](https://github.com/aoelvp94/superset-adbc-arrow-demo/blob/10-current-pr-results/README.md) [6] |
| JupySQL | `.PolarsDataFrame()`, SQLAlchemy vs ADBC | 29–78x DuckDB, 5.5–6.4x PostgreSQL | [jupysql-adbc-demo](https://github.com/aoelvp94/jupysql-adbc-demo) [7] |
| Plugin de DBeaver | plugin vs JDBC, tabla ancha de 1M de filas, Java 25 | 7.0x DuckDB, 1.5x SQLite, 1.3x PostgreSQL | [dbeaver-adbc-demo](https://github.com/aoelvp94/dbeaver-adbc-demo/blob/postgres-copy/bench/BENCH.md) [8] |
| Cargas para dbt | `dbt seed` vs carga ADBC en streaming, Postgres, 1m de filas | 449 s → 0.62 s | [dbt-adbc-ingestion-bench](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/tree/04-results-and-readme) [1] |

## Lo que tienen en común los números

Las diferencias más grandes aparecen cuando el camino de filas arma objetos de Python para cada fila, como `executemany`, `dbt seed` o `fetchall()` seguido de un result set armado fila por fila. Cuando los datos se quedan en Arrow desde el driver hasta el paso siguiente, esos caminos se acortan mucho. El mapeo de tipos es donde los caminos Arrow suelen necesitar cuidado, y por eso se fue tanta review en los tests de paridad [17].

Las ganancias se achican cuando algo después de la lectura vuelve a filas. En Superset, SQL Lab pasa buena parte de su tiempo convirtiendo filas a JSON para el navegador, así que el speedup con el flag prendido ahí fue de 1.5× con 100,000 filas [6]. En DBeaver, el plugin convierte Arrow a objetos Java para la grilla, y en tablas angostas de números el driver JDBC de DuckDB ya lee por bloques, así que los dos terminan cerca [8].

Y el driver importa. Los drivers de PostgreSQL y SQLite de los wheels para macOS arm64 se compilan sin optimización [8][9]. Con drivers compilados con `-O2`, el plugin de DBeaver fue entre 2.3x y 2.4x más rápido que JDBC en PostgreSQL [8]. Cada motor también conserva su propio camino rápido: el `read_parquet` de DuckDB para cargar archivos [1], y para mover datos de Postgres a Postgres, en otro proyecto vi que el `COPY` de Postgres en streaming le ganó a ADBC.

## Qué sigue abierto upstream

Al 29 de diciembre de 2026:

- **Airflow.** #76363 está mergeado y publicado en el provider 0.2.0 [3][10]. `GenericTransfer` sigue leyendo con `get_records` y escribiendo con `insert_rows` [11], y los protocolos de lectura y escritura Arrow para RecordBatches de punta a punta son el paso siguiente que nombra ese PR [3].
- **Superset.** El SIP-242 está en etapa de votación [12]. El PR #46353 está abierto; después de una review del 29 de diciembre subí arreglos para enteros sin signo de DuckDB, maps y texto numeric, y la continuación Postgres/ADBC espera en mi fork [13].
- **JupySQL.** El issue #1083 y el PR #1084 están abiertos y listos para review [14][15].
- **arrow-adbc.** El issue #5183 sobre los wheels de drivers sin optimizar está abierto, con un arreglo de una línea ya probado [9].
- **DBeaver.** El plugin es un prototipo en mi repo, y todavía no lo propuse upstream [16].

## Cómo ayudar

Si usás alguna de estas herramientas, lo más útil es probar el cambio con tus propios datos:

- Corré los benchmarks de los repos demo y publicá tus números. Cada README tiene los comandos.
- Revisá los PRs abiertos, sobre todo la paridad de tipos en las bases que usás. Los casos borde de tipos fueron donde se fue la mayor parte del tiempo de review.
- Reportá resultados o ejemplos sobre las bases que usás, no solo patches [17].
- Si mantenés un driver o una herramienta que lee resultados de consultas, fijate si los resultados pasan por filas de Python o Java en el camino, y si Arrow puede llevarlos más lejos.

La idea con la que arranqué sigue en pie: cada comunidad puede reusar lo que aprenden las otras sobre ADBC y Arrow, y los drivers, los mapeos de tipos y los benchmarks hace falta resolverlos una sola vez. Hace dos años la pregunta abierta era si herramientas como Airflow y dbt iban a adoptar ADBC [17]; ahora la pregunta es si cada herramienta lo usa de punta a punta.

## Referencias

- [1] [README de aoelvp94/dbt-adbc-ingestion-bench](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/blob/04-results-and-readme/README.md) — tabla TL;DR, 1,050,000 filas, snapshot del 10 de noviembre de 2026 (rama `04-results-and-readme`).
- [2] [dbt-adbc-ingestion-bench results/BENCH.md](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/blob/04-results-and-readme/results/BENCH.md) — tablas completas para 100k, 1m y 10m.
- [3] [apache/airflow#76363: Use bulk ingest in AdbcHook.insert_rows when fast_executemany is set](https://github.com/apache/airflow/pull/76363) — mergeado el 3 de noviembre de 2026.
- [4] [README de aoelvp94/airflow-adbc-vs-odbc-bench](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) — TL;DR, N=1e6.
- [5] [README de aoelvp94/superset-adbc-arrow-demo](https://github.com/aoelvp94/superset-adbc-arrow-demo) — corrida del 14 de noviembre de 2026.
- [6] [superset-adbc-arrow-demo, sección "Current PR"](https://github.com/aoelvp94/superset-adbc-arrow-demo/blob/10-current-pr-results/README.md) — 23 de diciembre de 2026.
- [7] [README de aoelvp94/jupysql-adbc-demo](https://github.com/aoelvp94/jupysql-adbc-demo) — tabla de speedups.
- [8] [dbeaver-adbc-demo, bench/BENCH.md en la rama postgres-copy](https://github.com/aoelvp94/dbeaver-adbc-demo/blob/postgres-copy/bench/BENCH.md) — "Java 25, as in DBeaver 26.3.1" y "All rows through COPY", 28 y 29 de diciembre de 2026.
- [9] [apache/arrow-adbc#5183: PostgreSQL driver in the macOS wheel is built without optimization](https://github.com/apache/arrow-adbc/issues/5183) — issue, 25 de diciembre de 2026.
- [10] [Changelog de apache-airflow-providers-apache-arrow](https://airflow.apache.org/docs/apache-airflow-providers-apache-arrow/stable/changelog.html) — 0.2.0, 9 de noviembre de 2026.
- [11] [Código de GenericTransfer, apache/airflow](https://github.com/apache/airflow/blob/main/providers/common/sql/src/airflow/providers/common/sql/operators/generic_transfer.py).
- [12] [SIP-242: An opt-in Apache Arrow path from query engines to the browser](https://github.com/apache/superset/discussions/48023) — categoría de la discusión "Stage 04: In [VOTE]" al 29 de diciembre de 2026.
- [13] [apache/superset#46353: feat(db): add opt-in Arrow ingest via SupersetResultSet.from_arrow](https://github.com/apache/superset/pull/46353) — pull request, y la [continuación Postgres/ADBC en mi fork](https://github.com/aoelvp94/superset/tree/feat/arrow-postgres-adbc).
- [14] [ploomber/jupysql#1083: Add Arrow-native results for ADBC DBAPI connections](https://github.com/ploomber/jupysql/issues/1083).
- [15] [ploomber/jupysql#1084: Read ADBC DBAPI results as Arrow record batches](https://github.com/ploomber/jupysql/pull/1084).
- [16] [aoelvp94/dbeaver-adbc-demo](https://github.com/aoelvp94/dbeaver-adbc-demo) — prototipo de plugin de DBeaver para ADBC.
- [17] Matthew Topol, *In-Memory Analytics with Apache Arrow*, 2nd ed., Packt, 2024, cap. 8, p. 287; cap. 11–12, pp. 337, 369.
