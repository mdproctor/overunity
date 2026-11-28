# Dashboard Interactive Charts + Event Log Upgrade

**Issues:** #23 (Interactive charts), #29 (Event log upgrade)
**Branch:** `issue-23-dashboard-charts-events`
**Date:** 2026-11-28

## Summary

Replace the dashboard's hand-rolled SVG charts with uPlot time-series
charts (5 charts, proper axes, tooltips, drag-to-zoom) and upgrade the
raw text event log to a structured component with filter chips, search,
color-coding, and expandable detail rows. Single-file change to
`scripts/backends/dashboard/cloudflare/index.html`. No backend changes.

## Scope

**In scope:**
- Replace `lineChart()` SVG function with uPlot canvas charts
- 5 charts: build duration, test count, healing activity, flaky rate, queue time
- Upgrade event log to structured component merging server `/events` + client events
- Filter chips, search box, color-coded events, expandable heal details
- localStorage persistence for filter preferences
- Mobile responsive

**Out of scope:**
- Backend changes to Worker or KV schema
- New event types beyond what INTERFACE.md defines
- Real-time push (SSE/WebSocket)
- Chart data persistence or export

## Architecture

### Single File Change

All changes in `scripts/backends/dashboard/cloudflare/index.html`:
- Add uPlot CDN script tag (same pattern as existing js-yaml)
- Replace `lineChart()` and `svgEl()` with uPlot chart rendering
- Replace `#event-log-entries` div with structured event log component
- Add `/events` fetch to existing 30s poll cycle

### New Dependency

```html
<script src="https://cdn.jsdelivr.net/npm/uplot@1/dist/uPlot.iife.min.js"></script>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/uplot@1/dist/uPlot.min.css">
```

~35KB gzipped. Same CDN pattern as js-yaml (line 7).

## Charts Component

### Five Charts

| Chart | Y-axis | Data field | Dot colors |
|-------|--------|------------|-----------|
| Build Duration | minutes | `duration_s / 60` | green=success, red=failure |
| Test Count | count | `total_tests` | purple (uniform) |
| Healing Activity | count | `self_healing.{corrupt_jars + jandex + retries}` | yellow |
| Flaky Test Rate | count | `total_flaky` | yellow if >0, dim if 0 |
| Test Failures | count | `total_tests_failed` (sum of phase failures) | red if >0, dim if 0 |

**Note:** Issue #23 mentioned "queue time trend" but queue time is not
tracked in the data model. Replaced with test failures, which provides
a complementary view to the test count chart (total vs failed).

All charts read from the same `hist` array (up to 50 runs from `/progress`).

### Shared Behavior

- **X-axis:** Time axis using `hist[].started` timestamps (actual dates)
- **Y-axis:** Units (minutes, count) with labeled ticks
- **Hover tooltip:** Run ID, commit SHA (truncated), test mode, duration,
  chart-specific value
- **Click:** Scroll to and expand that run in the Build History section
  below. Uses existing `toggleHist()` function after mapping run_id to
  history index.
- **Drag-to-zoom:** uPlot built-in (`cursor.drag.x: true`). Double-click
  resets to full range.
- **Responsive:** `ResizeObserver` on chart containers triggers `uplot.setSize()`
- **Dark theme:** Axes/grid colors match CSS variables:
  - Axis stroke: `#484f58` (--dim)
  - Grid stroke: `#1c2128` (--surface2)
  - Text: `#7d8590` (--muted)
  - Background: transparent (inherits from `.chart-card`)

### Chart Creation Pattern

Each chart is created by a factory function that takes the history array
and returns a configured uPlot instance:

```javascript
function createChart(container, hist, opts) {
  const runs = hist.slice(0, 50).reverse();
  const timestamps = runs.map(r => new Date(r.started).getTime() / 1000);
  const values = runs.map(opts.valueFn);

  const uplotOpts = {
    width: container.clientWidth,
    height: 120,
    cursor: { drag: { x: true } },
    scales: { x: { time: true } },
    axes: [
      { stroke: '#484f58', grid: { stroke: '#1c2128' },
        font: '9px monospace', ticks: { stroke: '#1c2128' } },
      { stroke: '#484f58', grid: { stroke: '#1c2128' },
        font: '9px monospace',
        values: (u, vals) => vals.map(opts.yFormat || (v => v)) }
    ],
    series: [
      {},
      { stroke: opts.color, fill: opts.color + '1a',
        points: { fill: opts.dotColorFn || opts.color } }
    ],
    hooks: {
      setCursor: [tooltipHook(runs, opts.tooltipFn)],
      ready: [clickHook(runs)]
    }
  };

  return new uPlot(uplotOpts, [timestamps, values], container);
}
```

### Removals

- `svgEl()` function (line 269)
- `lineChart()` function (lines 271-285)
- `.chart-card svg` CSS rule → replaced with `.chart-card canvas` styling

## Event Log Component

### HTML Structure

Replaces the current `#event-log-entries` div:

```html
<div class="card">
  <h2>Event Log</h2>
  <div class="event-controls">
    <input type="text" id="event-search" placeholder="Search events...">
    <div class="event-filters">
      <button class="ev-chip active" data-cat="build">build</button>
      <button class="ev-chip active" data-cat="phase">phase</button>
      <button class="ev-chip active" data-cat="heal">heal</button>
      <button class="ev-chip" data-cat="debug">debug</button>
    </div>
  </div>
  <div id="event-log-entries"></div>
</div>
```

### Event Categories and Styling

| Category | Chip | Icon | Color mapping |
|----------|------|------|---------------|
| `build.*` | `build` | ● | green (success), red (failure), blue (started), dim (cancelled) |
| `phase.*` | `phase` | ● | same by status |
| `heal.*` | `heal` | ▲ | yellow (--yellow) |
| client debug | `debug` | ○ | dim (--dim) |

### Filter Chips

Toggleable buttons. Active chips have a colored background matching their
category. Clicking toggles the chip and immediately re-renders the visible
event list. Default: build, phase, heal active; debug inactive.

Filter state persisted in `localStorage` key `overunity-event-filters`
as a JSON object: `{"build":true,"phase":true,"heal":true,"debug":false}`.

### Search Box

Text filter across the rendered message text. Debounced at 200ms. Filters
are additive: an event must match both the active category chips AND the
search text to be visible.

### Expandable Detail Rows

Heal events (`heal.*`) render with a clickable row. Clicking expands a
detail section showing:
- Error class (e.g. `corrupt_jar`, `network`, `oom`)
- Error message
- Remedy applied
- Outcome (success/failure after retry)

Other event types with metadata (e.g. phase failures with test errors)
also get expandable detail showing the extra fields.

### Data Flow

```
30s poll cycle
  ├── fetch /progress → hist, current (existing)
  └── fetch /events?since=<lastTs>&filter=* → server events (NEW)
       │
       ├── Normalize server events: {ts, type, category, msg, detail, status}
       ├── Normalize client events: {ts, type:'debug', category:'debug', msg}
       └── Merge by ts → unified eventStore[] (max 200, trim oldest)
            │
            ├── Apply active filter chips
            ├── Apply search text
            └── Render visible events to #event-log-entries
```

**`lastEventTs`** tracks the most recent server event timestamp to avoid
re-fetching. Initialized to `Date.now() - 3600000` (1 hour ago) on page load
to show recent history.

### CSS Additions

```css
.event-controls {
  display: flex; gap: 8px; align-items: center;
  margin-bottom: 8px; flex-wrap: wrap;
}
#event-search {
  flex: 1; min-width: 120px; padding: 4px 8px;
  background: var(--surface2); border: 1px solid var(--border);
  border-radius: 5px; color: var(--text); font-size: 11px;
}
.ev-chip {
  padding: 2px 8px; border-radius: 10px; font-size: 10px;
  font-weight: 600; cursor: pointer; border: 1px solid var(--border);
  background: transparent; color: var(--muted); transition: all 0.15s;
}
.ev-chip.active[data-cat="build"] { background: rgba(34,197,94,0.15); color: var(--green); border-color: var(--green); }
.ev-chip.active[data-cat="phase"] { background: rgba(59,130,246,0.15); color: var(--blue); border-color: var(--blue); }
.ev-chip.active[data-cat="heal"]  { background: rgba(245,158,11,0.15); color: var(--yellow); border-color: var(--yellow); }
.ev-chip.active[data-cat="debug"] { background: rgba(107,114,128,0.15); color: var(--dim); border-color: var(--dim); }

#event-log-entries { max-height: 300px; overflow-y: auto; }
.ev-row { padding: 3px 0; font-size: 10px; display: flex; gap: 6px; align-items: flex-start; }
.ev-icon { flex-shrink: 0; width: 10px; text-align: center; }
.ev-ts { color: var(--dim); flex-shrink: 0; width: 55px; }
.ev-type { color: var(--muted); flex-shrink: 0; min-width: 90px; font-weight: 600; }
.ev-msg { flex: 1; }
.ev-detail { padding: 4px 0 4px 71px; font-size: 9px; color: var(--muted);
  border-left: 2px solid var(--border); margin-left: 33px; display: none; }
.ev-detail.open { display: block; }
.ev-row.expandable { cursor: pointer; }
.ev-row.expandable:hover { background: rgba(255,255,255,0.02); }
```

### Backward Compatibility

The `logEvent(msg, cls)` function signature stays the same. Existing
callers (`timedFetch`, `detectTransitions`) continue to work. Internally,
`logEvent` now writes to the unified `eventStore` with `category: 'debug'`
instead of rendering directly.

## Integration Points

### Existing `/progress` Poll

The `refresh()` function (line 514) gains one additional fetch:

```javascript
async function refresh() {
  const [progressResp, eventsResp] = await Promise.all([
    timedFetch(WORKER_URL + '/progress'),
    timedFetch(WORKER_URL + '/events?since=' + lastEventTs + '&filter=*')
  ]);
  // ... existing progress handling ...
  // ... new: merge server events into eventStore, re-render event log
}
```

Both fetches run in parallel — no additional latency on the poll cycle.

### Existing History Section

Chart click handler maps `run_id` from the chart data point to the
history entry index, then calls `toggleHist(idx)` and scrolls the
history item into view.

## Testing

- Verify charts render with mock history data (empty, 1 run, 50 runs)
- Verify drag-to-zoom works and double-click resets
- Verify tooltip shows correct data for each chart type
- Verify click navigates to correct history entry
- Verify event log filter chips toggle correctly
- Verify search filters events in real-time
- Verify heal event expansion shows detail
- Verify filter preferences persist across page reloads
- Verify responsive layout on mobile viewport
- Verify no regression in pipeline renderer, stats, history, build actions

## References

- `scripts/backends/dashboard/cloudflare/index.html` — the file being modified
- `scripts/backends/dashboard/cloudflare/worker/src/index.js:166-178` — /events endpoint
- `scripts/backends/events/INTERFACE.md` — event types and filter patterns
- Issue #23 — interactive charts requirements
- Issue #29 — event log upgrade requirements
- uPlot documentation — chart library API
