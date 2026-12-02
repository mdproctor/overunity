---
layout: post
title: "KV Budget Trimming and the Phase Update That Already Worked"
date: 2026-12-02
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [cloudflare, kv, r2, dashboard, free-tier, cleanup]
---

# KV Budget Trimming and the Phase Update That Already Worked

The Cloudflare free-tier budget work continues. Two issues today — one landed cleanly, the other turned into a first-principles re-examination of whether it was needed at all.

## History Moves to R2

The dashboard Worker stored build history as a KV key. One write per build at finalize — not expensive individually, but every write counts when you're budgeting against 1,000/day. R2 gives 1M Class A writes per month. Three orders of magnitude more headroom.

The change was surgical. Four call sites in `index.js` swap `env.KV.get('history')` / `env.KV.put('history', ...)` for R2 equivalents. We added a `readHistory()` helper to deduplicate the read-parse-normalize pattern that was repeated in two places — `refreshDashboardCache` and the GET `/progress` cache-miss path.

```javascript
async function readHistory(env) {
  const obj = await env.R2.get('history');
  if (!obj) return { entries: [], _archives: [] };
  const parsed = JSON.parse(await obj.text());
  return {
    entries: Array.isArray(parsed) ? parsed : (parsed.entries || []),
    _archives: Array.isArray(parsed) ? [] : (parsed._archives || []),
  };
}
```

R2's API returns an `R2ObjectBody` instead of a string, so the caller needs `.text()` before parsing. The helper hides that behind a consistent `{ entries, _archives }` return shape. It also handles the legacy format (plain array vs the `{ entries, _archives }` envelope) — the same normalization that was duplicated inline before.

The latency difference (~50ms R2 vs ~10ms KV) is invisible behind the Cache API's 25-second TTL. The GET `/progress` path hits cache over 99% of the time. The daily KV budget drops from ~100 to ~90 writes for 10 builds.

![History storage migration from KV to R2](images/kv-r2-history-migration.svg)

## The Phase Update That Already Worked

Then came the interesting one. Issue #71 proposed client-side batching for phase updates — collecting multiple `update-progress.sh` PUTs into a single batch request to save KV writes.

The issue was filed before write coalescing and cache-first writes landed. Those two changes already reduced KV writes from ~76/build to ~10/build. The Worker now writes to the Cache API on every phase PUT and flushes to KV only every 5th transition. The issue's premise — "each PUT triggers a KV write" — was no longer true.

I could have closed it and moved on. But the question was worth sitting with: does client-side batching have value beyond the KV savings that are already handled server-side?

Tracing the data flow from first principles turned up something better than batching — dead code.

The dashboard update path had three modes, accumulated over successive optimizations:

1. **`phase-file` mode** — sends a PUT per phase. The Worker intercepts and merges into `current`. This is the only mode used in production.
2. **`phase` mode** — reads the entire progress JSON, modifies one phase with inline Python, writes the whole thing back. Classic read-modify-write. Never called — every caller uses `--parallel`, which routes to `phase-file`.
3. **Phase-file reads in `finish`** — reads ~36 individual `phase-${RUN_ID}-${name}` keys to merge into the final progress. But those keys don't exist in KV — the Worker merged everything into `current`. Every read returns `{}`. Thirty-six wasted HTTP GETs per build.

The right move was the opposite of what the issue proposed. Instead of adding a fourth path (batch), clean up to one path and make that path batch-capable.

![Phase update path cleanup and batching](images/phase-batching-cleanup.svg)

The design that came out: remove the two dead paths, add a `/phases` batch endpoint to the Worker that accepts an array of phase updates and merges them all in a single `readCurrentState → merge N → cacheCurrentState` cycle. Extract the inline merge logic into a shared `mergePhase()` function that both the existing `phase-*` handler and the new `/phases` handler call. `build-level.sh` collects completion results and sends one batch PUT at the end of its repo loop instead of N individual PUTs.

A design review caught three real gaps — the batch path silently broke webhook event emission, deferred completions would be lost when a subsequent repo failed (`set -e` kills the script before the batch collection code runs), and the batch PUT was missing error suppression (`|| true`) that every other dashboard call uses. All fixable, all things that would have been bugs in production.

The spec is committed. Implementation is next session's work. 
