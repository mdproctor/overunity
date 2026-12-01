# Decisions — Write Budget Management (#22)

## D1: Scope

**Choice:** Full issue scope — KV budget protection + Upstash Redis counters
**Alternatives:**
- KV budget protection only — no new services, Turso handles historical queries. Simpler but misses real-time counter capability.
- Turso for everything — eliminate KV entirely. Requires wiring changes in both Workers, adds latency to live dashboard.
**Rationale:** The dashboard needs both cheap real-time counters (heal rates, sparklines) and persistent historical storage (Turso). Upstash Redis fills the counter gap at zero infrastructure cost (free tier: 256 MB, 500K commands/month).
**Trade-offs:** Third external dependency. More moving parts.
**Sources:** Issue #22, Cloudflare KV free tier limits (1K writes/day)
**Exploration:** quick
**Status:** captured

## D2: Architecture — counter backend type

**Choice:** New counter backend type — `backends/counter/{upstash,none}/`
**Alternatives:**
- Extend dashboard Worker — add Upstash routes directly. Couples dashboard and counter concerns.
- Extend Turso Worker — add counter routes alongside storage. Makes the Turso Worker a general-purpose data layer.
**Rationale:** Counters are a distinct concern from dashboard (live state) and storage (historical). The existing pattern (pluggable backends with INTERFACE.md) fits cleanly.
**Trade-offs:** New extension point to maintain. Consumers need another config block in overunity.yaml.
**Sources:** Existing backend pattern (dashboard, storage, events, publish)
**Exploration:** quick
**Status:** captured

## D3: KV write reduction

**Choice:** Write coalescing in dashboard Worker
**Alternatives:**
- Client-side batching — change update-progress.sh protocol. Breaking change for existing consumers.
- No reduction — just add monitoring. Budget is fine at <13 builds/day but doesn't scale.
**Rationale:** Worker-side coalescing is transparent to callers. Only write to KV on status transitions (pending→in_progress, in_progress→success/failure), not on every stat update. Cuts writes ~50%.
**Trade-offs:** Intermediate stat updates (test counts mid-phase) are delayed until the next status transition. Dashboard shows slightly stale test counts during a phase.
**Sources:** Dashboard Worker `index.js:83-113` (write-time merge pattern)
**Exploration:** quick
**Status:** captured

## D4: Counter operations

**Choice:** Full metrics suite — heal counters, build durations, test pass rates, flaky rates, queue times
**Alternatives:**
- Heal + build duration only — smaller scope, sparklines and heal rates.
- Heal only — minimal, build duration from Turso queries.
**Rationale:** Upstash's 500K commands/month is generous. A full metrics suite makes the dashboard rich without expensive Turso queries for real-time displays.
**Trade-offs:** Larger interface surface. Each metric type needs its own Redis key schema.
**Sources:** Issue #22 (heal counters, sparklines), Upstash free tier limits
**Exploration:** quick
**Status:** captured
