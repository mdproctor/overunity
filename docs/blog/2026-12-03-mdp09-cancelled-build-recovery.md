---
layout: post
title: "Cancelled Builds Were Invisible"
date: 2026-12-03
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [storage, dashboard, reactor, finalize]
---

# Cancelled Builds Were Invisible

Cancel a build mid-run and overunity pretends it never happened. No storage record, no dashboard archive, no counter update. The dashboard shows "in progress" forever. Historical queries return nothing. If you're tracking build health or flaky tests, the cancelled run's data — however much of it existed — is gone.

The root cause is a single condition in reactor.yml. The finalize job runs with `if: always() && !cancelled()`. That second clause means the entire finalize sequence is skipped when the workflow is cancelled. Dashboard finalization, storage flush, counter flush — all gated behind a job that never starts.

This was deliberate. The original reasoning was that cancelled builds shouldn't pollute history with partial data marked as failure. That's the right instinct with the wrong fix. The answer isn't to drop the data — it's to label it correctly.

## What changed

Three things, all in the finalize path:

**The job itself now runs on cancellation.** The condition changes from `always() && !cancelled()` to `always()`. GitHub Actions gives `always()` jobs a grace window after cancellation, so the finalize steps have time to execute.

**A new conclusion value flows through the pipeline.** `assemble-storage-payload.py` accepts a `--cancelled` flag that sets `conclusion: 'cancelled'` in the flush payload. `update-progress.sh finish cancelled` marks any in-progress phases as `cancelled` rather than `failure`. The distinction matters: `failure` means the code broke; `cancelled` means someone (or something) stopped the run. Downstream consumers — dashboards, health score calculations, flaky test rankings — can distinguish between the two.

**Auto-retry no longer fires on cancellation.** The auto-retry step was gated only on `build_ok != 'true'`, which includes cancelled builds. Without a guard, cancellation triggers `auto-retry.sh`, which looks for a failed level, finds none (all levels are `cancelled`, not `failure`), falls through to its "can't determine failed level" path, and dispatches a full rebuild. That's the opposite of what a user wants when they hit cancel.

![Before and after: finalize flow on cancelled builds](images/cancelled-build-finalize-flow.svg)

## Partial data is correct data

A cancelled build that completed levels 1-3 before cancellation has real data for those three levels — test counts, durations, flaky test detections, healing events. The phases that never started simply don't appear. The phases that were mid-execution get marked `cancelled` with whatever partial data the dashboard had captured before the interruption.

This is strictly better than the previous behaviour. The storage record captures what happened. The dashboard archives it out of "in progress" into history with the right conclusion. The counters record it. And none of it is labelled `failure`, so it doesn't skew failure-rate metrics.

The init script already had a safety net — on the next build, it archives stale in-progress entries as `cancelled`. That path is still there but is now a fallback rather than the only mechanism. Builds that are cancelled and never re-run were the gap: no subsequent init to clean up, so the dashboard entry stayed in-progress indefinitely.
