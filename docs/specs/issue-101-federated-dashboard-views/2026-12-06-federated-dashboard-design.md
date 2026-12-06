# Federated Dashboard Views — Design

**Issue:** #101 — Federated dashboard views: topology-agnostic, multi-org aggregation
**Date:** 2026-12-06
**Status:** Draft

## Problem

The overunity dashboard shows builds from one Worker. A developer working
across multiple orgs — each with its own Worker deployment — must open
separate dashboards to see their builds. There is no unified view across
orgs and no way to compare build health between projects.

## Prerequisites

This design builds on #95 (multi-topology dashboard, closed), which
landed:

- Worker URL routing: `/t/{tid}/`, `/r/{name}/`, `/org/{org}/summary`
- KV scoping: `org:{org}:topology:{tid}:current`
- Self-registration (topologies appear on first build)
- Pages dashboard (`index-pages.html`) with org landing page, topology
  cards, topology drill-down, hash navigation
- `handleOrgSummary()` aggregation across topologies within a Worker

#101 adds the layer above: cross-Worker, cross-org federation.

## Solution

Two changes:

1. **Worker `/topology` endpoint** — each Worker stores and serves its
   pipeline topology, making it self-describing for remote dashboards.
2. **Frontend multi-source** — the pages dashboard reads a
   `dashboard-sources.json` config file, fetches from N Worker URLs,
   and renders a unified view with comparative analytics.

No new infrastructure. No aggregator Worker. The browser fetches
directly from each Worker (CORS is already `*` on all Workers). A
federated dashboard is a static HTML page deployed to GitHub Pages
with a JSON config file — zero cost.

## Worker Changes

### `/topology` Endpoint

Each Worker stores pipeline topology and serves it on request.

**Init path (`init-dashboard.py`):**

Add the raw `pipeline.yaml` text to the init payload under a
`topology_yaml` key. The Worker stores it in KV on init:

```javascript
// In the isInit branch of the progress handler
if (data.topology_yaml) {
  await env.KV.put(prefix + 'topology', data.topology_yaml);
}
```

**GET handler:**

```javascript
if (key === 'topology') {
  const raw = await env.KV.get(prefix + 'topology');
  if (!raw) return new Response('', { status: 404, headers: corsHeaders() });
  return new Response(raw, {
    headers: { ...corsHeaders(), 'content-type': 'text/yaml', 'cache-control': 'max-age=300' }
  });
}
```

Returns raw YAML text. The dashboard already has js-yaml loaded and
already parses pipeline.yaml client-side (`window._pipeline =
jsyaml.load(t)`). Storing raw YAML avoids defining a new JSON schema.

**Cache:** 5-minute `max-age`. Topology changes only on init (when
pipeline.yaml changes and a build runs). Long cache is safe.

**KV budget:** One additional key per topology (`{prefix}topology`).
Written once per init. Negligible impact.

**Backward compatibility:** Existing Workers without stored topology
return 404. The dashboard falls back to fetching `pipeline.yaml` from
its own origin (current behavior).

### No Other Worker Changes

The existing `/org/{org}/summary`, `/t/{tid}/progress`, and `/events`
endpoints are used as-is. No schema changes.

## Frontend Changes

All changes target `index-pages.html` (the pages-based dashboard from
#98).

### Configuration: `dashboard-sources.json`

A static JSON file served alongside `index-pages.html`:

```json
{
  "sources": [
    {
      "id": "casehubio",
      "url": "https://casehubio-ci.workers.dev",
      "org": "casehubio",
      "label": "casehub"
    },
    {
      "id": "oss",
      "url": "https://oss-builds.workers.dev",
      "org": "default",
      "label": "OSS"
    },
    {
      "id": "client",
      "url": "https://client-ci.workers.dev",
      "org": "clientx",
      "label": "client-x"
    }
  ]
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `id` | yes | Unique identifier for this source (used in URL hash) |
| `url` | yes | Worker base URL |
| `org` | yes | Org ID configured on this Worker (`ORG_ID` env var) |
| `label` | yes | Display name in the dashboard |

**Fallback:** If the file is absent or fails to load, the dashboard
operates in single-source mode (current behavior). Existing deployments
are unaffected.

**Deployment:** Users fork or copy the dashboard files to a GitHub
Pages repo, edit `dashboard-sources.json` with their Worker URLs, push.
Personal federated dashboard at `username.github.io/my-dashboard`.

### Sources Landing Page

Shown as the default view when multiple sources are configured.
Replaces the org landing page as the entry point.

**Data loading:**

On load, fetch `/org/{org}/summary` from each source URL in parallel.
Each fetch is independent — a failing source does not block others.

```javascript
const results = await Promise.allSettled(
  sources.map(s => fetch(s.url + '/org/' + s.org + '/summary'))
);
```

**Layout:**

1. **Source filter pills** — one pill per source, all active by default.
   Click to toggle visibility. Pill state (which sources are
   visible) persists to localStorage so it survives page reloads.
   Same visual pattern as the existing event log filter chips.

   ```
   [casehub] [OSS] [client-x]
   ```

2. **Aggregate stats row** — across all visible sources: total
   topologies, overall pass rate, active builds, recent failures.
   Recalculates when filter pills change.

3. **Topology card grid** — all topologies from all visible sources in
   a flat grid. Each card shows:
   - Topology name
   - Source label (small tag below the name)
   - Status indicator (green/red/yellow dot)
   - Last build time
   - Phase summary (e.g. "5/8 passed")
   - Test count

   Cards reuse the existing topology card rendering from #95's org
   landing. The source label is the only new element per card.

   Click a card to drill into the full pipeline view for that topology.

4. **Comparative analytics** — below the grid (see §Comparative
   Analytics).

**Error handling for partially-available sources:**

- Unreachable source: its pills shows a subtle error indicator. Its
  topologies render as greyed-out cards with "unreachable" and a
  last-seen timestamp (from the previous successful fetch, stored in
  memory).
- Failed sources retry on the next poll cycle (30s).
- One failing source does not degrade the view for other sources.

### Navigation

Hash-based, extending the existing #95 scheme:

| Hash | View |
|------|------|
| (empty) | Sources landing (when multi-source) or org landing (single-source) |
| `#source=casehubio&topology=casehub-all` | Topology focus from a specific source |

Breadcrumb: `All Sources > casehub > casehub-all`

Back from topology focus returns to the sources landing.

**Routing `dashboardUrl`:**

The pages dashboard currently hardcodes `dashboardUrl = location.origin`.
With multi-source, each data fetch must route to the correct Worker URL
based on the focused source. The topology focus view reads the source
config to determine which Worker URL to fetch from:

```javascript
function workerUrlForSource(sourceId) {
  const source = config.sources.find(s => s.id === sourceId);
  return source ? source.url : location.origin;
}
```

### Topology Drill-Down

When a topology card is clicked, the dashboard:

1. Sets hash to `#source={sourceId}&topology={topologyId}`
2. Fetches `/topology` from that source's Worker URL to get pipeline
   structure (falls back to local `pipeline.yaml` on 404)
3. Fetches `/t/{tid}/progress` from that source's Worker URL
4. Renders the existing topology focus view (pipeline viz, stats,
   history, event log, charts)

The topology focus view is unchanged from #95 — only the data source
URL is different.

**Build/cancel actions:** Scoped to the focused topology's Worker. The
GitHub token stored in localStorage authenticates via the Worker's
`/github/dispatch` and `/github/cancel` proxies. If different Workers
proxy to different GitHub repos, the user may need different tokens.
For the initial version, one token is used for all sources (most
personal dashboards use the same PAT across orgs).

### Comparative Analytics

A section on the sources landing page, below the topology grid.
Respects the source filter pills — only visible sources are included.

**Overlay charts** (one line per visible topology):
- Build duration trend
- Pass rate over time
- Flaky test rate

Data comes from each source's `/progress` response history array
(already fetched for the topology cards). Each history entry has
`duration_s`, `total_tests`, `total_flaky`, `conclusion`. No
additional Worker requests needed.

Charts use the existing pages-line-chart component or uPlot, with
one series per topology, color-coded by source.

**Rankings table** (sortable by any column):

| Topology | Source | Pass Rate | Avg Duration | Flaky Rate | Trend |
|----------|--------|-----------|-------------|------------|-------|
| casehub-all | casehub | 92% | 12m | 0.3% | +5% |
| client-platform | client-x | 78% | 8m | 1.2% | -3% |
| website | OSS | 100% | 2m | 0% | -- |

Trend is calculated from the history array: compare the last N builds
to the N before that. Positive = improving, negative = degrading.

**Health score comparison:** If a source has the `/storage/health-score`
endpoint configured, its topologies show a health score column. Sources
without it gracefully omit the column (show "—").

**Graceful degradation:** Sources with no history (first build, or
history not stored in R2) show "—" in comparative columns. The rankings
table still renders with available data.

### Polling

Each source is polled independently on a 30-second interval (matching
the existing poll rate). Fetches are staggered slightly to avoid
thundering herd (e.g. source 0 at t=0, source 1 at t=3s, source 2 at
t=6s).

When in topology focus view, only the focused source is polled (the
sources landing is not updated in the background).

**Free-tier budget:** Each leaf Worker already caches `/progress` with
25s TTL. Dashboard polling from a few browser tabs is well within the
100,000 requests/day free-tier limit. 3 viewers x 5 sources x 2,880
polls/day = 43,200 requests spread across 5 Workers = ~8,640 per
Worker, far below the limit.

## Deployment Model

A federated dashboard is a set of static files on GitHub Pages:

```
my-dashboard/
  index-pages.html          (copy from overunity)
  dashboard-bundle.js       (copy from overunity)
  overunity-pipeline.js     (copy from overunity)
  dashboard-sources.json    (user creates this)
```

Adding a source = adding a URL to `dashboard-sources.json` and pushing.
No Worker changes, no infrastructure, no cost.

The dashboard files could also be served from the same Worker as a
source (e.g. via Cloudflare Pages alongside the Worker). But GitHub
Pages is the simplest path and matches the zero-cost pattern.

## Component Summary

| Component | Change | Size |
|-----------|--------|------|
| Worker `src/index.js` | `/topology` GET handler, store topology on init | S |
| `init-dashboard.py` | Include raw pipeline.yaml in init payload | S |
| `index-pages.html` | Sources landing page, filter pills, multi-source fetching, comparative analytics, navigation changes | L |
| `dashboard-sources.json` | New config file (template + docs) | XS |
| `docs/configuration.md` | Document federated dashboard setup | S |
| Tests | Multi-source scenarios | M |

## Delivery Phases

### Phase 1: Worker `/topology` endpoint

- Modify `init-dashboard.py` to include `topology_yaml` in init payload
- Add GET `/topology` handler to Worker
- Store `topology_yaml` in KV on init
- Backward compatible: no changes to existing dashboard behavior

### Phase 2: Frontend multi-source

- Load and parse `dashboard-sources.json` (fall back to single-source)
- Sources landing page with topology grid and filter pills
- Cross-Worker data fetching with per-source error handling
- Navigation changes (hash routing, breadcrumbs)
- Topology drill-down using remote `/topology` endpoint
- Comparative analytics section (overlay charts, rankings table)

## Out of Scope

- Server-side aggregation (aggregator Worker) — YAGNI. Browser-side
  fetching handles realistic source counts. Revisit if 50+ sources
  become a use case.
- Cross-source event correlation — events are per-topology. A unified
  event stream across sources is a future enhancement.
- Per-source authentication — read access is unauthenticated (Workers
  return CORS `*`). If a source needs read auth, that's a Worker-level
  concern, not a dashboard concern.
- Storage/counter backend federation — health scores and counters are
  per-Worker. The dashboard reads whatever each source exposes.
- Dashboard-to-dashboard linking — one federated dashboard linking to
  another. Each dashboard is self-contained.

## Security

Build data served by Workers is unauthenticated for reads (CORS `*`).
This is the existing posture — federation does not change it. For
private/commercial deployments, access control is a Worker-level
concern (e.g. Cloudflare Access, IP restrictions). The dashboard
respects whatever the Worker serves.

Write operations (build trigger, cancel) require a GitHub PAT stored
in localStorage. This is per-browser, not per-source. If different
sources need different tokens, that's a future enhancement.

## References

- `scripts/backends/dashboard/cloudflare/worker/src/index.js` — Worker code (parseScope, handleOrgSummary, corsHeaders)
- `scripts/backends/dashboard/cloudflare/index-pages.html` — pages dashboard (org landing, topology cards, hash navigation)
- `scripts/backends/dashboard/cloudflare/index.html` — original dashboard (chart system, event log)
- `scripts/backends/dashboard/INTERFACE.md` — backend contract
- `scripts/init-dashboard.py` — init payload builder
- `docs/specs/issue-95-multi-topology-dashboard/2026-12-05-multi-topology-dashboard-design.md` — multi-topology design (#95)
- `docs/configuration.md` — overunity.yaml reference
- `docs/backends.md` — backend documentation including free-tier techniques
- Issue #101 — federated dashboard views
- Issue #95 — multi-topology dashboard (prerequisite, closed)
- Issue #98 — pages-based dashboard (target frontend)
