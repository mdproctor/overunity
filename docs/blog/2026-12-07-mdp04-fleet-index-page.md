---
layout: post
title: "Fleet Health: One Dashboard for All Your Pipelines"
date: 2026-12-07
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [dashboard, federation, health-score, monitoring]
---

# Fleet Health: One Dashboard for All Your Pipelines

The federated dashboard (#101) already let you aggregate build data from multiple Workers. The multi-topology view (#95) already showed dependency-aware pipeline visualisations. What was missing was the monitoring question: across all my pipelines, is anything broken?

That's what the fleet index page answers. It sits at the top of the federated sources landing — a health card that shows the fleet state before you drill into any individual topology.

## What it looks like

The breakdown is the headline, not a worst-of number. I wanted to avoid the statistical trap where worst-of becomes chronically alarming at scale — if you have 10 pipelines each healthy 95% of the time, worst-of shows degraded 40% of the time. Instead the fleet card shows:

```
● 7 healthy  ● 1 warning  ● 0 critical  ○ 2 no data
Worst: pipeline-x (Org B) — 55
```

The worst pipeline is called out explicitly when it's below the green threshold, but it doesn't claim to represent fleet health — the breakdown does. When everything is green, the card collapses to "All 10 pipelines healthy" and gets out of the way.

Alert banners appear only when warning or critical pipelines exist, with critical listed first. The topology cards pick up health badges and color-coded left borders. The rankings table gets a health column sorted worst-first so the most concerning pipeline is always at the top.

<img src="images/fleet-health-data-flow.svg" alt="Fleet health data flow" width="720">

## Reusing what exists

The key design decision — and the one I almost got wrong — was the health score formula. I initially designed a new ad-hoc composite: pass rate as a base, with penalties for flaky tests, negative trends, and last-build failures. It seemed reasonable enough.

The decision review caught it. There's already a comprehensive health score system built under issue #25, running in the Turso Worker. It computes a 4-component weighted score — pass rate, heal effectiveness, time stability, and flaky rate — with configurable time windows, weight redistribution when heal data is absent, and graceful degradation. It returns thresholds in the response payload.

My new formula would have created a parallel scoring system where the same pipeline showed different health numbers on the fleet index versus the per-topology dashboard. The fix was simple: fetch the existing `/storage/health-score` endpoint and use what it returns, including its thresholds.

This pattern repeats across the implementation. The thresholds (green >= 80, yellow >= 60) come from the endpoint response, not from hardcoded constants. The fleet breakdown reads them. The topology card badges read them. The rankings table reads them. If the thresholds change in the Turso Worker, every view picks up the change automatically.

## Graceful degradation

The federated dashboard aggregates data from multiple Workers, and not all of them run the Turso storage backend. Sources without it simply have no health scores — the fleet card shows them as "no data" with a hollow grey dot, distinct from "healthy" (green). The rankings table pushes null-health rows to the bottom rather than treating them as the worst case. The fleet card itself hides entirely when running against a single source (the per-topology dashboard already shows health in that case) or when no source has health data at all.

## What the code review found

Claude's code review caught three real bugs. The CSS variables `--green`, `--yellow`, `--red` were referenced throughout the new code but never defined in the `:root` block of `index-pages.html` — the sibling file `index.html` defines them, but each file has its own scope. All health color indicators would have rendered as invisible. One-line fix to `:root`.

The `healthTierClass()` helper hardcoded thresholds at 80/60 while `computeFleetBreakdown()` read them from the endpoint response. If the endpoint ever returned different thresholds, topology cards and the fleet card would disagree about the same pipeline's status. Threading the thresholds parameter through every call site fixed it.

The rankings table sort put null-health rows at the top — position one in a "worst-first" table — when the spec explicitly said to exclude them from worst-of ordering. A sign flip in the comparator.

## What this opens up

The fleet index is the first view that treats Overunity as a monitoring tool rather than a build runner. The health card, the alert banners, the breakdown row — these are the kind of affordances that make a developer check the dashboard proactively rather than only after a build fails. The next step is push notifications: when a pipeline crosses a threshold, emit an event that integrates with the existing event backend (#19). The infrastructure for that is already in place — the heal feedback loop emits events, the event backends route them, the dashboard renders them. Fleet-level alerts just need to plug into the same machinery.
