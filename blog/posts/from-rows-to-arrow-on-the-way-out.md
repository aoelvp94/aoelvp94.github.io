---
title: "From rows to Arrow on the way out: Superset, JupySQL and DBeaver"
date: 2026-12-29
lang: en
tags: [Superset, JupySQL, DBeaver, ADBC, Apache Arrow, Open Source]
series: "The ADBC revolution, one tool at a time"
series_order: 3
translation: adbc-rows-to-arrow-reads
excerpt: "Airflow moves data between systems. Superset, JupySQL and DBeaver sit on the other side: they read query results and show them to a person. The same row conversion shows up there, in Python and in Java."
draft: false
---

Airflow moves data between systems. Superset, JupySQL and DBeaver sit on the other side: they read query results and show them to a person, in a chart, a notebook or a grid. The same row conversion shows up there, in Python and in Java, so I tried the same idea in all three: keep the result in Arrow for as long as possible, behind an opt-in switch, and check that the values match what the tool returns today.

## Superset: SIP-242 and from_arrow

In Superset, `SupersetResultSet` is usually built from Python rows, even when the engine can already produce a `pyarrow.Table` [1]. I wrote a prototype that adds `SupersetResultSet.from_arrow`, which builds the result set straight from a `pyarrow.Table`, with a feature flag and a per-engine opt-in, falling back to the row path [1].

On the November 14 run (Apple M4, 1M rows, median total time through Arrow IPC), `from_arrow` compared with the row path like this [1]:

| Backend | Row path | `from_arrow` | Speedup |
|---|---:|---:|---:|
| Postgres | 13.36 s | 1.25 s | 10.7× |
| DuckDB | 5.83 s | 0.22 s | 26.8× |
| Flight SQL | 11.09 s | 0.59 s | 18.7× |

One detail from that benchmark shaped how I talk about ADBC. The repo also measures an `adbc_rows` path, which uses the ADBC driver but still calls `fetchall()` and the current constructor. It is usually slower than the classic row driver, because the ADBC driver has to convert Arrow to Python rows for today's constructor [1]. Using an ADBC driver pays off when the rest of the code keeps the Arrow data as Arrow.

On November 18 I filed SIP-242, "An opt-in Apache Arrow path from query engines to the browser" [2], and announced it on the dev@superset list [3]. It builds on Evan Rusackas's design discussion and draft PR for sending Arrow to the browser [2], and adds the earlier step: keeping Arrow from the engine into `SupersetResultSet`, so the wire format isn't fed by a result set that already paid for `fetchall`. The SIP keeps ADBC optional, because `from_arrow` accepts a Table from any producer [2].

The first implementation is [apache/superset#46353](https://github.com/apache/superset/pull/46353), opened November 19 [4]. DuckDB is the only engine that opts in there, and Postgres over ADBC is ready as a follow-up on my fork [4]. Most of the review work went into type parity: DuckDB types whose Arrow export doesn't match its Python rows, like UHUGEINT, INTERVAL or nested types, go through the row path, and maps come out as objects like they do today [4]. Type mapping is where Arrow paths usually need that care [14].

Later I measured the actual PR with the flag off and on, inside a Superset container. On December 23, at 1M rows, DuckDB `Database.get_df` (the DataFrame charts use) went from 7.13 s to 1.32 s (5.4×), and the Postgres preview from 4.94 s to 1.92 s (2.6×). SQL Lab gained less, 1.5× at 100,000 rows, because turning rows into JSON for the browser takes much of its time [5]. The step breakdown shows why charts gain: at 1M rows on DuckDB, building the result set drops from 2.54 s to 0.001 s [5].

As of December 29, the SIP discussion is in the vote stage [2], and Evan called the vote on the dev list on December 23 [6].

## JupySQL: %sql results as record batches

JupySQL already accepts DBAPI connections, and it has a native DuckDB path for faster DataFrame conversion. For ADBC connections, results still went through `fetchmany()` / `fetchall()` and became Python rows [7]. My [PR #1084](https://github.com/ploomber/jupysql/pull/1084) wraps an ADBC connection in `ADBCConnection`, reads record batches through a new `ArrowCursor`, and lets `.PolarsDataFrame()` and a new `.ArrowTable()` skip the row conversion [8].

Two details took more care than the main change. Interval columns are converted to `datetime.timedelta` so the ADBC path returns the same Python types as SQLAlchemy. And the PostgreSQL ADBC driver streams results with `COPY`, while JupySQL's DBAPI path calls `commit()` after `execute`, which cancels that stream, so the wrapper turns on driver-level autocommit [8].

On `.PolarsDataFrame()`, the ADBC path was 29–78x faster than the SQLAlchemy path on DuckDB and 5.5–6.4x faster on PostgreSQL, with 3–9x lower peak memory. On the Postgres wide table with 1M rows, that was 4.667 s and 1172 MB against 0.728 s and 243 MB [8][9]. There's a DuckDB-only notebook on Colab if you want to try it [9].

## DBeaver: the same idea in Java

DBeaver talks to databases through JDBC, so I built a prototype ADBC data source plugin on the non-JDBC model. Results arrive as Arrow record batches through `adbc-driver-jni`, and `AdbcResultSet` implements DBeaver's `DBCResultSet` [10]. It connects to DuckDB, SQLite, MySQL, MariaDB, Databricks, Redshift, ClickHouse, Trino, Spark and DataFusion, plus custom drivers [10]. For MySQL, ClickHouse, Trino, Spark and DataFusion, you can also install the driver with `dbc` and leave the driver library field empty, and the plugin finds the installed driver by name [10][15].

The Java side taught me that a lot of the gain depends on how the plugin turns Arrow into Java objects. Converting numeric columns a batch at a time, instead of one cell at a time, brought the DuckDB narrow case level with JDBC [11].

With the Java 25 that DBeaver 26.3.1 ships, reading 1M rows, plugin vs JDBC [11]:

| Database | Wide table (11 columns) | Narrow table (4 numeric columns) |
|---|---|---|
| DuckDB | 194 vs 1370 ms (7.0x) | 33 vs 37 ms (1.1x) |
| SQLite | 1066 vs 1600 ms (1.5x) | 200 vs 221 ms (1.1x) |
| PostgreSQL | 881 vs 1183 ms (1.3x) | 171 vs 328 ms (1.9x) |

PostgreSQL got there after I changed the plugin to read all rows through `COPY` when DBeaver asks for everything, for example in an export. Before that change it was 0.8x and 1.1x. With the published driver, the first row now arrives in 5 ms instead of more than 1 s, and peak memory went from about 930 MB to about 250 MB [11][12].

The PostgreSQL numbers also led me to the driver itself. The PostgreSQL driver in the macOS arm64 wheel is compiled without optimization, because the build script sets `CMAKE_BUILD_TYPE` without passing it to CMake. I reported it in [apache/arrow-adbc#5183](https://github.com/apache/arrow-adbc/issues/5183) and tested a fix on the Linux arm64 wheels: reading 1M numeric rows took 319 ms with the 1.13.0 wheel from PyPI and 106 ms with a `Release` build [13].

## What the three have in common

In all three tools the change has the same shape: an Arrow path next to the row path, off by default, with parity tests that pin down the type differences. The speedup changes with the driver, the data and what happens after the fetch. When the next step turns everything into JSON or Java objects, part of the gain gets spent there, and that's where the next round of work is.

Next: [What the benchmarks actually say, and what's still open upstream](what-the-benchmarks-actually-say.md).

## References

- [1] [aoelvp94/superset-adbc-arrow-demo README](https://github.com/aoelvp94/superset-adbc-arrow-demo) — prototype and benchmark, November 14, 2026 run.
- [2] [SIP-242: An opt-in Apache Arrow path from query engines to the browser](https://github.com/apache/superset/discussions/48023) — Apache Superset discussion, filed November 18, 2026.
- [3] [[DISCUSS] An opt-in Apache Arrow path from query engines to the browser](https://lists.apache.org/thread/CAHc01btZN1ChBFfLm91K10EZsgAqwpGdZ22Cy9SR_BZsW3Q-Hg@mail.gmail.com) — dev@superset, November 18, 2026.
- [4] [apache/superset#46353: feat(db): add opt-in Arrow ingest via SupersetResultSet.from_arrow](https://github.com/apache/superset/pull/46353) — pull request, and the [Postgres/ADBC follow-up on my fork](https://github.com/aoelvp94/superset/tree/feat/arrow-postgres-adbc).
- [5] [superset-adbc-arrow-demo, "Current PR" section](https://github.com/aoelvp94/superset-adbc-arrow-demo/blob/10-current-pr-results/README.md) — flag off/on measurements on apache/superset#46353, December 23, 2026 (open PR #9).
- [6] [[VOTE] SIP-242: An opt-in Apache Arrow path from query engines to the browser](https://lists.apache.org/thread/06DED1EB-580E-425D-9D14-E4E1D0EC71E4@preset.io) — dev@superset, Evan Rusackas.
- [7] [ploomber/jupysql#1083: Add Arrow-native results for ADBC DBAPI connections](https://github.com/ploomber/jupysql/issues/1083) — issue, November 16, 2026.
- [8] [ploomber/jupysql#1084: Read ADBC DBAPI results as Arrow record batches](https://github.com/ploomber/jupysql/pull/1084) — pull request, November 16, 2026.
- [9] [aoelvp94/jupysql-adbc-demo](https://github.com/aoelvp94/jupysql-adbc-demo) — prototype, benchmark and Colab notebook.
- [10] [aoelvp94/dbeaver-adbc-demo README](https://github.com/aoelvp94/dbeaver-adbc-demo) — prototype DBeaver plugin for ADBC.
- [11] [dbeaver-adbc-demo, bench/BENCH.md](https://github.com/aoelvp94/dbeaver-adbc-demo/blob/main/bench/BENCH.md) — Java 25 measurements (December 28, 2026) and "All rows through COPY" (December 29, 2026).
- [12] [dbeaver-adbc-demo PR #24: Read all rows from PostgreSQL through COPY](https://github.com/aoelvp94/dbeaver-adbc-demo/pull/24) — open, December 29, 2026.
- [13] [apache/arrow-adbc#5183: PostgreSQL driver in the macOS wheel is built without optimization](https://github.com/apache/arrow-adbc/issues/5183) — issue, December 25, 2026, and my comment of December 26, 2026.
- [14] Matthew Topol, *In-Memory Analytics with Apache Arrow*, 2nd ed., Packt, 2024, ch. 8, p. 287.
- [15] [dbc documentation](https://docs.columnar.tech/dbc/) — Columnar's command-line tool for installing ADBC drivers.
