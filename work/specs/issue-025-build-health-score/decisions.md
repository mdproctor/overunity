## D1: Per-build vs composite score relationship

**Choice:** Keep separate scores — per-build `health_score` unchanged, composite window score computed separately
**Alternatives:**
- Align both — update per-build formula to match composite; time_stability and flaky_rate don't make sense at single-build granularity
- Replace per-build — lose per-build granularity for no gain
**Rationale:** The per-build score serves a different purpose (how healthy was this specific run) than the composite (how healthy is CI overall). Different formulas are appropriate.
**Trade-offs:** Two score formulas to maintain; potential confusion if they diverge significantly
**Sources:** `scripts/assemble-storage-payload.py:129`, issue #25
**Exploration:** quick
**Status:** captured

## D2: Compute layer for composite score

**Choice:** Server-side — new `/storage/health-score` endpoint on the Turso Worker
**Alternatives:**
- Client-side — compute in dashboard JS from existing data; no Worker changes but formula logic in frontend, needs sufficient history rows
- Dashboard Worker — compute in Cloudflare dashboard Worker by calling Turso; couples dashboard and storage Workers
**Rationale:** SQL aggregation is fast, reduces client complexity, and weights can be passed as query params. Dashboard gets back a single payload.
**Trade-offs:** New endpoint to maintain on Turso Worker; adds to storage INTERFACE.md
**Sources:** `scripts/backends/turso/worker/src/index.js`, `scripts/backends/storage/INTERFACE.md`
**Exploration:** quick
**Status:** captured

## D3: Trend data format

**Choice:** Hybrid — daily time series for up to 2×window days, with progressive rendering
**Alternatives:**
- Current + previous only — simpler but no sparkline capability
- Full daily series always — wasteful when data is sparse
**Rationale:** Return daily scores; dashboard renders sparkline (5+ points), arrow (2+ points), or just the number (1 point). Adapts to data density naturally.
**Trade-offs:** Slightly more complex endpoint response; dashboard needs three rendering modes
**Sources:** Issue #25 ("trend arrow showing direction")
**Exploration:** quick
**Status:** captured

## D4: Config location in overunity.yaml

**Choice:** New top-level `health:` section with `window`, `weights`, and `thresholds` sub-keys
**Alternatives:**
- Under `dashboard:` — conflates display and computation
- Under `storage:` — unintuitive for users
**Rationale:** Clean namespace, easy to extend, keeps computation config separate from display config.
**Trade-offs:** New top-level section in config; `read-config.py` needs to parse it
**Sources:** `docs/configuration.md`
**Exploration:** quick
**Status:** captured

## D5: Dashboard gauge layout

**Choice:** Hero gauge — standalone prominent ring/arc gauge in a new card between header and current build
**Alternatives:**
- Stats bar with gauge — horizontal bar with gauge + summary stats pulled up from Trends; more density but busier
**Rationale:** Matches the issue's "large gauge in header area" intent. Clean, focused, visually prominent.
**Trade-offs:** Takes vertical space; existing stats stay in Trends card (some duplication)
**Sources:** `scripts/backends/dashboard/cloudflare/index.html:226-235` (current header)
**Exploration:** quick
**Status:** captured
