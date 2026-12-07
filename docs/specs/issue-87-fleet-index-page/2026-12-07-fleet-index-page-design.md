# Fleet Index Page — Design Spec

**Issue:** #87 — Pipeline fleet: single dashboard for N independent repos
**Branch:** issue-87-fleet-index-page
**Date:** 2026-12-07

## Summary

Extend the existing federated sources landing in `index-pages.html` with
fleet health monitoring: a health card showing breakdown and alerts,
per-topology health badges, and a health column in the rankings table.
All health data comes from the existing `/storage/health-score` endpoint
(#25) — no new scoring formula.

## Architecture

### Data flow

```
Sources (Workers)                  Dashboard (index-pages.html)
┌──────────────────┐
│ Worker A         │               ┌──────────────────────────┐
│  /org/X/summary  │──────────────▶│ fetchSourcesSummary()    │
│  /storage/       │               │                          │
│   health-score   │──────────────▶│ fetchSourcesHealth()     │
└──────────────────┘               │         ↓                │
┌──────────────────┐               │ computeFleetBreakdown()  │
│ Worker B         │               │         ↓                │
│  /org/Y/summary  │──────────────▶│ renderFleetHealthCard()  │
│  /storage/       │               │ renderSourcesLanding()   │
│   health-score   │──────────────▶│                          │
└──────────────────┘               └──────────────────────────┘
```

Each source Worker may or may not have the Turso storage backend.
The dashboard fetches health scores opportunistically and degrades
gracefully when unavailable.

### Health score endpoint (existing)

`GET /storage/health-score?window_days=7`

Response shape:
```json
{
  "score": 85,
  "components": {
    "pass_rate": 0.95,
    "heal_effectiveness": 0.80,
    "time_stability": 0.90,
    "flaky_rate": 0.02
  },
  "weights": { "pass_rate": 0.4, "heal_effectiveness": 0.25, "time_stability": 0.2, "flaky_rate": 0.15 },
  "build_count": 12,
  "daily": [{ "date": "2026-12-01", "score": 82, "build_count": 2 }, ...],
  "thresholds": { "green": 80, "yellow": 60 }
}
```

When no builds exist: `score: null`. When Turso backend not configured:
fetch returns 404 or network error.

## Implementation

### 1. Health data fetching

Add `fetchSourcesHealth()` to `index-pages.html`. Called after
`fetchSourcesSummary()` during page load.

For each source, fetch `{source.url}/storage/health-score?window_days=7`.
Store results in `_sourceHealth[sourceId]`, keyed by source ID.
Value is the full response object, or `null` if unavailable.

The existing topology data from `fetchSourcesSummary()` provides the
topology list. Health scores apply at the source level (one Turso DB
per Worker), not per-topology. Each topology within a source shares
the source's health score.

### 2. Fleet health computation

Add `computeFleetBreakdown()` — pure function, no fetches.

Input: `_sourceData`, `_sourceHealth`, `_sourceFilters`.

For each visible source × topology combination:
- If health score available: classify using thresholds from the response
  (green >= 80, yellow >= 60, red < 60)
- If health score unavailable (`null` or fetch failed): classify as
  "no data"

Output:
```js
{
  healthy: 7,      // green
  warning: 1,      // yellow
  critical: 0,     // red
  noData: 2,       // no health endpoint
  total: 10,
  worst: { sourceId: 'org-b', topologyId: 'pipeline-x', score: 55, label: 'Org B' },
  alerts: [        // warning + critical, sorted critical-first then by score ascending
    { sourceId, topologyId, score, tier: 'warning', label }
  ]
}
```

### 3. Fleet health card

New DOM section `#fleet-health` inserted above `#source-pills` in the
sources landing. Only rendered when federated (multiple sources).

#### Alert banner

Only visible when `alerts.length > 0`. Red border for critical alerts,
yellow for warning-only.

```html
<div id="fleet-alert" class="card" style="display:none">
  <!-- Critical: red border. Warning-only: yellow border. -->
  <div class="alert-items">
    <!-- One row per affected pipeline, critical first -->
    <div class="alert-row">
      <span class="hdot failure"></span>
      <strong>pipeline-x</strong>
      <span class="source-tag">Org B</span>
      <span class="badge failed">55</span>
    </div>
  </div>
</div>
```

#### Breakdown headline

Always visible in the fleet health card. Shows colored dot counts.

```
● 7 healthy  ● 1 warning  ● 0 critical  ○ 2 no data
```

Each count uses the corresponding color (green/yellow/red/grey).
"No data" uses a hollow dot and grey text.

If all pipelines are healthy and have data: show "All 10 pipelines
healthy" with a single green dot.

#### Worst-pipeline callout

Only visible when any pipeline is warning or critical.

```
Worst: pipeline-x (Org B) — 55
```

Score badge colored by tier.

### 4. Topology card enrichment

Each topology card in the grid gets:

- **Health badge** — small colored badge in the top-right corner showing
  the numeric score (e.g. "85") with background colored by tier. If no
  health data, show "—" in grey.
- **Color-coded left border** — 3px left border colored by health tier
  (green/yellow/red). Grey if no data. Replaces the status dot as the
  primary health indicator.
- **Last built timestamp** — relative time ("2h ago", "3d ago") below
  the existing run info line. Computed from `t.current.started`.

### 5. Rankings table health column

Add a "Health" column to the existing rankings table, positioned after
"Source" and before "Pass Rate". Shows numeric score colored by tier,
or "—" if unavailable. Table sort defaults to health score descending
(worst at top for monitoring).

### 6. Graceful degradation

| Scenario | Behavior |
|----------|----------|
| Source has no `/storage/health-score` | Health = null, show "—", excluded from worst-of |
| Source unreachable | Existing behavior (card greyed, "⚠"), health = null |
| All sources lack health data | Fleet health card hidden entirely |
| Mixed availability | Breakdown shows "no data" count separately |
| Single source (not federated) | Fleet health card hidden — per-topology dashboard already shows health |

### 7. Source filter interaction

Health data respects source filter pills. When a source is filtered out:
- Its pipelines are excluded from the fleet breakdown
- Alert banner only shows alerts from visible sources
- Breakdown counts only visible sources

## Files changed

| File | Change |
|------|--------|
| `scripts/backends/dashboard/cloudflare/index-pages.html` | Add fleet health card, enrich topology cards, add rankings column, add fetchSourcesHealth(), computeFleetBreakdown(), renderFleetHealthCard() |

One file. All changes are client-side JavaScript and HTML within the
existing `index-pages.html`. No Worker changes needed — the health
score endpoint already exists.

## Testing

- **No health data:** Remove `dashboard-sources.json` or use sources
  without Turso backend. Fleet health card should not appear.
- **Mixed availability:** Configure one source with Turso, one without.
  Verify "no data" count in breakdown.
- **All healthy:** Configure sources where all builds pass. Verify
  "All N pipelines healthy" message.
- **Degraded pipeline:** Trigger failures on one source. Verify alert
  banner appears with correct pipeline, breakdown shows warning/critical
  count.
- **Source filtering:** Toggle source pills. Verify breakdown and alerts
  update to reflect only visible sources.
- **Single source:** Verify fleet health card is hidden.

## References

- `scripts/backends/turso/worker/src/index.js:251-364` — existing health score endpoint
- `scripts/backends/dashboard/cloudflare/index-pages.html:143-468` — existing sources landing
- `scripts/assemble-storage-payload.py` — per-build health score computation
- Issue #25 — Build health score (design and implementation)
- Issue #95 — Multi-topology dashboard
- Issue #101 — Federated dashboard views
- Decision review R1-01 — identified existing health score duplication
- Decision review R1-02 — identified threshold divergence
