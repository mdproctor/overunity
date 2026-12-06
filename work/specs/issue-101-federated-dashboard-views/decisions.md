## D1: Aggregation layer — browser-side only, no aggregator Worker

**Choice:** Dashboard fetches directly from N Worker URLs listed in its config. No server-side aggregation layer.
**Alternatives:**
- Aggregator Worker — adds a caching proxy between dashboard and leaf Workers. Rejected: CORS is already solved (Workers return `*`), N×30s polling is trivial, leaf Workers already cache responses, and an aggregator adds deployment complexity with no real benefit.
- Both aggregator + direct — rejected for the same reasons; two code paths for zero gain.
**Rationale:** Zero new infrastructure. Leaf Workers already handle CORS and caching. Even 10 sources = 10 fetches per 30s poll = negligible. An aggregator Worker is YAGNI.
**Trade-offs:** If a future use case requires 50+ sources, the browser approach may need revisiting. Unlikely for the foreseeable use cases.
**Sources:** `scripts/backends/dashboard/cloudflare/worker/src/index.js` (corsHeaders returns `*`), `scripts/backends/dashboard/INTERFACE.md`
**Exploration:** quick
**Status:** revised (was: both aggregator + direct)

## D2: Topology served by Worker

**Choice:** Each Worker stores and serves its own pipeline topology via a `/topology` endpoint
**Alternatives:**
- Dashboard config lists pipeline URLs — explicit but requires accessible pipeline.yaml per source
- Embedded in progress payload — zero extra requests but bloats progress JSON
**Rationale:** Data sources become self-describing. The dashboard doesn't need to know where pipeline.yaml lives — it asks the Worker. Set during init, cached like progress data.
**Trade-offs:** Requires a new Worker endpoint and storing topology in KV.
**Sources:** `scripts/backends/dashboard/cloudflare/worker/src/index.js` (existing API), `scripts/init-dashboard.py` (init payload builder)
**Exploration:** quick
**Status:** captured

## D3: Default view — flat topology grid with source filter pills

**Choice:** All topologies from all sources shown in one grid, each card labeled with its source/org. Toggleable source filter pills (like the existing event log chips) to show/hide sources. Click a topology card to drill into its full pipeline view.
**Alternatives:**
- Hierarchical source → org → topology navigation — adds an unnecessary layer
- Source sections with grouped topologies — visual separation but harder to compare across sources
- Single source with switcher — can't see multiple sources at once
**Rationale:** A developer's personal dashboard should show all their builds at a glance. Source labels provide context without forcing navigation. Filter pills let you hide noise. Reuses the existing topology card rendering from #95, just fed by multiple Workers.
**Trade-offs:** With many topologies (20+) the flat grid gets long. Filter pills mitigate this.
**Depends on:** D1 (browser-side multi-source fetching)
**Sources:** `scripts/backends/dashboard/cloudflare/index-pages.html` (existing org landing with topology cards), issue #95 (multi-topology dashboard)
**Exploration:** quick
**Status:** revised (was: overview grid per data source)

## D4: ~~Aggregator caching~~ — withdrawn

**Status:** withdrawn (no aggregator per revised D1)

## D5: Two-phase delivery — topology endpoint then frontend

**Choice:** Two phases: (1) Worker /topology endpoint, (2) frontend multi-source with direct URLs. No aggregator phase.
**Depends on:** D1 (browser-only, no aggregator)
**Alternatives:**
- Three phases with aggregator — rejected per D1 revision
- Single phase — risky, /topology endpoint is a prerequisite for the frontend
**Rationale:** Each phase is independently shippable and testable. Phase 1 is a backward-compatible Worker change. Phase 2 is a backward-compatible dashboard change (falls back to single-source when config file absent).
**Trade-offs:** None significant — this is the natural dependency order.
**Sources:** Issue #101 body
**Exploration:** quick
**Status:** revised (was: three phases with aggregator)

## D6: Dashboard config — static JSON file

**Choice:** `dashboard-sources.json` served alongside `index.html`
**Alternatives:**
- localStorage with in-dashboard editor — per-browser, not shareable
- Both file + localStorage — more complex
**Rationale:** Easy to edit, version-controllable, works with GitHub Pages. Falls back gracefully to single-source mode (current behavior) if absent. No runtime configuration UI needed for the initial version.
**Trade-offs:** Requires file access to change sources (no in-browser editing).
**Sources:** `scripts/backends/dashboard/cloudflare/index.html` (current dashboard), issue #101
**Exploration:** quick
**Status:** captured

## D7: Topology endpoint — JSON from stored pipeline at init

**Choice:** Store a JSON representation of pipeline.yaml levels/stacks in KV during init. Serve via GET /topology.
**Alternatives:**
- Raw pipeline.yaml text — simpler storage but requires client-side YAML parsing
- Derive from phase list — no Worker changes but loses stack/level structure
**Rationale:** Init already parses pipeline.yaml. Storing the parsed JSON makes the Worker self-describing. Dashboard can render the pipeline visualization without knowing where pipeline.yaml lives or needing js-yaml for topology parsing.
**Trade-offs:** Adds one KV key per topology (`{prefix}topology`). Topology only updates on init — stale if pipeline.yaml changes without a build.
**Depends on:** D2 (topology served by Worker)
**Sources:** `scripts/init-dashboard.py` (init payload builder), `scripts/backends/dashboard/cloudflare/worker/src/index.js`
**Exploration:** quick
**Status:** captured

## D8: Comparative analytics across sources

**Choice:** Sources landing page includes a comparative analytics section: overlay charts (one line per visible topology) for build duration, pass rate, flaky rate, health score; a sortable rankings table; and delta/trend indicators. Filtered by the same source pills as the topology grid.
**Alternatives:**
- Per-source stats only — each topology card shows its own stats but no cross-source comparison. Simpler, but misses the differentiator.
- Separate analytics page — comparison on a dedicated view. Adds navigation complexity for little benefit.
**Rationale:** The data is already fetched (each source's `/progress` history array). This is pure frontend rendering — no additional Worker changes. Cross-source comparison is the unique value of federation; without it, the federated view is just "see all your builds" rather than "understand your build portfolio."
**Trade-offs:** Overlay charts with 10+ lines get noisy. Filter pills mitigate this — hide sources you're not comparing. Health score comparison requires the `/storage/health-score` endpoint, which not all sources may have configured (graceful degradation: omit the column).
**Depends on:** D3 (flat grid with source filter pills)
**Sources:** `scripts/backends/dashboard/cloudflare/index-pages.html` (existing chart rendering), `scripts/backends/dashboard/cloudflare/index.html` (uPlot chart system)
**Exploration:** quick
**Status:** captured
