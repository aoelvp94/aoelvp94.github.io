---
title: "What the benchmarks actually say, and what's still open upstream"
date: 2026-12-29
lang: en
tags: [ADBC, Apache Arrow, dbt, Benchmarks, Open Source]
series: "The ADBC revolution, one tool at a time"
series_order: 4
translation: adbc-benchmarks-open-upstream
excerpt: "After measuring ADBC in Airflow, Superset, JupySQL, DBeaver and dbt loads, I wanted to put the numbers next to each other and see what they have in common."
draft: true
---

After measuring ADBC in Airflow, Superset, JupySQL, DBeaver and dbt loads, I wanted to put the numbers next to each other and see what they have in common. Each run has its own machine, versions and workload, so I compare paths inside each run and look at the size of the difference.

## Loading data before dbt build

The question behind [dbt-adbc-ingestion-bench](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/tree/04-results-and-readme) is how raw data should get into the warehouse before `dbt build`. It loads the same synthetic shop dataset into DuckDB and Postgres through `dbt seed`, DB-API `executemany`, each engine's own bulk path, and ADBC ingest, then runs the same dbt project on top of every load [1].

At 1,050,000 rows, median of 3 rounds [1]:

| Load path | DuckDB | Postgres | Same code on both engines? |
|---|---:|---:|---|
| `dbt seed` (CSV) | 7.99 s | 449 s | yes |
| DB-API `executemany` | skipped (projected ~1250 s from 100k) | 11.15 s | yes |
| Engine-native: `COPY` CSV (Postgres), `read_parquet` (DuckDB) | 0.29 s | 0.95 s | no |
| ADBC `adbc_ingest`, streaming Parquet | 0.57 s | 0.62 s | yes |

`dbt seed` into Postgres took 449 s for 1m rows, ~720x slower than ADBC streaming ingest at 0.62 s [1]. The same `dbt build` (5 models, 20 tests) passed on top of all 14 load paths, and every raw table and mart had the same sha256 across load paths and across DuckDB and Postgres [1]. The load path changes how long you wait, and dbt builds the same models either way.

DuckDB's own `read_parquet` is faster than ADBC ingest into DuckDB: 0.29 s vs 0.57 s at 1m, and 1.38 s vs 4.00 s at 10m [1][2]. What ADBC gives you is one API that works the same way on both engines and lands close to the native path.

```chart
title: Loading 1,050,000 rows into Postgres before dbt build
bars:
  - label: dbt seed · 449 s
    value: 449
    color: gray
  - label: psycopg executemany · 11.15 s
    value: 11.15
    color: gray
  - label: COPY CSV · 0.95 s
    value: 0.95
  - label: ADBC streaming Parquet · 0.62 s
    value: 0.62
    color: green
note: dbt-adbc-ingestion-bench, results/BENCH.md, November 10, 2026
```

## The numbers across tools

| Tool | Comparison | Result | Source |
|---|---|---|---|
| Airflow `AdbcHook.insert_rows` | bind vs bulk ingest, 1M rows, Postgres 16, `commit_every` 10000 | 17.68 s → 1.11 s | [#76363](https://github.com/apache/airflow/pull/76363) [3] |
| Airflow `GenericTransfer` | stock on ADBC vs Arrow on both ends, 1M rows | 28.443 s → 2.765 s (11.35×) | [airflow-adbc-vs-odbc-bench](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) [4] |
| Superset prototype | row path vs `from_arrow`, 1M rows, through IPC | 10.7× Postgres, 26.8× DuckDB, 18.7× Flight SQL | [superset-adbc-arrow-demo](https://github.com/aoelvp94/superset-adbc-arrow-demo) [5] |
| Superset PR #46353 | flag off vs on, DuckDB `Database.get_df`, 1M rows | 7.13 s → 1.32 s (5.4×) | [PR #9 of the demo repo](https://github.com/aoelvp94/superset-adbc-arrow-demo/blob/10-current-pr-results/README.md) [6] |
| JupySQL | `.PolarsDataFrame()`, SQLAlchemy vs ADBC | 29–78x DuckDB, 5.5–6.4x PostgreSQL | [jupysql-adbc-demo](https://github.com/aoelvp94/jupysql-adbc-demo) [7] |
| DBeaver plugin | plugin vs JDBC, wide 1M rows, Java 25 | 7.0x DuckDB, 1.5x SQLite, 1.3x PostgreSQL | [dbeaver-adbc-demo](https://github.com/aoelvp94/dbeaver-adbc-demo/blob/postgres-copy/bench/BENCH.md) [8] |
| dbt loads | `dbt seed` vs ADBC streaming ingest, Postgres, 1m rows | 449 s → 0.62 s | [dbt-adbc-ingestion-bench](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/tree/04-results-and-readme) [1] |

## What the numbers have in common

The biggest differences show up when the row path builds Python objects for every row, like `executemany`, `dbt seed` or `fetchall()` followed by a result set built row by row. When the data stays in Arrow from the driver to the next step, those paths get much shorter. Type mapping is where Arrow paths usually need care, which is why so much review time went into parity tests [17].

The gains get smaller when something after the fetch goes back to rows. In Superset, SQL Lab spends much of its time turning rows into JSON for the browser, so the flag-on speedup there was 1.5× at 100,000 rows [6]. In DBeaver, the plugin turns Arrow into Java objects for the grid, and on narrow numeric tables DuckDB's JDBC driver already reads in blocks, so the two end up close [8].

And the driver matters. The PostgreSQL and SQLite drivers in the macOS arm64 wheels are compiled without optimization [8][9]. With drivers compiled with `-O2`, the DBeaver plugin was 2.3x to 2.4x as fast as JDBC on PostgreSQL [8]. Each engine also keeps its own fast path: DuckDB's `read_parquet` for loading files [1], and for moving data from Postgres to Postgres, in another project I found that streaming Postgres `COPY` beat ADBC.

## What's still open upstream

As of December 29, 2026:

- **Airflow.** #76363 is merged and released in provider 0.2.0 [3][10]. `GenericTransfer` still reads with `get_records` and writes with `insert_rows` [11], and the Arrow read/write protocols for end-to-end RecordBatches are the follow-up named in that PR [3].
- **Superset.** SIP-242 is in the vote stage [12]. PR #46353 is open; after a review on December 29 I pushed fixes for DuckDB unsigned integers, maps and numeric text, and the Postgres/ADBC follow-up is waiting on my fork [13].
- **JupySQL.** Issue #1083 and PR #1084 are open and ready for review [14][15].
- **arrow-adbc.** Issue #5183 about unoptimized driver wheels is open, with a tested one-line fix [9].
- **DBeaver.** The plugin is a prototype in my repo, and I haven't proposed it upstream yet [16].

## How to help

If you use any of these tools, the most useful thing is to try the change on your own data:

- Run the benchmarks in the demo repos and post your numbers. Each README has the commands.
- Review the open PRs, especially type parity on the databases you use. Edge cases in types are where most of the review time went.
- Report results or examples on the databases you use, not only patches [17].
- If you maintain a driver or a tool that reads query results, check whether results pass through Python or Java rows on the way, and whether Arrow can carry them further.

The idea I started with still holds: each community can reuse what the others learn about ADBC and Arrow, and the drivers, type mappings and benchmarks only need to be figured out once. Two years ago the open question was whether tools like Airflow and dbt would adopt ADBC at all [17]; now the question is whether each tool actually uses it end to end.

## References

- [1] [aoelvp94/dbt-adbc-ingestion-bench README](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/blob/04-results-and-readme/README.md) — TL;DR table, 1,050,000 rows, snapshot of November 10, 2026 (branch `04-results-and-readme`).
- [2] [dbt-adbc-ingestion-bench results/BENCH.md](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/blob/04-results-and-readme/results/BENCH.md) — full tables for 100k, 1m and 10m.
- [3] [apache/airflow#76363: Use bulk ingest in AdbcHook.insert_rows when fast_executemany is set](https://github.com/apache/airflow/pull/76363) — merged November 3, 2026.
- [4] [aoelvp94/airflow-adbc-vs-odbc-bench README](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) — TL;DR, N=1e6.
- [5] [aoelvp94/superset-adbc-arrow-demo README](https://github.com/aoelvp94/superset-adbc-arrow-demo) — November 14, 2026 run.
- [6] [superset-adbc-arrow-demo, "Current PR" section](https://github.com/aoelvp94/superset-adbc-arrow-demo/blob/10-current-pr-results/README.md) — December 23, 2026.
- [7] [aoelvp94/jupysql-adbc-demo README](https://github.com/aoelvp94/jupysql-adbc-demo) — speedup table.
- [8] [dbeaver-adbc-demo, bench/BENCH.md on the postgres-copy branch](https://github.com/aoelvp94/dbeaver-adbc-demo/blob/postgres-copy/bench/BENCH.md) — "Java 25, as in DBeaver 26.3.1" and "All rows through COPY", December 28–29, 2026.
- [9] [apache/arrow-adbc#5183: PostgreSQL driver in the macOS wheel is built without optimization](https://github.com/apache/arrow-adbc/issues/5183) — issue, December 25, 2026.
- [10] [apache-airflow-providers-apache-arrow changelog](https://airflow.apache.org/docs/apache-airflow-providers-apache-arrow/stable/changelog.html) — 0.2.0, November 9, 2026.
- [11] [GenericTransfer source, apache/airflow](https://github.com/apache/airflow/blob/main/providers/common/sql/src/airflow/providers/common/sql/operators/generic_transfer.py).
- [12] [SIP-242: An opt-in Apache Arrow path from query engines to the browser](https://github.com/apache/superset/discussions/48023) — discussion category "Stage 04: In [VOTE]" as of December 29, 2026.
- [13] [apache/superset#46353: feat(db): add opt-in Arrow ingest via SupersetResultSet.from_arrow](https://github.com/apache/superset/pull/46353) — pull request, and the [Postgres/ADBC follow-up on my fork](https://github.com/aoelvp94/superset/tree/feat/arrow-postgres-adbc).
- [14] [ploomber/jupysql#1083: Add Arrow-native results for ADBC DBAPI connections](https://github.com/ploomber/jupysql/issues/1083).
- [15] [ploomber/jupysql#1084: Read ADBC DBAPI results as Arrow record batches](https://github.com/ploomber/jupysql/pull/1084).
- [16] [aoelvp94/dbeaver-adbc-demo](https://github.com/aoelvp94/dbeaver-adbc-demo) — prototype DBeaver plugin for ADBC.
- [17] Matthew Topol, *In-Memory Analytics with Apache Arrow*, 2nd ed., Packt, 2024, ch. 8, p. 287; ch. 11–12, pp. 337, 369.
