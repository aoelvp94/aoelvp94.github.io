---
title: "Your orchestrator already knows how to launch pods"
date: 2026-12-29
lang: en
tags: [Airflow, Kubernetes, Airbyte, Cost]
series: ingestion-pods
series_order: 1
translation: orchestrator-pods
excerpt: "A while back I spent some time looking at what Airbyte actually does under the hood when it runs a sync on Kubernetes. It spins up a pod with the source connector, the destination connector, and a small process coordinating them, copies the data, and then the pod goes away."
draft: false
---

A while back I spent some time looking at what Airbyte actually does under the hood when it runs a sync on Kubernetes. It spins up a pod with the source connector, the destination connector, and a small process coordinating them (along with short check and discover pods), copies the data, and then the pod goes away.

So the piece that actually moves rows is already an ephemeral pod. Everything else stays up 24/7 just to decide when to launch it, retry it if it fails, and show you how the run went. If your team already runs Airflow, you already have a system sitting there doing that exact job.

## What keeping it separate costs

To get real numbers, I stood up a local Airbyte OSS 2.5.0 deployment (`abctl` on `kind`) and measured it completely idle, with zero syncs running. Its 9 pods took about 3 GB of memory (3,004 MB median), plus another 0.6 GB (638 MB) for the surrounding Kubernetes components, so roughly 3.6 GB before moving a single row.

```chart
title: Idle memory (Airbyte OSS 2.5.0 + kind)
max: 3642
bars:
  - label: Airbyte pods · 3,004 MB
    value: 3004
  - label: Kubernetes · 638 MB
    value: 638
    color: gray
note: Total ≈ 3.6 GB
```

On AWS, the smallest standard instance that fits that with some headroom is an 8 GiB box. An `m7g.large` in `us-east-1` is $0.0816/hour on-demand, which comes out to about $60/month ($59.57/month estimate, verified on December 28, 2026) [1]. That only covers base compute (assuming you're already paying for Airflow): no storage or backups for its metadata database, no high availability, and none of the time spent upgrading it.

Honestly, the $60 isn't even the annoying part. The annoying part is operating two schedulers, checking two places when something breaks in the morning, managing two sets of credentials, and dealing with two upgrade schedules. On top of that, you usually end up putting a sensor in Airflow waiting for the ingestion tool to finish before dbt can run.

There's also the operational cost when a security incident hits. Any always-on ingestion platform is another web UI, API, and internal database holding credentials to your source databases and warehouses. In self-managed Airbyte OSS alone, late 2026 brought a critical Connector Builder RCE (`GHSA-g35w-6r6v-h4r7`, fixed in 2.2.0 [2] and reported exploited in the wild [3]) and a November 25, 2026 advisory for compromised 2.5 platform and connector images capable of exfiltrating connection credentials, where Docker Hub pulls were paused while clean images were republished and affected teams were told to upgrade to 2.6.0 and rotate all exposed credentials immediately [4]. Any tool can have security incidents, and that's the point: when a separate ingestion platform goes down for emergency patching, credential rotation, and upgrades, ingestion stops for everyone until the whole platform is cleared and back up, instead of staying inside the single orchestrator you already secure.

## Running the sync as a regular task

When you move the sync into the orchestrator, it becomes a normal task. It runs in its own pod with the CPU and memory it asks for, and once it finishes nothing stays running. Retries, alerts, and downstream dependencies live in the same place as the rest of your pipelines.

If you don't live inside Airflow every day, these are the pieces that take over what the ingestion platform used to do:

| Component | What it is | What it replaces |
| --- | --- | --- |
| Transfer Operator | An Airflow task dedicated to moving data from a source to a destination. | The platform's sync job definition. |
| KubernetesPodOperator | Launches an isolated, ephemeral Kubernetes pod with its own image, dependencies, and CPU/RAM limits, and removes it when the run finishes. | Airbyte's ephemeral sync pod. |
| Airflow Plugin | An extension loaded inside Airflow itself to add custom UI views or operational controls, like an ingestion dashboard for row counts, durations, and cursors. | The separate ingestion platform's UI. |
| Connections / Secrets Backend | Where Airflow already stores and resolves source and destination credentials centrally. | The separate platform's internal credentials database. |

In Airflow you don't need a special operator for this. Once `KubernetesExecutor` is enabled, you can pick task by task what runs in a pod. In the prototype I built, a generated task looks like this (the same pattern works with any Airflow operator):

```python
HookContractTransfer(  # custom streaming transfer operator; works the same with any operator
    task_id="orders",
    ...,
    executor="KubernetesExecutor",
    executor_config=POD_OVERRIDE,  # 250m CPU, 512Mi memory
)
```

I tested this on a local `kind` cluster: each task ran in its own pod with the exact resources it requested (`250m` CPU, `512Mi` memory) and started in a second or less (with the image already loaded on the node).

Inside that ephemeral pod, you also get to pick the simplest tool that fits the source. Instead of keeping a whole separate ingestion platform running and patched 24/7, a task pod can use official provider SDKs, lightweight libraries like `dlt`, or straightforward custom transfer logic, reusing your orchestrator's existing secrets, permissions, and deployment pipeline.

The usual objection is maintenance. For a long time, paying for a separate ingestion platform was also a way to avoid owning connectors, their dependencies, and every upstream change in an API or a database. With an Agentic Development Lifecycle (ADLC), that upkeep is much lighter. Agents and reusable skills can generate or update the transfer pods and DAGs, install or adjust dependencies when a source needs them, check the changelog of an API or a database when something upstream changes, and run parity checks before a change is deployed.

## When this isn't worth doing

There are three pretty clear cases where I wouldn't touch anything:

- If you don't already run an orchestrator, you aren't dropping a platform; you're just trading one for another.
- If most of your sources are SaaS APIs, the real reason you pay for an ingestion platform is its connector catalog and someone else fixing connectors when an API breaks.
- If non-engineers set up and monitor syncs, a UI for configuring sources and checking status is genuinely valuable, and a Python file in a repo is not a substitute.

If most of what you pull is databases and you already operate Airflow, though, it's worth doing the math.

Launching the pod from Airflow is the easy part. Where things actually get tricky (and where most of the bugs showed up) is inside the pod when a run dies halfway through. That's what I cover in [What a pod has to do to replace a sync](/blog/what-a-pod-has-to-do-to-replace-a-sync/).

## References

- [1] [Amazon EC2 On-Demand Pricing](https://aws.amazon.com/ec2/pricing/on-demand/) — AWS (`m7g.large` Linux in `us-east-1`, verified December 28, 2026).
- [2] [Remote code execution via Connector Builder custom components when unsafe code is disabled (`GHSA-g35w-6r6v-h4r7`)](https://github.com/airbytehq/airbyte/security/advisories/GHSA-g35w-6r6v-h4r7) — Airbyte GitHub Security Advisories, October 17, 2026.
- [3] [JVN#12040144: Airbyte vulnerable to arbitrary code execution](https://jvn.jp/en/jp/JVN12040144/index.html) — JPCERT/CC (Japan Vulnerability Notes), November 4, 2026.
- [4] [Security advisory for open-source users: Java4Shell fix & compromised images](https://airbyte.com/blog/advisory-for-open-source) — Airbyte, November 25, 2026 (updated November 26, 2026).
