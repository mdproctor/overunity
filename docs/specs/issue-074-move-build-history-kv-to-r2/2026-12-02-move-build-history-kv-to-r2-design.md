# Move build history from KV to R2

**Issue:** #74
**Parent:** #69 (Cloudflare free-tier cost reduction)
**Date:** 2026-12-02

## Problem

Build history is written to KV at finalize (1 write per build). KV has a
1,000 writes/day free-tier limit. R2 has 1M Class A (write) operations/month
free — 3 orders of magnitude more headroom. Moving history to R2 eliminates
one KV write per build from the budget.

## Approach

Add an R2 bucket binding to the existing dashboard Worker. Replace the 4
KV history operations in `index.js` with R2 equivalents. No new Workers,
no service bindings, no migration code.

### What moves to R2

The `history` key only — written once per build at finalize, read on cache
miss (~every 25s). The ~40ms R2 read latency is invisible behind the
Cache API's 25-second TTL.

### What stays on KV

- `current` key — the live build state. KV's ~10ms reads serve the
  real-time dashboard.
- Phase files (`phase-*`) — written via cache-first with checkpoint
  flushes (#22).

## Changes

### Worker (`scripts/backends/dashboard/cloudflare/worker/src/index.js`)

Four call sites change:

| Site | Line | KV call | R2 replacement |
|------|------|---------|---------------|
| GET `/progress` cache miss | 63 | `env.KV.get('history')` | `await env.R2.get('history')` then `.text()` |
| `refreshDashboardCache` fallback | 27 | `env.KV.get('history')` | `await env.R2.get('history')` then `.text()` |
| Finalize write | 195 | `env.KV.put('history', ...)` | `await env.R2.put('history', ...)` |
| GET `/progress` parallel read | 61 | `Promise.all([..., env.KV.get('history')])` | Keep in `Promise.all` with `env.R2.get('history')`, call `.text()` on the result after |

R2 API differences from KV:
- `env.R2.get(key)` returns an `R2ObjectBody` (or `null`), not a string.
  Call `.text()` to get the string content after awaiting.
- `env.R2.put(key, value)` accepts a string directly — same as KV.
- No TTL option (not needed — history is overwritten on each finalize).

### Infrastructure (`wrangler.toml`)

Add R2 bucket binding:

```toml
[[r2_buckets]]
binding = "R2"
bucket_name = "overunity-dashboard-history"
```

### Documentation

- `docs/backends.md` — note R2 dependency for cloudflare dashboard backend.
- `docs/getting-started.md` — add R2 bucket creation step.

### Tests

- Update any test mocks that reference KV history operations.
- Verify finalize flow passes with R2 swap.

## Migration

Clean cutover. No dual-read fallback code.

1. Create R2 bucket: `npx wrangler r2 bucket create overunity-dashboard-history`
2. (Optional) Copy existing history from KV to R2 for continuity
3. Deploy updated Worker: `npx wrangler deploy`
4. Delete KV `history` key after verification

History is ephemeral (last 30 builds, 90-day cutoff), so loss on deploy
is acceptable if the copy step is skipped.

## Trade-offs

- R2 reads are slower than KV (~50ms vs ~10ms) — mitigated by Cache API
  (25s TTL). The GET `/progress` path hits cache >99% of the time.
- R2 objects support larger payloads (5GB vs 25MB for KV) — history
  growth is no longer a concern, though at 30 entries it was never close.
- Dashboard Worker gains an R2 binding, but loses a KV usage — net
  dependency count is unchanged.

## References

- `scripts/backends/dashboard/cloudflare/worker/src/index.js` — all 4 change sites
- `scripts/backends/dashboard/cloudflare/worker/wrangler.toml` — R2 binding addition
- `scripts/backends/publish/r2/worker/wrangler.toml` — R2 binding pattern reference
- Issue #72 — eliminated redundant init history write (already closed)
- Issue #22 — write coalescing / cache-first writes (already closed)
- Issue #69 — parent epic for free-tier cost reduction
