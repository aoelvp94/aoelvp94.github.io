---
title: "Airflow already had AdbcHook. It just wasn't using bulk ingest"
date: 2026-12-29
lang: en
tags: [Airflow, ADBC, Apache Arrow, Open Source]
series: "The ADBC revolution, one tool at a time"
series_order: 2
translation: adbc-airflow-adbchook
excerpt: "Airflow ships AdbcHook in its apache-arrow provider, so I expected ADBC connections to load data in Arrow batches. When I looked at insert_rows, it was building Arrow batches and then binding them like rows."
draft: false
---

Airflow ships `AdbcHook` in its apache-arrow provider, so when I started looking at ADBC in Airflow I expected ADBC connections to load data in Arrow batches. Then I read `insert_rows`.

## What insert_rows was doing

`AdbcHook.insert_rows` built an Arrow `RecordBatch` for each `commit_every` chunk, and then bound it with `cursor.executemany`. Several ADBC drivers run a bound stream once per row, so the data went into Arrow and straight back out as rows. That bind-insert loop is exactly the overhead bulk ingest exists to avoid, so the hook was paying for the Arrow conversion and still binding row by row [7]. There was a `fast_executemany` flag, but it only set `cursor.fast_executemany` inside `suppress(AttributeError)`, which did nothing [1].

The fix in [apache/airflow#76363](https://github.com/apache/airflow/pull/76363) sends that flag to `cursor.adbc_ingest` in append mode and makes `fast_executemany` the default. `executemany` stays available with `fast_executemany=False`, and `replace=True` still binds, because bulk ingest can't carry the dialect's conflict clause — and Airflow's `replace` means upsert-style row replacement, not ADBC's replace mode that drops and recreates the table [1][7]. It was merged on November 3, 2026, and released in apache-airflow-providers-apache-arrow 0.2.0 on November 9 [2].

The PR measured 1M rows with 4 columns against PostgreSQL 16 [1]:

| `commit_every` | bind (`fast_executemany=False`) | ingest (`fast_executemany=True`) |
|---|---:|---:|
| 1000 | 17.99 s | 2.87 s |
| 10000 | 17.68 s | 1.11 s |

## Where the operators still go through rows

Changing the hook helps every caller of `insert_rows`, and `GenericTransfer` is one of them. On current `main`, `GenericTransfer` still reads each page with `source_hook.get_records(...)` and passes that list of Python rows to `destination_hook.insert_rows(...)` [3]. With an ADBC destination, `insert_rows` now turns those rows back into a `RecordBatch` and ingests it [4]. The write got faster, and the read side still materializes rows in Python.

That's the part I wanted to measure, so I built [airflow-adbc-vs-odbc-bench](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) [5]. It runs Airflow 3.3.2 with PostgreSQL 18 and compares libpq, ODBC and ADBC on the same server, with the same SQL and 1,000,000 rows. These runs used apache-arrow provider 0.1.1, before #76363 [5].

Stock `GenericTransfer`, N=1,000,000 [5]:

| Path | Time |
|---|---:|
| Stock `GenericTransfer`, libpq | 14.320 s |
| Stock `GenericTransfer`, ADBC | 28.443 s |
| Stock `GenericTransfer`, ODBC | 60.513 s |
| `AdbcArrowTransfer` (writes with `adbc_ingest`) | ~3.4–4.2 s |
| `CapabilityGenericTransfer`, Arrow on both ends | 2.765 s |

`SQLExecuteQueryOperator` with `INSERT...SELECT` landed around 2.6–2.9 s on all three connections, because that work happens inside the database [5]. The client protocol matters when the worker itself moves the data.

`AdbcArrowTransfer` is a small local operator that writes the destination with `adbc_ingest`. `CapabilityGenericTransfer` goes one step further: I added two local protocols, `RecordBatchReadable` and `RecordBatchWritable`, and when both hooks support them the helper streams RecordBatches from source to destination. Otherwise it falls back to `get_records` and `insert_rows` [5]. With Arrow on both ends it took 2.765 s, 11.35× faster than stock `GenericTransfer` on ADBC in that run [5]. After each load I checked `COUNT(*)` and an ordered md5 against the source, and the copies matched [5]. Outside Airflow, the same pattern is `fetch_record_batch()` on one ADBC connection passed to `adbc_ingest` on another; Hoyt Emerson's ADBC introduction has a Postgres to DuckDB example [8].

```chart
title: Moving 1,000,000 rows between Postgres tables in Airflow
bars:
  - label: Stock GenericTransfer, ADBC · 28.443 s
    value: 28.443
    color: gray
  - label: Stock GenericTransfer, libpq · 14.320 s
    value: 14.320
    color: gray
  - label: AdbcArrowTransfer · 3.409 s
    value: 3.409
  - label: CapabilityGenericTransfer, Arrow both ends · 2.765 s
    value: 2.765
    color: green
note: airflow-adbc-vs-odbc-bench README, N=1e6, apache-arrow provider 0.1.1
```

At the hook level, the same repo compares bulk insert and bulk select on Postgres: 18.005 s vs 2.082 s for inserts (8.65x), and 0.960 s vs 0.426 s for selects (2.25x). On a DuckDB file, inserts went from 622.421 s with `executemany` to 0.658 s with Arrow ingest [5].

## Memory stays tied to the batch

In [airflow-generic-transfer-contract-demo](https://github.com/aoelvp94/airflow-generic-transfer-contract-demo), my prototype of one generic transfer operator built on hook contracts, I checked whether Arrow batches fit that contract. With 1,000,000 rows, Arrow end to end took 0.543 s, and peak memory went from 79.7 MB before the transfer to 94.5 MB after. Turning the same Arrow data into rows and then writing it took 0.549 s, with memory going from 79.8 MB to 344.1 MB [6]. `GenericRecordTransfer` streamed the batches without knowing they were Arrow [6]. With batches streaming through, memory follows the batch size, not the table size [7].

## What I'd like to see next

The #76363 description already names the follow-up: Arrow read/write protocols in `common.sql` so `GenericTransfer` can move RecordBatches end to end [1]. The capability prototype is my sketch of that. It fits the direction of AIP-132, which moves transfer logic into hooks behind one generic operator, and the contract demo shows that a batch-oriented contract can carry Arrow without special cases.

Another small change I'd like is for `AdbcHook` to accept the name of a driver installed with `dbc`, like `postgresql`; today it expects the name of a Python package such as `adbc_driver_postgresql` [4][9].

For now, the practical lesson I keep from this is to look at what the operator does with the connection. An ADBC connection helps once the code on top of it reads and writes batches.

Next: [From rows to Arrow on the way out: Superset, JupySQL and DBeaver](from-rows-to-arrow-on-the-way-out.md).

## References

- [1] [apache/airflow#76363: Use bulk ingest in AdbcHook.insert_rows when fast_executemany is set](https://github.com/apache/airflow/pull/76363) — merged November 3, 2026.
- [2] [apache-airflow-providers-apache-arrow changelog](https://airflow.apache.org/docs/apache-airflow-providers-apache-arrow/stable/changelog.html) — 0.2.0, November 9, 2026.
- [3] [GenericTransfer source, apache/airflow](https://github.com/apache/airflow/blob/main/providers/common/sql/src/airflow/providers/common/sql/operators/generic_transfer.py) — `get_records` on the source, `insert_rows` on the destination.
- [4] [AdbcHook source, apache/airflow](https://github.com/apache/airflow/blob/main/providers/apache/arrow/src/airflow/providers/apache/arrow/hooks/adbc.py) — `insert_rows` converts rows to `RecordBatch` objects and loads them with bulk ingest by default.
- [5] [aoelvp94/airflow-adbc-vs-odbc-bench README](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) — operator matrix and Phase-2 timings measured November 3, 2026, and [BENCHMARK.md](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench/blob/main/BENCHMARK.md).
- [6] [aoelvp94/airflow-generic-transfer-contract-demo](https://github.com/aoelvp94/airflow-generic-transfer-contract-demo) — README, "Arrow/ADBC fit check", and [benchmarks/results/BENCH_ADBC.md](https://github.com/aoelvp94/airflow-generic-transfer-contract-demo/blob/main/benchmarks/results/BENCH_ADBC.md), captured November 19, 2026.
- [7] Matthew Topol, *In-Memory Analytics with Apache Arrow*, 2nd ed., Packt, 2024, ch. 8, pp. 276, 288–289.
- [8] [ADBC: An Intro to NextGen Database Connections](https://thefulldatastack.substack.com/p/adbc-an-intro-to-nextgen-database) — Hoyt Emerson, The Full Data Stack, January 15, 2026. Made in partnership with Columnar.
- [9] [dbc documentation](https://docs.columnar.tech/dbc/) — Columnar's command-line tool for installing ADBC drivers.
