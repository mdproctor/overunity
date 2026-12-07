# DORA-lite Metrics — Design Spec

**Issue:** #28
**Date:** 2026-12-07
**Branch:** issue-28-dora-lite

## Summary

Add four DORA-inspired metrics to the overunity dashboard, computed
server-side from the existing `builds` table in Turso. No schema
migrations, no payload changes, no new tables — all data already exists.

| Metric | Definition | Computation |
|--------|-----------|-------------|
| Build frequency | Builds per day over the window | `COUNT(*) / window_days` |
| Lead time | Average build duration (started → finished) | `AVG(duration_s)` for successful builds |
| Failure rate | % of builds that fail | `COUNT(failure) / COUNT(non-cancelled)` |
| MTTR | Mean time from red build to next green | Sequential red→green pairing |

## Worker Endpoint

New route on the Turso Worker:

```
GET /storage/dora-metrics?window_days=7
```

The endpoint fetches a double window (2× `window_days`) of builds, splits
into current and previous periods, and computes all four metrics for each.

### Response Schema

```json
{
  "current": {
    "window_days": 7,
    "build_frequency": 2.4,
    "lead_time_s": 1620,
    "failure_rate": 0.12,
    "mttr_s": 3840,
    "build_count": 17,
    "failure_count": 2,
    "recovery_count": 2
  },
  "previous": {
    "window_days": 7,
    "build_frequency": 1.9,
    "lead_time_s": 1800,
    "failure_rate": 0.18,
    "mttr_s": 5400,
    "build_count": 13,
    "failure_count": 3,
    "recovery_count": 2
  },
  "daily": [
    {"date": "2026-12-01", "builds": 3, "avg_duration_s": 1500, "failures": 0},
    {"date": "2026-12-02", "builds": 2, "avg_duration_s": 1700, "failures": 1}
  ]
}
```

### Metric Computations

**Build frequency:** `COUNT(*) / window_days` for non-cancelled builds.

**Lead time:** `AVG(duration_s)` for builds with `conclusion = 'success'`.
This measures build start to finish, not commit-to-green. Pragmatic for
DORA-lite — true commit-to-green would require a `commit_timestamp`
payload extension (deferred).

**Failure rate:** `COUNT(conclusion = 'failure') / COUNT(conclusion != 'cancelled')`.
Healed builds already have `conclusion = 'success'`, so they are
naturally excluded from the failure count. No special infra-healed logic
needed.

**MTTR (Mean Time To Recovery):** Query builds ordered by `started ASC`,
filter to non-cancelled. Walk sequentially — when a failure is followed
by a success, that's a recovery pair:

```
MTTR = AVG(success.finished - failure.started)
```

across all failure→recovery pairs in the window. Edge cases:

- Consecutive failures: only the first failure in a streak starts the
  clock. Subsequent failures before recovery don't create new pairs.
- No recovery yet: failure at end of window is excluded from the MTTR
  average. `recovery_count < failure_count` signals an open incident.
- No failures in window: `mttr_s` is `null`, `failure_count` is 0.

Implementation uses SQLite window functions (LEAD) to find the next
successful build after each failure.

**Daily series:** Per-day build count, average duration, and failure count
for sparkline rendering. Covers both current and previous periods (full
double-window).

### SQL Strategy

The endpoint runs three queries:

1. **Aggregate metrics** — single query with CASE/WHEN over the double
   window, split by midpoint timestamp into current/previous.
2. **MTTR pairs** — ordered builds with window function to find recovery
   pairs, filtered to the double window.
3. **Daily series** — GROUP BY date, covering the full double window.

All queries filter `conclusion != 'cancelled'`.

## Storage Interface

Add to `backends/storage/INTERFACE.md`:

```
| storage_query_dora_metrics | window_days | JSON object to stdout | DORA-lite metrics with comparison |
```

### turso/backend.sh

```bash
storage_query_dora_metrics() {
  local window_days="${1:-7}"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '{"current":null,"previous":null,"daily":[]}'; return; fi
  curl -sf "${url}/storage/dora-metrics?window_days=${window_days}" 2>/dev/null \
    || echo '{"current":null,"previous":null,"daily":[]}'
}
```

### none/backend.sh

Returns `{"current":null,"previous":null,"daily":[]}`.

## Dashboard Panel

A new "DORA Metrics" card positioned after the health score card, before
the healing effectiveness card.

### Layout

```
┌──────────────────────────────────────────────────────────┐
│ DORA METRICS                                    7d / 30d │
│                                                          │
│  ┌────────────┐ ┌────────────┐ ┌────────────┐ ┌────────┐│
│  │ 2.4/day    │ │ 27m        │ │ 12%        │ │ 64m    ││
│  │ ▲ +26%     │ │ ▼ -10%     │ │ ▼ -33%     │ │ ▼ -29% ││
│  │ ▁▂▃▂▄▃▅   │ │ ▅▃▄▂▃▂▁   │ │ ▃▁▂▁▁▂▁   │ │ ▅▃▂▁  ││
│  │ Frequency  │ │ Lead Time  │ │ Fail Rate  │ │ MTTR   ││
│  └────────────┘ └────────────┘ └────────────┘ └────────┘│
└──────────────────────────────────────────────────────────┘
```

### Tile Details

Each tile shows:

- **Value:** current-window metric, human-formatted (e.g. "2.4/day",
  "27m", "12%", "64m")
- **Delta arrow:** percentage change vs previous window. Green arrow for
  improvement (frequency up, lead time/failure rate/MTTR down). Red for
  regression. Grey dash if no previous data.
- **Sparkline:** inline `<canvas>` from the daily series. Same technique
  as the heal-stats sparklines.
- **Label:** metric name below.

### Formatting

| Metric | Format | Example |
|--------|--------|---------|
| Build frequency | `N.N/day` | 2.4/day |
| Lead time | duration (minutes or hours) | 27m, 1h 12m |
| Failure rate | percentage | 12% |
| MTTR | duration (minutes or hours) | 64m, 2h 15m |

### Window Toggle

A 7d/30d toggle in the card header. Both values are fetched on load
(two requests: `window_days=7` and `window_days=30`). Cached client-side
for the session. Toggle switches which dataset is displayed.

### Edge Cases

- **No storage backend (`none`):** card shows "No build data" placeholder.
- **Insufficient data:** fewer than 2 builds — show values with "—" for
  deltas.
- **No failures:** failure rate shows "0%", MTTR shows "—" (no recovery
  pairs to average).
- **Open incident:** `recovery_count < failure_count` — MTTR tile could
  show a subtle indicator (optional, not in v1).

## Existing CSS/JS Patterns to Follow

- Card styling: `.card` class with `.card h2` for section header
- Stat tiles: `.heal-stats` layout with flexbox, `.heal-class` for
  individual tiles
- Sparklines: `<canvas>` elements drawn in JS (see heal sparkline
  rendering around line 1094 in index.html)
- Color scheme: `var(--green)`, `var(--red)`, `var(--yellow)`, `var(--muted)`

## What This Does NOT Include

- No new Turso tables or schema changes
- No flush payload changes
- No new config keys in `overunity.yaml` — metrics are always available
  when storage is configured
- No alerting or thresholds (future work)
- No per-repo filtering (matches existing single-repo dashboard view)
- No commit-to-green measurement (would need payload extension)

## Files Changed

| File | Change |
|------|--------|
| `scripts/backends/turso/worker/src/index.js` | New `handleQueryDoraMetrics()` route |
| `scripts/backends/storage/INTERFACE.md` | Add `storage_query_dora_metrics` |
| `scripts/backends/storage/turso/backend.sh` | Add `storage_query_dora_metrics()` |
| `scripts/backends/storage/none/backend.sh` | Add `storage_query_dora_metrics()` stub |
| `scripts/backends/dashboard/cloudflare/index.html` | New DORA Metrics card, fetch, render |
| `tests/test-ci-scripts.py` | Tests for DORA metric computation |

## References

- Issue #28 — DORA-lite metrics requirement
- Issue #12 — Failure taxonomy (closed, provides `failure_class`)
- Issue #21 — Turso backend (closed, provides storage layer)
- `scripts/backends/storage/INTERFACE.md` — storage interface contract
- `scripts/backends/turso/worker/src/index.js` — existing Worker routes
- `scripts/backends/dashboard/cloudflare/index.html` — dashboard patterns
- Health score endpoint (index.js:251-364) — double-window pattern reused
