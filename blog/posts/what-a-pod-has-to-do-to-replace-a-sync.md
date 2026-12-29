---
title: "What a pod has to do to replace a sync"
date: 2026-12-29
lang: en
tags: [Airflow, Kubernetes, Postgres, Reliability]
series: ingestion-pods
series_order: 2
translation: pod-failures
excerpt: "You can write the first version of a pod-based sync in an afternoon: run a SELECT against the source, INSERT into the destination, and call it a day. That works fine right up until a pod gets killed halfway through."
draft: false
---

You can write the first version of a pod-based sync in an afternoon: run a `SELECT` against the source, `INSERT` into the destination, and call it a day. That works fine right up until a pod gets killed halfway through.

For an incremental sync to actually hold up, after any failure the target table has to end up looking like the failure never happened. *(If you want the context on why I tested this in the first place, see [Your orchestrator already knows how to launch pods](/blog/your-orchestrator-already-knows-how-to-launch-pods/).)*

## Order of operations

Each run has to stick to three steps in order:

1. Read the previous state to see where the last sync stopped (for example, the latest `updated_at`).
2. Read from that point and write the rows to the destination.
3. Save the new state, only after the data is actually published.

Because the pod disappears when it exits, it can't hold state locally. The cursor has to live outside, either in a small table in your database or in your orchestrator's state store (in Airflow 3.4 I used the asset state store).

If you swap steps 2 and 3, you lose rows silently. Save the cursor before publishing and get killed in between, and those rows are gone while the next run turns green.

## Avoiding half-written tables

To keep readers from seeing partial loads, rows land in a staging table first and only get promoted into the final table in a single transaction once everything is copied. If the pod dies mid-copy, anyone querying the table keeps seeing the previous snapshot.

Two details here each cost me a real bug:

- At first I reused one staging table per stream. When one run died, the next run also died, and someone reran the first one, that first run promoted whatever the second run had left behind and dropped rows. Staging tables have to be scoped to a single run.
- Rerunning an older task could overwrite the newer cursor with an older one, making the next sync re-read data that was already loaded. The cursor should never move backward.

## The gap between publishing and saving the cursor

Even when everything is structured cleanly, there is always a tiny window between committing the final table and writing the new cursor.

A retry of the same run can close that gap: before promoting, the task records outside (in a per-run checkpoint) which staging table it is about to publish. When Airflow retries it, the retry sees the checkpoint and finishes that load instead of starting a new one.

If retries are exhausted and a brand-new run starts, it re-reads from the last saved cursor. With deduplication you don't notice; in *append* mode you get duplicate rows. That's the same *at-least-once* guarantee Airbyte gives you.

## Keeping memory flat as tables grow

You set the pod's memory limit before you know how big the table will be six months from now. If your task pulls the full result set into memory before writing, it will eventually OOM. You have to stream both reads and writes.

Measuring the copy process from Postgres to Postgres using `COPY`, peak memory was 156 MB for one million rows and 155 MB for five million rows: memory in flight stays flat regardless of table size.

## Breaking it on purpose

The thing that caught the most bugs wasn't code review. It was a harness that ran the sync, killed it at every possible step (every query, every commit, every state write), let the retry run, and diffed the final table against an untouched run. Both the staging and cursor bugs above came straight out of that harness.

I started by killing local processes: 6,422 mid-flight kills across 7,079 test cases covering Postgres, MySQL, S3, Delta, Iceberg, and APIs, and every single one recovered on retry with no lost or duplicated rows. After that I moved the incremental Postgres-to-Postgres sync onto real pods in a `kind` cluster and killed 68 mid-sync (66 containers with `SIGKILL` and 2 force-deleted pods). Airflow's retry finished all 68 with zero lost or duplicated rows, taking a median of 85 seconds from kill to completion (60 of those seconds are the DAG's `retry_delay`). In the same test, one million rows went through a pod capped at 512 MB.

I also ran the same kill test against Airbyte OSS 2.5.0: 46 killed syncs on Postgres to Postgres (25 in *append* and 21 in *dedup*). Airbyte doesn't lose rows either; the only difference showed up in *append* mode when the kill lands right between publishing and saving state, where Airbyte's retry duplicates the batch (2 out of 25 cases).

## The bug that only showed up when I killed the node

Killing pods and containers doesn't test everything in Kubernetes. I hadn't killed a whole node yet, and when I did, a much nastier bug popped up.

I set up a two-worker `kind` cluster and took down the worker running the syncs (first by cutting its network, then by stopping the node). When a node disappears like that, nobody sends a TCP close. From Postgres's point of view, the client is still connected with an open transaction holding a lock on the staging table. Airflow noticed the node was gone and scheduled the retry on the other worker, where it sat waiting on a lock held by a pod that no longer existed.

In one run the retry was still stuck at 20 minutes until the test script killed the dead session by hand. In another it waited almost 10 minutes for TCP to give up. Under Linux defaults, if there's nothing queued to send, a silent connection can hang around for over two hours.

The fix was setting four parameters **per session** when connecting to Postgres so the server drops a silent client after ~2 minutes: `tcp_keepalives_idle`, `tcp_keepalives_interval`, `tcp_keepalives_count`, and `tcp_user_timeout`. With those set, the retry stopped blocking and the sync recovered on its own in just over 6 minutes (6 min 15–18 s): a little over 5 minutes is Airflow's default timeout to mark a task dead (`task_instance_heartbeat_timeout`, 300 s), 1 minute is `retry_delay`, and the retry itself took 4 to 6 seconds.

```chart
title: Recovery after node loss
bars:
  - label: Hung until manual kill · 20 min
    value: 20
  - label: TCP timeout · ~10 min
    value: 10
    color: gray
  - label: Per-session params · ~6 min
    value: 6
    color: green
```

That covers the hard parts of running a sync inside a pod. If you missed the architecture and cost context, it's in [Your orchestrator already knows how to launch pods](/blog/your-orchestrator-already-knows-how-to-launch-pods/); in the third post I go through [From an ingestion platform to pods in your orchestrator: how to migrate without reloading everything](/blog/how-to-move-without-reloading-everything/).
