---
title: "Every tool rebuilds the same driver: the case for ADBC and Arrow"
date: 2026-12-29
lang: en
tags: [ADBC, Apache Arrow, Airflow, Superset, dbt, Open Source]
series: "The ADBC revolution, one tool at a time"
series_order: 1
translation: adbc-every-tool-same-driver
excerpt: "At dbt Summit 2026 I watched Matt Topol talk about a year of building ADBC drivers, and one idea stuck with me: a lot of client code still moves data row by row, and every tool ends up solving that on its own."
draft: false
---

At dbt Summit 2026 I watched Matt Topol's breakout session, "ADBC in production: zero-copy, non-zero problems" [1][2]. He went through a year of building ADBC drivers at Columnar, and one part stayed with me. Databases went vectorized years ago, but a lot of the client code that talks to them still moves data row by row. The dbt Labs write-up of the talk puts it well: row-oriented client protocols quietly became the real bottleneck [2].

ADBC (Arrow Database Connectivity) is a vendor-neutral standard that gives applications one API for talking to many database drivers, and every driver hands data back in Apache Arrow's columnar format instead of the mostly row-oriented ODBC and JDBC APIs [2][3][17]. dbt v2 uses it as the core communication layer for its adapters, and Airflow, dltHub and Power BI have adopted it too [2]. Two years earlier, Topol's book still described ADBC as waiting for that kind of adoption from big apps like Airflow and dbt [17]. If ADBC is new to you, Hoyt Emerson's introduction walks through connections, cursors and bulk ingest in Python [18].

What I took from the talk was less about any single tool and more about the ecosystem. Airflow, Superset, JupySQL, DBeaver and the scripts we write around dbt all read results or write rows, and each one has its own drivers, its own conversions and its own idea of how a result should look in memory. When one of them learns to keep data in Arrow, the others don't automatically benefit. So I started what I call, half jokingly, an ADBC revolution: take the same idea to each community and see where it fits, instead of watching each project solve the same problem separately.

This series is the log of that work.

## Where the time goes

The pattern repeats across tools. A query runs, the driver decodes the result into rows, the client turns each row into Python or Java objects, and then the next layer converts those objects again into whatever it needs: a DataFrame, JSON for a browser, rows to insert somewhere else. That last step often turns the rows back into columns for pandas, Polars or a chart, so consumers pay twice. With a row store like Postgres the conversion doesn't disappear; it moves into the driver, which is why streaming `COPY` still shows up later in this series [17].

In Superset, for example, `SupersetResultSet` is usually built from Python rows even when the engine can already produce a `pyarrow.Table` [4]. In Airflow, `GenericTransfer` reads with `get_records` and writes with `insert_rows`, so the data passes through Python lists of rows between two databases [5]. In JupySQL, results from an ADBC connection still went through `fetchmany()` / `fetchall()` and became Python rows before `.PolarsDataFrame()` could run [6].

Each conversion costs CPU and memory, and the cost grows with the number of rows and columns. With Arrow, the result arrives as columns in a format that pandas, Polars, DuckDB and many other libraries can read directly.

## What I worked on

Over the last couple of months I built prototypes and benchmarks in several places, and took some of them upstream:

- **Airflow.** I changed `AdbcHook.insert_rows` so it uses the driver's bulk ingest by default. It was merged and shipped in the apache-arrow provider 0.2.0 [7][8]. I also benchmarked ADBC against libpq and ODBC in transfer operators [9].
- **Superset.** I proposed SIP-242, an opt-in Arrow path from query engines to the browser [10], and opened the first implementation PR, which builds `SupersetResultSet` from Arrow [11].
- **JupySQL.** I opened an issue and a PR so `%sql` results from ADBC connections are read as Arrow record batches [6][12].
- **DBeaver.** I built a prototype ADBC data source plugin in Java and benchmarked it against JDBC [13].
- **dbt.** I benchmarked the ways raw data gets loaded before `dbt build`, including ADBC ingest [14].
- **arrow-adbc.** I reported that the PostgreSQL driver in the macOS wheel is built without optimization [15].

## ADBC is one option among several

Working through these tools taught me that ADBC is a good default for moving data between systems, and that each engine still has its own fast path. DuckDB's own `read_parquet` loads faster than ADBC ingest into DuckDB [14]. For moving data from Postgres to Postgres, in another project I found that streaming Postgres `COPY` beat ADBC, both in CPU time and in memory. Part of the reason is that the PostgreSQL ADBC driver reads results through `COPY` too, and there is room to make that faster; an ADBC maintainer said as much in an Airflow issue [16].

So the interesting question for each tool is where the row conversion happens and whether Arrow can skip it, and the answer depends on the driver, the types and what the tool does with the data afterwards.

## Installing drivers can be shared too

Each tool also has its own way of getting drivers onto a machine. Columnar has a command-line tool that can replace that, `dbc`: you run something like `dbc install postgresql`, and it registers the driver through an ADBC driver manifest [19][20]. A tool that looks up drivers through the ADBC driver manager can then open it by name, for example with `driver="postgresql"` in Python [20]. Some of the drivers available through `dbc`, like Teradata's, require a license [19].

## The rest of the series

- [Part 2: Airflow already had AdbcHook. It just wasn't using bulk ingest](airflow-already-had-adbchook.md)
- [Part 3: From rows to Arrow on the way out: Superset, JupySQL and DBeaver](from-rows-to-arrow-on-the-way-out.md)
- [Part 4: What the benchmarks actually say, and what's still open upstream](what-the-benchmarks-actually-say.md)

## References

- [1] [ADBC in production: zero-copy, non-zero problems](https://www.youtube.com/watch?v=ZRYPAtL-Q5I) — Matt Topol, dbt Summit 2026 breakout session (dbt Labs on YouTube).
- [2] [What a year of building ADBC drivers taught Columnar about zero-copy's non-zero problems](https://www.getdbt.com/blog/columnar-adbc-drivers-zero-copy-lessons) — dbt Labs, Daniel Poppy, October 27, 2026.
- [3] [ADBC documentation](https://arrow.apache.org/adbc/) — Apache Arrow.
- [4] [aoelvp94/superset-adbc-arrow-demo](https://github.com/aoelvp94/superset-adbc-arrow-demo) — prototype of an Arrow-native result path for Superset.
- [5] [GenericTransfer source, apache/airflow](https://github.com/apache/airflow/blob/main/providers/common/sql/src/airflow/providers/common/sql/operators/generic_transfer.py) — reads with `get_records`, writes with `insert_rows`.
- [6] [ploomber/jupysql#1083: Add Arrow-native results for ADBC DBAPI connections](https://github.com/ploomber/jupysql/issues/1083) — issue, November 16, 2026.
- [7] [apache/airflow#76363: Use bulk ingest in AdbcHook.insert_rows when fast_executemany is set](https://github.com/apache/airflow/pull/76363) — merged November 3, 2026.
- [8] [apache-airflow-providers-apache-arrow changelog](https://airflow.apache.org/docs/apache-airflow-providers-apache-arrow/stable/changelog.html) — 0.2.0, November 9, 2026.
- [9] [aoelvp94/airflow-adbc-vs-odbc-bench](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) — Airflow AdbcHook vs OdbcHook bulk/transfer benchmarks.
- [10] [SIP-242: An opt-in Apache Arrow path from query engines to the browser](https://github.com/apache/superset/discussions/48023) — Apache Superset discussion.
- [11] [apache/superset#46353: feat(db): add opt-in Arrow ingest via SupersetResultSet.from_arrow](https://github.com/apache/superset/pull/46353) — pull request.
- [12] [ploomber/jupysql#1084: Read ADBC DBAPI results as Arrow record batches](https://github.com/ploomber/jupysql/pull/1084) — pull request, November 16, 2026.
- [13] [aoelvp94/dbeaver-adbc-demo](https://github.com/aoelvp94/dbeaver-adbc-demo) — prototype DBeaver plugin for ADBC.
- [14] [aoelvp94/dbt-adbc-ingestion-bench](https://github.com/aoelvp94/dbt-adbc-ingestion-bench/tree/04-results-and-readme) — benchmark of load paths for dbt (README and results on the `04-results-and-readme` branch).
- [15] [apache/arrow-adbc#5183: PostgreSQL driver in the macOS wheel is built without optimization](https://github.com/apache/arrow-adbc/issues/5183) — issue, December 25, 2026.
- [16] [apache/airflow#77606: Idea: streaming COPY-based transfer operator for PostgreSQL → PostgreSQL](https://github.com/apache/airflow/issues/77606) — see zeroshade's comment of December 2, 2026 on COPY improvements in the PostgreSQL ADBC driver.
- [17] Matthew Topol, *In-Memory Analytics with Apache Arrow*, 2nd ed., Packt, 2024, ch. 8, pp. 265–269; ch. 12, p. 369.
- [18] [ADBC: An Intro to NextGen Database Connections](https://thefulldatastack.substack.com/p/adbc-an-intro-to-nextgen-database) — Hoyt Emerson, The Full Data Stack, January 15, 2026. Made in partnership with Columnar.
- [19] [dbc documentation](https://docs.columnar.tech/dbc/) — Columnar, including [private drivers](https://docs.columnar.tech/dbc/guides/private_drivers/).
- [20] [ADBC driver manifests](https://arrow.apache.org/adbc/current/format/driver_manifests.html) — Apache Arrow.
