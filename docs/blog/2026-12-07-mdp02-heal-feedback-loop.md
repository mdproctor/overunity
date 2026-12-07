---
layout: post
title: "When Healing Stops Working"
date: 2026-12-07
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [self-healing, dashboard, feedback-loop, telemetry]
---

# When Healing Stops Working

Overunity's self-healing detects twelve classes of infrastructure failure and repairs them automatically. The [telemetry and panel work](2026-12-03-mdp11-heal-telemetry-and-panel.md) made the healing stats visible — per-class success rates, a donut chart, bar breakdowns. But visibility isn't the same as feedback.

The problem: when a remedy doesn't work, nothing changes. The system retries the same repair next time, with no awareness that it failed last time. A corrupt JAR remedy that hasn't succeeded in a week keeps running and failing, burning runner minutes while a developer stares at the same red build.

This is the gap I wanted to close — not just showing heal stats, but having the system notice degradation and tell you what to do about it.

## Two channels, one threshold

The feedback loop operates through two independent channels. The dashboard is always on — the Worker evaluates effectiveness at query time, and the heal panel shows warning badges on degraded classes with specific escalation suggestions. Build-time annotations are opt-in, because the query adds latency to an already-slow build. When healing already fired and failed, the build is slow anyway — a 10-second curl to check whether this remedy is chronically broken is noise in that context. But it's the user's choice, not mine.

```yaml
healing:
  build-time-warnings: true
  warn-threshold: 0.7
  consecutive-failures: 3
```

The threshold has two triggers. A rate-over-window catch (below 70% success rate over the health window) handles gradual degradation. A consecutive-failure count (3 in a row within the window) handles acute regression. I initially went with rate-only, but the design review caught the gap: if `corrupt_jar` heals 10/10 Mon–Thu then fails 3/3 on Friday, the weekly rate is 77% — still above threshold. The system is broken right now but the rate-only approach stays silent.

The consecutive failure query is a single SQL statement against the existing `heal_events` table:

```sql
SELECT COUNT(*) FROM heal_events
WHERE error_class = ?
  AND remedy_succeeded = 0
  AND id > COALESCE(
    (SELECT MAX(id) FROM heal_events
     WHERE error_class = ?
       AND remedy_succeeded = 1
       AND run_id IN (SELECT run_id FROM builds WHERE started >= ?)),
    0)
```

Both the outer count and the inner "find most recent success" are constrained to the analysis window. The COALESCE fallback handles the case where no success exists — count all in-window failures.

![Heal feedback loop data flow](images/heal-feedback-loop.svg)

## The pipeline fix nobody noticed

The design review uncovered a pre-existing bug: `remedy_succeeded` was always 0 for structured heal events. The structured `[HEAL_EVENT]` markers carry `remedy_attempted` but the retry outcome is in a separate `[HEAL_ATTEMPT]` marker as `retry_outcome`. `update-progress.sh` merges them, but `assemble-storage-payload.py` passed events through without mapping `retry_outcome` to `remedy_succeeded`. The Worker inserts `he.remedy_succeeded ?? 0` — always 0 regardless of actual outcome.

Every heal event in Turso looked like a failure. The health score's heal_effectiveness component was computing against wrong data. The fix is three lines in `assemble-storage-payload.py`, but finding it required tracing the data through four systems.

## Escalation suggestions

When a remedy is degraded, the dashboard doesn't just show a yellow badge — it tells you what to do. The Worker maintains a static `ESCALATION_SUGGESTIONS` map keyed by error class:

- `corrupt_jar` → "Consider clearing your local Maven/Gradle cache"
- `network` → "Check GitHub Actions runner connectivity"
- `oom` → "Consider increasing runner memory or reducing parallel forks"

I considered three approaches for where these suggestions live. Having providers declare them via a new shell function would keep the knowledge close to the healing rules, but provider functions run in GitHub Actions — they can't reach the dashboard. Putting them in `overunity.yaml` is flexible but adds config surface for something most users won't customise. A static constant in the Worker is the simplest thing that works. A divergence test in CI extracts all remedy classes from `universal_healing_rules()` and every provider's `provider_healing_rules()`, then verifies each one has an entry in the Worker constant.

## What comes next

Two items were deferred. Temporal trends — seeing whether a class's effectiveness is improving or declining over time — need a daily series analogous to what the health score already has. And event emission (`heal.degradation` events through the events backend for Slack/webhook subscribers) turned out to be architecturally impossible from dashboard JavaScript — `events_emit` is a shell function. Proper emission needs integration with the build pipeline's finalize flow. Both are filed as follow-up issues.
