# Multi-Topology Dashboard Design

**Issue:** #95 — Multi-topology dashboard: reactor + individual repo views
**Date:** 2026-12-05
**Status:** Draft

## Problem

The dashboard supports exactly one active build. KV key `current` holds
the in-progress build; `history` holds completed builds. When an org runs
both a multi-repo reactor build and individual repo builds, they fight
over the same key. There is no way to view per-repo health independently
of the reactor pipeline, and no org-wide view across disjoint repos.

## Solution

Two new capabilities:

1. **Org-scoped topology isolation** — the Worker gains URL path routing
   so each topology and standalone repo writes to its own KV keyspace.
2. **Org landing page** — a new frontend view showing all topologies and
   standalone repos in an org, with aggregate stats. Click a topology to
   get the full scoped dashboard.

## Data Model

### KV Key Structure

Org is the top-level namespace. Topologies and standalone repos are
children. An org can have 1..N topologies (a topology can be as small as
two repos with a dependency).

```
org:{org-id}:topology:{tid}:current     — active build state
org:{org-id}:topology:{tid}:history     — R2 object key for build history
org:{org-id}:repo:{name}:current        — standalone repo active build
org:{org-id}:repo:{name}:history        — R2 object key for repo history
```

### Discovery

KV `list()` with prefix `org:{org-id}:topology:` discovers all
topologies. No shared mutable index key — eliminates race conditions
when concurrent builds self-register.

Standalone repos discovered via `list()` with prefix
`org:{org-id}:repo:`.

### Self-Registration

A topology or repo appears in the dashboard when its first build writes
to the Worker. The init payload establishes the KV key. No pre-registration
or config file needed.

### Budget Projections

| Scenario | Topologies | Builds/day | KV writes/day | % of limit |
|----------|-----------|------------|---------------|-----------|
| Single reactor | 1 | 10 | 90 | 9% |
| Reactor + 5 standalone | 6 | 10 + 15 | 135 | 13.5% |
| Reactor + 10 standalone | 11 | 10 + 30 | 180 | 18% |

Standalone repos use simpler builds (~3 KV writes: init + ~1
checkpoint + finalize) vs reactor's ~9. Free tier (1,000 writes/day)
is comfortable.

## Worker Changes

### URL Path Routing

The Worker parses URL paths to derive KV key prefixes:

```
/t/{tid}/progress    → org:{org}:topology:{tid}:current (read/write)
/t/{tid}/phases      → merge into org:{org}:topology:{tid}:current
/t/{tid}/events      → events from org:{org}:topology:{tid}:current
/r/{name}/progress   → org:{org}:repo:{name}:current (read/write)
/r/{name}/phases     → merge into org:{org}:repo:{name}:current
/org/{org}/summary   → aggregation endpoint (read-only)
```

The org ID comes from a Worker environment variable (`ORG_ID`) set at
deploy time. Multi-org Workers are not supported — each org deploys its
own Worker (the Worker is free-tier, so there is no cost penalty).

### Backwards Compatibility

Requests to the root path (`/progress`, `/phases`) continue to work
unchanged — they map to the default topology (or a legacy no-topology
mode). Existing deployments with no `topology-id` configured continue
to function without changes.

### Aggregation Endpoint

`GET /org/{org}/summary` returns:

```json
{
  "org": "casehubio",
  "topologies": [
    {
      "id": "casehub-all",
      "current": { "run_id": 123, "status": "in_progress", "started": "...", "phases_summary": { "success": 5, "failure": 1, "pending": 2 } },
      "last_build": { "conclusion": "failure", "ended": "...", "duration_s": 420 }
    }
  ],
  "repos": [
    {
      "name": "engine",
      "current": { "run_id": 456, "status": "success", ... },
      "history": [ { "conclusion": "success", ... }, ... ]
    }
  ],
  "stats": {
    "total_repos": 15,
    "pass_rate": 0.87,
    "recent_failures": 2
  }
}
```

Built via KV `list()` + batch `get()` in one Worker invocation. Cached
with 25s TTL (same as existing progress cache).

### Run-ID Ownership

Existing run-ID ownership enforcement continues unchanged — each
topology's `current` key has its own owner. A reactor build and a
standalone repo build can run concurrently without conflicts.

## Frontend Changes

### Target: Pages-Based Dashboard

Built on `index-pages.html` from #98 (landed as 444c0eb). The pages
dashboard uses web components (`<overunity-pipeline>`, `<pages-line-chart>`,
`PagesMetric`, etc.) which provide the building blocks for org landing
page elements.

### Navigation

URL hash encodes the current view:

- `#org=casehubio` — org landing page
- `#org=casehubio&topology=casehub-all` — topology focus
- `#org=casehubio&repo=engine` — standalone repo focus (future)

The top nav shows the current org and a breadcrumb for topology drill-down.
Back navigation returns to the org landing.

### Org Landing Page

Shown when no topology is focused (`#org=casehubio`):

1. **Aggregate stats row** — total repos, overall pass rate, active builds,
   recent failures. Rendered as `PagesMetric` tiles.

2. **Topology cards** — one card per topology from the aggregation endpoint.
   Each card shows:
   - Topology name
   - Current build status (green/red/yellow dot + "building"/"passed"/"failed")
   - Last build result and duration
   - Phase summary (e.g. "5/8 passed")
   - Click to drill into full topology view

   Stale topologies (last build > 30 days) are visually faded with a
   "last seen" timestamp.

3. **Combined build timeline** — recent builds across all topologies,
   sorted by time. Each row shows topology name, run ID, conclusion,
   duration. Clickable to drill in.

4. **Standalone repo list** — sortable by:
   - Name (alphabetical)
   - Recent build time
   - Recent failure time

   Filterable by status pills:
   - Passed (green)
   - Failed (red)
   - Building (yellow/spinner)
   - Not configured (grey — repos in the org not yet on overunity)

   Each repo row shows: name, current status dot, last build result,
   short history (last 5-10 builds as compact dots).

### Topology Focus Page

Shown when a topology is selected (`#org=casehubio&topology=casehub-all`):

Identical to today's dashboard experience, reading from
`/t/{tid}/progress` instead of `/progress`:

- Pipeline visualization (`<overunity-pipeline>`)
- Stats tiles (tests, duration, heals)
- Build history with expandable details
- Trend charts
- Event log with filtering
- Build/cancel buttons

All stats, history, and events are scoped to the focused topology.

### Data Loading

- Org landing: single fetch to `/org/{org}/summary`
- Topology focus: fetch `/t/{tid}/progress` (same as today's `/progress`)
- Polling: 30s interval (same as today), scoped to current view

## Configuration

### overunity.yaml

```yaml
# Reactor build (casehub-all)
org: casehubio
topology-id: casehub-all
dashboard:
  backend: cloudflare
  url: https://my-dashboard.workers.dev
  token-secret: CI_DASHBOARD_TOKEN

# Standalone repo
org: casehubio
dashboard:
  backend: cloudflare
  url: https://my-dashboard.workers.dev
  token-secret: CI_DASHBOARD_TOKEN
```

### topology-id Validation

- DNS label format: `[a-z0-9-]`
- 1-63 characters
- Must not start or end with hyphen
- Validated in `read-config.py` — build fails early on invalid ID
- `org` is required when `topology-id` is present (KV keys need both)

The 63-character limit leaves ample room in KV's 512-byte key limit
even with the full prefix (`org:casehubio:topology:casehub-all:current`
= 48 characters).

### read-config.py Changes

`read-config.py` emits:
- `TOPOLOGY_ID` — the topology-id or empty
- `CI_DASHBOARD_URL` — with topology prefix baked in

For a topology build: `CI_DASHBOARD_URL=https://worker.dev/t/casehub-all`
For a standalone repo: `CI_DASHBOARD_URL=https://worker.dev/r/engine`

HTTP-based backends (Cloudflare) construct URLs from `CI_DASHBOARD_URL`
as they already do — zero `backend.sh` changes needed.

## Backend Changes

### Cloudflare Backend (`backend.sh`)

No changes. All functions already use `$CI_DASHBOARD_URL` to construct
request URLs. The topology prefix in the URL provides scoping
transparently.

### GitHub Pages Backend (`backend.sh`)

Directory-based scoping: writes to `$DASHBOARD_WORK_DIR/t/$TOPOLOGY_ID/`
instead of `$DASHBOARD_WORK_DIR/`. Falls back to root when
`OVERUNITY_TOPOLOGY_ID` is unset (backwards-compatible).

### None Backend

No changes (all functions are no-ops).

### INTERFACE.md Update

Document `OVERUNITY_TOPOLOGY_ID` as an available environment variable.
Note that HTTP backends get scoping via URL path; non-HTTP backends
should use the env var for directory/key scoping.

## Component Summary

| Component | Change | Size |
|-----------|--------|------|
| `read-config.py` | Emit `topology-id`, validate, bake prefix into URL | S |
| Worker `src/index.js` | URL path routing (~30 lines), aggregation endpoint (~30 lines), KV key prefixing | M |
| `index-pages.html` | Org landing page, view switcher, topology-scoped loading | L |
| `overunity.yaml` schema | Add `topology-id` field | XS |
| `docs/configuration.md` | Document `topology-id` | XS |
| `github-pages/backend.sh` | Directory-based scoping | S |
| `INTERFACE.md` | Document topology env var | XS |
| Tests | Multi-topology scenarios in `test-ci-scripts.py` | M |

## Out of Scope

- Per-topology storage/counter backends (health scores, sparklines) —
  follow-up work
- Standalone repo focus page (expanded per-repo view) — future, start
  with the repo list on the org landing page
- Decommissioning/deleting stale topologies from KV — handled visually
  (faded cards); explicit KV cleanup is a future admin feature
- Cascade/eager propagation dashboard changes — #99 handles propagation;
  the dashboard reads whatever topology data is written

## References

- `scripts/backends/dashboard/cloudflare/worker/src/index.js` — current Worker
- `scripts/backends/dashboard/cloudflare/index-pages.html` — pages dashboard (#98)
- `scripts/backends/dashboard/INTERFACE.md` — backend contract
- `scripts/update-progress.sh` — progress update orchestration
- `scripts/init-dashboard.py` — init payload builder
- `scripts/read-config.py` — config parser
- `docs/configuration.md` — overunity.yaml reference
- Issue #94 — single-repo mode (data source for standalone repos)
- Issue #98 — pages-based dashboard (target frontend)
- Issue #99 — unified cascade propagation
