---
title: "From an ingestion platform to pods in your orchestrator: how to migrate without reloading everything"
date: 2026-12-29
lang: en
tags: [Airflow, Airbyte, Migration]
series: ingestion-pods
series_order: 3
translation: migration-without-reload
excerpt: "In real life nobody shuts off their ingestion platform on a Friday afternoon and flips on a new one Monday morning. Dashboards depend on those tables, and nobody wants to backfill large tables from scratch."
draft: false
---

In real life nobody shuts off their ingestion platform on a Friday afternoon and flips on a new one Monday morning. Dashboards depend on those tables, and nobody wants to backfill large tables from scratch.

In the first two posts I covered [why orchestrator pods are worth looking at](/blog/your-orchestrator-already-knows-how-to-launch-pods/) and [what has to happen inside the pod when things break](/blog/what-a-pod-has-to-do-to-replace-a-sync/). Here is the migration flow I built to move connections from Airbyte to Airflow without breaking what already works.

## 1. Inventory, with caveats

I started by exporting connection definitions from the Airbyte API (without passwords) and tagging each stream: what can move directly, what moves with caveats, what should stay in Airbyte, and what isn't supported.

The caveats ended up being the most useful part of that list. Finding out ahead of time that a column changes type saves you from discovering it Monday morning when a dbt model fails.

## 2. Generate DAGs instead of maintaining them by hand

Writing one DAG by hand is fine, but once you have fifty you end up with fifty slightly different variations. Since the definitions already lived in Airbyte, generating the DAGs from that export kept me from copy-pasting boilerplate and made it easy to change a timeout or retry policy in one place.

That generation step is also where an Agentic Development Lifecycle (ADLC) fits. Instead of maintaining each DAG and its dependencies by hand, agents and reusable skills can produce or update the transfer pods and DAGs from the exported definitions, install dependencies when a source needs them, and check the changelog of an API or a database before a change goes out.

## 3. Diff tables, not logs

Both pipelines finishing green doesn't prove they loaded the same data. The only check I trusted was pointing both tools at the same source and comparing the resulting tables row by row: values, types, nulls, and metadata.

Normal rows almost always match. Differences show up when you throw awkward cases at them:

- two rows sharing the same cursor value right on the boundary between one sync and the next;
- a late-arriving row;
- a null cursor;
- a `VACUUM FULL` on the source table between syncs;
- a `NaN` in a numeric column (which actually broke a snapshot in one of my CDC tests before I fixed it).

In a comparison against Airbyte OSS 2.5.0 with one million rows (1,000,005 rows, two incremental connections, two syncs each, running with `LocalExecutor`), all 8 table comparisons matched. On the initial load, the new pipeline took between a third and a quarter of the time and used roughly a tenth of the CPU.

## 4. Handing over the cursor

To avoid reloading a large table from scratch, you have to bring the cursor along. Airbyte already tracks how far it read on each stream and exposes that state over its API, so the new pipeline can pick up from that point on the same tables.

I tested this against a real Airbyte instance: Airbyte ran the first 3 syncs, then the Airflow DAG took over and ran the next 9. After every sync I compared the table against a baseline where Airbyte just kept running on its own: 24 out of 24 comparisons matched with zero differences (18 after the handover, across both `append` and `dedup`).

This works directly for cursor-based Postgres streams (`cursor_based`); CDC, `xmin`, and `ctid` streams start fresh. And disable the old stream before turning on the new one: two tools writing to the same table at once is the fastest way to mess up a migration.

## 5. Moving gradually, and when the savings actually show up

Anything you don't want to move (SaaS connectors, for instance) can stay in Airbyte and get triggered from the same Airflow DAG. That gives you one place to look from day one, even while the platform stays up.

The catch is that as long as even one stream remains in Airbyte, you're still paying for the platform. You only get the savings once you can turn it off completely, so before starting it's worth checking which streams would block you from shutting it down.

## What you miss once the UI is gone

The first thing you feel after turning Airbyte off is missing the screen. Opening a connection and immediately seeing how many rows each sync pulled, how long it took, and where the cursor sits is really convenient. Airflow doesn't give you that out of the box, so you have to build it. In my setup I covered it with Airflow plugins built both to track each ingestion and to bring back the same day-to-day operational features you get in an ingestion platform, all open source and without paying extra licensing or platform costs. If you ever do this migration, I wouldn't leave that for last, because whoever checks that screen every day is going to ask for it on the first Monday.

The other thing to handle before shutting down the old platform is metadata and past ingestion runs. Beyond the latest cursor needed to resume each stream, it's worth taking the connection definitions, states, and historical sync logs (timestamps, row counts, durations, and failures) with you, either by importing that history into your own Airflow tables and plugins so you keep full continuity, or at minimum keeping a read-only dump for auditing before turning off the internal database.

## Where things stand

So far everything has run end-to-end on Airflow with Postgres and MySQL as sources into Postgres and S3, plus Postgres into Iceberg and Delta Lake. The next step is validating the generated BigQuery, Snowflake, and Databricks DAGs against real cloud warehouses.

What you can expect from this flow is fairly concrete: connections move stream by stream, cursor-based tables keep their history instead of being reloaded, the destination tables match the old pipeline when you compare them row by row, and day-to-day operation stays in the orchestrator you already run. The ongoing work after the move is mostly keeping dependencies and upstream changes in shape, and that is the part skills and agents make lighter.

If you already run Airflow and most of your sources are databases, what stuck with me after breaking this setup a few thousand times is that launching the pod isn't the real work. The real work is all the edge cases around it: clean retries, sessions Postgres doesn't drop when a node dies, cursors that never go backward, and some way to see what ran without missing Airbyte's UI.
