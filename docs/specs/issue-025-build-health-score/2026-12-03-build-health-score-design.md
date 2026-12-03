# Build Health Score — Design Spec

**Issue:** #25
**Branch:** `issue-025-build-health-score`
**Date:** 2026-12-03

## Overview

A composite CI health metric (0-100) computed over a configurable time
window, displayed as a prominent gauge on the dashboard. Answers "how
healthy is our CI?" at a glance without interpreting multiple charts.

## Architecture

Three layers: config parsing → server-side computation → dashboard rendering.

### 1. Configuration — `overunity.yaml`

New top-level `health:` section. All keys optional with sensible defaults.

```yaml
health:
  window: 7              # days (default 7)
  weights:
    pass_rate: 0.4
    heal_effectiveness: 0.25
    time_stability: 0.2
    flaky_rate: 0.15
  thresholds:
    green: 80
    yellow: 60
```

`read-config.py` parses and exports:
- `HEALTH_WINDOW` — integer (default `7`)
- `HEALTH_WEIGHTS` — JSON string (default `{"pass_rate":0.4,"heal_effectiveness":0.25,"time_stability":0.2,"flaky_rate":0.15}`)
- `HEALTH_THRESHOLDS` — JSON string (default `{"green":80,"yellow":60}`)

The dashboard reads these from the config outputs and passes `window_days`
as a query param to the storage endpoint. Weights and thresholds are
baked into the Worker defaults and optionally overridden via query params.

### 2. Turso Worker — `/storage/health-score` endpoint

New GET endpoint on the shared Turso Worker.

**Query params:**
- `window_days` — integer, default 7
- `weights` — JSON string, optional override of default weights

**Response schema:**

```json
{
  "score": 82,
  "components": {
    "pass_rate": 0.95,
    "heal_effectiveness": 0.88,
    "time_stability": 0.72,
    "flaky_rate": 0.03
  },
  "weights": {
    "pass_rate": 0.4,
    "heal_effectiveness": 0.25,
    "time_stability": 0.2,
    "flaky_rate": 0.15
  },
  "build_count": 14,
  "daily": [
    {"date": "2026-11-27", "score": 78, "build_count": 2},
    {"date": "2026-11-28", "score": 85, "build_count": 3}
  ],
  "thresholds": {"green": 80, "yellow": 60}
}
```

#### Component formulas

All computed over builds in the window (builds where `started >= now - window_days`),
excluding cancelled builds (`conclusion != 'cancelled'`).

| Component | Formula | Range |
|-----------|---------|-------|
| `pass_rate` | `1 - (SUM(total_failed) / SUM(total_tests))` | 0-1 |
| `heal_effectiveness` | `SUM(remedy_succeeded) / COUNT(*)` from `heal_events` joined to builds in window | 0-1 |
| `time_stability` | `1 - CLAMP(CV(duration_s), 0, 1)` where CV = coefficient of variation, computed in JS from query results (SQLite has no STDEV) | 0-1 |
| `flaky_rate` | `SUM(total_flaky) / SUM(total_tests)` | 0-1 |

**Composite formula:**

```
score = round(100 × (w1×pass_rate + w2×heal_effectiveness + w3×time_stability + w4×(1-flaky_rate)))
```

Clamped to [0, 100].

#### Graceful degradation

When a component has no data in the window:

- **No heal events:** `heal_effectiveness` defaults to 1.0. Its weight
  redistributes proportionally to the remaining components. E.g. with
  default weights, `pass_rate` becomes 0.4/0.75=0.533, `time_stability`
  becomes 0.2/0.75=0.267, `flaky_rate` becomes 0.15/0.75=0.200.
- **No tests (total_tests = 0):** `pass_rate` defaults to 1.0,
  `flaky_rate` defaults to 0.0.
- **Single build (can't compute STDEV):** `time_stability` defaults to 1.0.
- **No builds at all:** return `{"score": null, "build_count": 0, "daily": []}`.

#### Daily series

Group builds by date (UTC), apply the same composite formula per day.
Days with no builds are omitted from the array — the dashboard handles
gaps. Return up to `2 × window_days` entries (current window + previous
window for trend comparison).

### 3. Storage Backend Interface

New function added to `backends/storage/INTERFACE.md`:

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `storage_query_health_score` | `window_days [weights_json]` | JSON object to stdout | Composite health score with components and daily series |

**Return schema:** Same as the Worker response above.

Implementations:
- `turso/backend.sh` — `curl` to `/storage/health-score?window_days=$1`
- `none/backend.sh` — returns `{"score": null, "build_count": 0, "daily": []}`

### 4. Dashboard — Hero Gauge

New card inserted between the header div and the current build section.

#### Layout

```
┌──────────────────────────────────────┐
│  Overunity CI                [Build] │  ← existing header
├──────────────────────────────────────┤
│          ╭───────────╮               │
│         ╱    82       ╲              │  ← SVG arc gauge (270°)
│        ╱   7-DAY HEALTH ╲           │     color-coded fill
│       ╱  ▲ +4 vs last wk  ╲        │     trend arrow + delta
│      ╰─────────────────────╯        │
│  pass 95%  heal 88%  stable 72%     │  ← component breakdown
│  flaky 3%           ░░░░░░░░░░░░    │     optional sparkline
└──────────────────────────────────────┘
│         [Current Build]              │  ← existing section
```

#### Rendering logic

The `renderHealthGauge(data)` function:

1. If `data.score === null`: show "No health data" in muted text
2. **Score display:** Large number centered in the gauge arc
3. **Arc color:** Based on thresholds from response:
   - `score >= green` → `var(--green)` (#22c55e)
   - `score >= yellow` → `var(--yellow)` (#f59e0b)
   - `score < yellow` → `var(--red)` (#ef4444)
4. **Trend indicator** (progressive based on daily series length):
   - 5+ points → sparkline (mini line chart, ~80×20px)
   - 2-4 points → arrow (▲/▼/→) with delta vs previous window
   - 1 point → score only, no trend
5. **Components:** Four small stat values below the gauge

#### CSS

New styles prefixed `.health-` to avoid conflicts:
- `.health-gauge` — card container
- `.health-arc` — SVG gauge
- `.health-score` — large centered number
- `.health-trend` — trend arrow or sparkline
- `.health-components` — component breakdown row

#### Fetch integration

Added to the existing `refresh()` function's `Promise.all`:

```js
timedFetch(WORKER_URL + '/storage/health-score?window_days=' + healthWindow)
```

Where `healthWindow` comes from the pipeline config or defaults to 7.

### 5. Per-build health_score — unchanged

The existing per-build `health_score` in `assemble-storage-payload.py`
(formula: `0.6×pass_rate + 0.3×heal_rate + 0.1×no_infra`) remains as-is.
It serves a different purpose (single-build assessment) from the composite
window score (overall CI health trend).

## Files modified

| File | Change |
|------|--------|
| `scripts/backends/turso/worker/src/index.js` | New `/storage/health-score` route and handler |
| `scripts/backends/storage/INTERFACE.md` | Add `storage_query_health_score` function |
| `scripts/backends/storage/turso/backend.sh` | Add `storage_query_health_score` shell function |
| `scripts/backends/storage/none/backend.sh` | Add no-op `storage_query_health_score` |
| `scripts/backends/dashboard/cloudflare/index.html` | Hero gauge UI + styles + fetch integration |
| `scripts/read-config.py` | Parse `health:` section, export `HEALTH_*` outputs |
| `docs/configuration.md` | Document `health:` section |
| `tests/test-ci-scripts.py` | Tests for health score computation and config parsing |

## Testing

- **Turso Worker handler:** Mock Turso query responses, verify score
  computation with known inputs. Test weight redistribution when healing
  data absent. Test daily series with sparse data.
- **Config parsing:** Verify `read-config.py` handles `health:` section
  present, absent, and partially specified.
- **Edge cases:** Zero builds, single build, all-green, all-red, exactly
  at threshold boundaries (60, 80).
- **Dashboard:** Visual verification of gauge rendering — green, yellow,
  red states; sparkline vs arrow vs score-only; no-data state.

## References

- `scripts/assemble-storage-payload.py:120-129` — existing per-build health_score
- `scripts/backends/turso/worker/src/index.js` — Turso Worker routes
- `scripts/backends/storage/INTERFACE.md` — storage backend contract
- `scripts/backends/dashboard/cloudflare/index.html:226-278` — dashboard header and sections
- `docs/configuration.md` — overunity.yaml reference
- Issue #12 — failure taxonomy (closed, prerequisite)
- Issue #21 — Turso backend (closed, prerequisite)
