---
layout: post
title: "Heal Trends and Degradation Events"
date: 2026-12-07
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [self-healing, dashboard, events, temporal-data, sparklines]
---

# Heal Trends and Degradation Events

The [feedback loop work](2026-12-07-mdp02-heal-feedback-loop.md) gave the dashboard warning badges and the build pipeline advisory annotations. That was the threshold-crossing signal — your healing is degraded, here's what to do. But it was a snapshot: the aggregate rate over the window, nothing more. A class at 50% repair rate might be recovering from 20% or sliding from 90%. The aggregate hides the direction.

I wanted two things: a way to see the trend, and a way to react to degradation programmatically.

## Daily series

The health-score endpoint already had the pattern I needed — a `daily` array of `{date, score, build_count}` entries, computed server-side by grouping builds by date. The dashboard renders these as a sparkline canvas when enough data points exist.

I extended the heal-stats endpoint the same way. A second SQL query in the Worker joins `heal_events` to `builds` and groups by `(error_class, SUBSTR(builds.started, 1, 10))`:

```sql
SELECT he.error_class,
       SUBSTR(b.started, 1, 10) as date,
       COUNT(*) as total,
       SUM(CASE WHEN he.remedy_succeeded = 1 THEN 1 ELSE 0 END) as repaired
FROM heal_events he
JOIN builds b ON he.run_id = b.run_id
WHERE he.remedy_attempted = 1
  AND b.started >= ?
GROUP BY he.error_class, SUBSTR(b.started, 1, 10)
```

Each class entry in the response now carries a `daily[]` array — events-only days (no zero-fill for quiet days). The dashboard renders a small inline sparkline next to each bar, with a trend arrow showing direction. The existing health-score sparkline drawing got extracted into a shared `drawSparkline()` function that both panels use.

![Data flow from Worker through dashboard to events](images/heal-temporal-data-flow.svg)

## Degradation events

The second piece: when a class is degraded, emit a `heal.degradation` event so external consumers can react. Webhook subscribers can filter on it. The event watcher can poll for it. CI integrations can alert on it.

The interesting constraint was the cloudflare-kv events backend. Its `events_emit` shell function is a no-op — events are embedded server-side by the Worker during KV writes. So the standard shell-side `events_emit` path only works for webhook and github-artifacts backends.

The solution: during the finalize flow (the same code path that archives the build to history), the Python block queries heal-stats, writes any degradation events to a temp file, and includes a `_heal_degradation` array in the KV payload. The shell reads from the temp file for `events_emit` (webhook, github-artifacts). The dashboard Worker reads `_heal_degradation` from the payload and embeds the events in KV. One heal-stats query, two emission paths, all three backends covered.

Claude caught during review that an earlier version was querying heal-stats twice — once in the Python block for the KV payload and again in a separate shell curl for `events_emit`. The consolidation moved everything through the Python block: query once, write to temp file for shell, include in payload for KV.

## What this opens up

The daily series is the foundation for more sophisticated analysis. Rate-of-change detection — not just "this class is below threshold" but "this class is declining" — becomes a simple derivative over the daily array. The event emission means external systems can subscribe to degradation without polling the dashboard. A Slack webhook that fires when a healing class goes below 70% is now a one-line subscription config.
