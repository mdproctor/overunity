# Self-Healing Effectiveness Panel

**Issue:** mdproctor/overunity#24
**Branch:** issue-024-heal-effectiveness-panel
**Date:** 2026-12-03

## Problem

Self-healing is a headline feature with zero visibility into its
effectiveness. The dashboard shows a crude "Healing Activity" count
chart but no success rates, per-class breakdown, or repair times.

## Design

A new dashboard panel between the pipeline view and the Trends card,
showing heal effectiveness as a donut chart, per-class breakdown bars,
and summary stats. Data comes from the Turso `/storage/heal-stats`
endpoint when available, with client-side aggregation from the history
array as a fallback.

## Panel Layout

```
┌─────────────────────────────────────────────────────────┐
│ SELF-HEALING                                            │
│                                                         │
│  ┌──────────────┐    ┌────────────────────────────────┐ │
│  │              │    │ corrupt_jar    ████████░░  95%  │ │
│  │    ╭────╮    │    │ network        ██████░░░░  80%  │ │
│  │   ╱  92% ╲   │    │ cdn_resolution ████████░░  88%  │ │
│  │  │  healed │  │    │ oom            ██████░░░░  60%  │ │
│  │   ╲      ╱   │    │ lock_contention████████░░  90%  │ │
│  │    ╰────╯    │    │ disk_full      ██████████ 100%  │ │
│  │              │    └────────────────────────────────┘ │
│  │ ● healed: 46 │                                       │
│  │ ● failed: 3  │    Total: 50 heals                    │
│  │ ● unknown: 2 │    Mean repair: 340ms                 │
│  └──────────────┘    Undiagnosed: 2 builds              │
│                                                         │
└─────────────────────────────────────────────────────────┘
```

### Donut Chart (inline SVG)

Three segments drawn as SVG `<path>` arcs:
- **Detected + Healed** (green, `--green`) — `retry_outcome=success`
- **Detected + Failed** (red, `--red`) — `retry_outcome=failure`
- **Undetected** (grey, `--dim`) — builds with `failure_class=unknown`

Hero number in the center: overall heal success rate as a percentage
(healed / (healed + failed), excluding undetected).

Legend below the donut with counts per category.

### Per-Class Breakdown Bars (CSS)

One horizontal bar per error class, sorted by total count descending.
Each bar shows:
- Class name (left-aligned)
- Bar width proportional to count (relative to the most frequent class)
- Bar colored by success rate: green (>80%), yellow (50-80%), red (<50%)
- Count and success rate % (right-aligned)

Uses CSS `width` percentages — same pattern as the existing test
progress bars (line 651 of `index.html`).

### Stats Row

Three stat values below the per-class bars:
- **Total heals** — count of all heal events
- **Mean repair time** — average `repair_ms` across all events (shows
  "—" when timing data is unavailable, e.g. from old-format records)
- **Undiagnosed** — count of builds with `failure_class=unknown`

### Trend Chart Upgrade

The existing "Healing Activity" trend chart in the Trends card
(`ch-heal`) gets upgraded from crude count
(`corrupt_jars_deleted + corrupt_jandex_deleted + retries`) to heal
success rate % over time. Uses the existing `createChart` uPlot
function with `yFormat: v => v + '%'`.

## Data Flow

### Fetch

On each `refresh()` cycle, alongside the existing `/progress` and
`/events` fetches:

```javascript
const healResp = WORKER_URL
  ? timedFetch(WORKER_URL + '/storage/heal-stats?window_days=30').catch(() => null)
  : Promise.resolve(null);
```

The storage URL is already available via `WORKER_URL` (the same base
URL used for `/progress`). No new configuration needed.

### Aggregation

```javascript
function aggregateHealStats(tursoData, history) {
  if (tursoData) return tursoData;  // server-side aggregation

  // Client-side fallback from history array
  const byClass = {};
  let totalHealed = 0, totalFailed = 0, totalUnknown = 0;
  let repairMsSum = 0, repairMsCount = 0;

  for (const build of history) {
    if (build.failure_class === 'unknown') totalUnknown++;
    for (const phase of (build.phases || [])) {
      const events = phase.heal_events || [];
      if (events.length > 0) {
        // New format (from #13)
        for (const evt of events) {
          const cls = evt.error_class;
          byClass[cls] = byClass[cls] || { total: 0, succeeded: 0 };
          byClass[cls].total++;
          if (evt.retry_outcome === 'success') {
            byClass[cls].succeeded++;
            totalHealed++;
          } else {
            totalFailed++;
          }
          if (evt.repair_ms != null) {
            repairMsSum += evt.repair_ms;
            repairMsCount++;
          }
        }
      } else {
        // Old format fallback
        const sh = phase.self_healing;
        if (sh && sh.result) {
          for (const cls of (sh.classes || [])) {
            byClass[cls] = byClass[cls] || { total: 0, succeeded: 0 };
            byClass[cls].total++;
            if (sh.result === 'success') {
              byClass[cls].succeeded++;
              totalHealed++;
            } else {
              totalFailed++;
            }
          }
        }
      }
    }
  }

  return {
    byClass,
    totalHealed, totalFailed, totalUnknown,
    meanRepairMs: repairMsCount > 0 ? Math.round(repairMsSum / repairMsCount) : null
  };
}
```

### Turso Response Mapping

The Turso `/storage/heal-stats` endpoint returns:
```json
[{"error_class": "corrupt_jar", "total": 12, "repaired": 11,
  "repair_rate": 0.917, "retry_success": 10,
  "retry_success_rate": 0.909}]
```

Map to the same shape as the client-side aggregation:
```javascript
function mapTursoHealStats(rows) {
  const byClass = {};
  let totalHealed = 0, totalFailed = 0;
  for (const r of rows) {
    byClass[r.error_class] = { total: r.total, succeeded: r.repaired };
    totalHealed += r.repaired;
    totalFailed += r.total - r.repaired;
  }
  return { byClass, totalHealed, totalFailed, totalUnknown: 0, meanRepairMs: null };
}
```

Note: Turso aggregation doesn't include `unknown` count or mean repair
time — these come from client-side history regardless. When Turso is
available, merge both: use Turso for per-class stats, client-side for
unknown count and mean repair time.

### Visibility

Panel hidden (`display: none`) when `totalHealed + totalFailed === 0`
(no heal data exists). The panel renders even when all heals succeeded
(100% rate) — that's worth showing.

## Changes by File

### `scripts/backends/dashboard/cloudflare/index.html`

1. **CSS** (~30 lines): `.heal-panel` grid layout, `.heal-donut` SVG
   sizing, `.heal-bar` horizontal bar styles, `.heal-stat` stat row

2. **HTML** (~5 lines): New `<div id="heal-panel" class="card">`
   between `current-section` and the Trends card

3. **JS — `aggregateHealStats()`** (~40 lines): Client-side aggregation
   function as described above

4. **JS — `mapTursoHealStats()`** (~10 lines): Map Turso response to
   common shape

5. **JS — `renderHealPanel()`** (~80 lines): SVG donut generation,
   per-class bars, stats row. Called from `refresh()`

6. **JS — `drawDonut()`** (~30 lines): SVG arc path generation for
   three segments. Standard `Math.cos`/`Math.sin` arc math.

7. **JS — `refresh()`**: Add heal-stats fetch and `renderHealPanel()`
   call after existing render calls

8. **JS — Trend chart upgrade**: Change `ch-heal` from crude count to
   success rate %

### `tests/test-ci-scripts.py`

No new tests needed — the aggregation is client-side JS in the
dashboard HTML. Visual verification via dev server. The data pipeline
(heal_events emission → parsing → storage) is already tested by #13.

## Backward Compatibility

- Old-format `self_healing` data (from builds before #13) is handled
  by the client-side fallback path
- `storage: none` users see the panel when heal data exists in the
  history array; it's hidden when there are no heals
- The existing "Healing Activity" trend chart changes from count to
  rate — this is a visual improvement, not a breaking change

## Out of Scope

- Turso Worker changes — the `/storage/heal-stats` endpoint already
  exists and returns the right data
- Server-side `unknown` count or mean repair time aggregation
- Drill-down per-class detail view
- ECharts/pages-viz adoption — tracked in #84

## References

- scripts/backends/dashboard/cloudflare/index.html — dashboard source
- scripts/backends/dashboard/cloudflare/index.html:808-813 — existing heal chart
- scripts/backends/dashboard/cloudflare/index.html:646-663 — phase rendering with heal badge
- scripts/backends/dashboard/cloudflare/index.html:895-896 — existing fetch pattern
- backends/storage/INTERFACE.md:126-133 — heal_stats query schema
- scripts/backends/turso/worker/src/index.js:174 — heal-stats SQL query
- docs/specs/issue-013-healing-telemetry/ — heal_events record format
- mdproctor/overunity#13 — healing telemetry structured records (dependency, just completed)
- mdproctor/overunity#84 — pages-viz evaluation (future)
