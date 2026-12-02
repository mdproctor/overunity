# Client-side phase batching

**Issue:** #71
**Parent:** #69 (Cloudflare free-tier cost reduction)
**Date:** 2026-12-02

## Problem

The dashboard phase update path has accumulated dead code from successive
optimizations (#22 write coalescing, #70 cache-first writes). Two of
three code paths are unused:

1. **`phase` mode** in `update-progress.sh` (lines 212-256) — reads
   entire progress, modifies one phase, writes back. Never called in
   production. All callers use `--parallel`.
2. **Phase-file reads in `finish`** (lines 269-274) — reads ~36
   `phase-${RUN_ID}-${name}` keys per build. These keys don't exist in
   KV (the Worker merges all updates into `current`). Every read returns
   `{}`. Wastes ~36 HTTP GETs per build.

The surviving path (`phase-file` mode) sends individual PUTs per phase.
When multiple repos complete in sequence within `build-level.sh`, each
sends its own PUT — a separate Worker invocation and cache-write cycle
for each. Batching these into a single PUT reduces Worker invocations
and cache-write cycles.

## Approach

Remove dead code paths. Add a batch endpoint to the Worker so the
surviving single path supports both individual and batched phase updates.
Wire `build-level.sh` to batch completion updates at the level boundary.

## Changes

### 1. Worker — extract merge logic, add `/phases` endpoint

**Extract `mergePhase` function** from the inline `phase-*` handler
(lines 137-184). The function takes the `current` state object and a
phase update, finds the matching phase by name, merges the data, tracks
transitions, and appends events. Returns the transition count (0 or 1).

**Extract `shouldCheckpoint` function** from the inline checkpoint logic.
Takes `current` and a transition count, returns whether to flush to KV.
Semantics: adds `transitionCount` to `_transitionsSinceFlush` and fires
at most once (when cumulative count >= CHECKPOINT_INTERVAL). A batch of
10 transitions produces 1 checkpoint, not 2 — this means more data is
at risk if the cache evicts between checkpoints, but the trade-off is
intentional (fewer KV writes).

**Add `phases` handler:**
```javascript
if (key === 'phases') {
  const phases = JSON.parse(body);
  const current = await readCurrentState(url, env);
  if (current?.phases) {
    let transitionCount = 0;
    for (const phase of phases) {
      transitionCount += mergePhase(current, phase);
    }
    await cacheCurrentState(url, current);
    if (shouldCheckpoint(current, transitionCount)) {
      await env.KV.put('current', JSON.stringify(current));
    }
    if (transitionCount > 0) {
      await refreshDashboardCache(url, env, current);
    }
  }
}
```

Single `readCurrentState` → merge all → single `cacheCurrentState`.

**Event timestamp note:** Cloudflare Workers freeze `Date.now()` for the
duration of a request. Batch events will share identical timestamps,
unlike individual PUTs which get distinct timestamps from separate
requests. Consumers filtering with `since=lastTs` get all-or-none for
batch events. This is acceptable — consumers don't depend on sub-second
ordering between completion events within a level.

**Keep the `phase-*` handler** for the Cloudflare backend (direct curl
calls, debugging). Refactor it to call `mergePhase` instead of inlining
the logic.

### 2. Backend interface — add `dashboard_write_phases`

Add to `scripts/backends/dashboard/INTERFACE.md`:

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `dashboard_write_phases` | `json_array` | — | Batch-update multiple phases (single request) |

**Cloudflare backend** (`backend.sh`):
```bash
dashboard_write_phases() {
  local body="$1"
  curl -sf -X PUT "$CI_DASHBOARD_URL/phases" \
    -H "Authorization: Bearer $CI_DASHBOARD_TOKEN" \
    -H "Content-Type: application/json" \
    -H "X-Run-Id: ${GITHUB_RUN_ID:-0}" \
    -d "$body" > /dev/null
}
```

**Other backends** (github-pages, none): loop over the array and call
`dashboard_write_phase` per item. They don't benefit from batching
but the interface is uniform.

### 3. Shell cleanup — `update-progress.sh`

**Remove `phase` mode** (lines 212-256). Dead code — never called.

**Remove phase-file reads from `finish`** (lines 269-274). Dead code —
reads always return `{}`.

**Add `phase-batch` command:**
```bash
update-progress.sh phase-batch <json_array>
```
Calls `dashboard_write_phases` with the JSON array. Also iterates the
array and calls `events_emit` for each phase whose status is a
transition (`in_progress`, `success`, `failure`) — this ensures the
webhook and github-artifacts events backends receive completion events.
The cloudflare-kv events backend embeds events server-side in the Worker
and does not need client-side emission, but the other backends do.

**Remove `--parallel` flag from `run-with-progress.sh`** and the `MODE`
variable. All 4 callers (`build-level.sh:155`,
`reactor.yml:567`,
`build-level/action.yml:245`,
`build-sliced-level/action.yml:173,175`) are within overunity — update
them to drop `--parallel`. No external consumers exist.

**Rename `phase-file` to `phase-update`** in the case statement. No
alias needed — update the 2 internal call sites that reference it.

**Update usage string** to reflect the new command set:
```
Usage: update-progress.sh {phase-update <name> <status> [log] [started]|phase-batch <json>|finish <conclusion>}
```

### 4. `build-level.sh` — batch completions

Currently each `run-with-progress.sh` call sends its own completion PUT.
Change the flow:

**Modify the repo loop** to pass `--defer-result` to `run-with-progress.sh`:
```bash
bash "$SCRIPTS_PATH/run-with-progress.sh" --defer-result "$PHASE_NAME" $BUILD_CMD ...
```

**Add an EXIT trap** to send deferred results on any exit (success or
failure). This ensures that if repo B fails after repo A succeeds, repo
A's deferred success is still sent to the dashboard:
```bash
cleanup_deferred() {
  BATCH="["
  FIRST=true
  for f in /tmp/phase-result-*.json; do
    [ -f "$f" ] || continue
    if [ "$FIRST" = true ]; then FIRST=false; else BATCH="$BATCH,"; fi
    BATCH="$BATCH$(cat "$f")"
  done
  BATCH="$BATCH]"
  if [ "$BATCH" != "[]" ]; then
    bash "$SCRIPTS_PATH/update-progress.sh" phase-batch "$BATCH" || echo "::warning::Batch dashboard update failed"
  fi
}
trap cleanup_deferred EXIT
```

The `|| echo "::warning::..."` follows the existing convention —
dashboard updates are best-effort and must not fail the build job.

### 5. `run-with-progress.sh` — `--defer-result` flag

When `--defer-result` is passed:
- The `in_progress` update fires as normal (immediate, for dashboard)
- On completion (success/failure), write the phase JSON to
  `/tmp/phase-result-${SAFE_NAME}.json` instead of calling
  `update-progress.sh`
- The cleanup trap still sends a failure update directly (crash safety —
  if `run-with-progress.sh` itself crashes, the deferred file may not
  exist yet)

When `--defer-result` is NOT passed:
- Behavior is unchanged (sends completion update immediately)

### 6. Documentation

**`docs/backends.md` daily budget table:** Update finalize row to
"1 KV write (current) + 1 R2 write (history)" (was "2 KV writes").
Note that batched completions reduce checkpoint count (N completions
in one cycle = at most 1 checkpoint instead of N).

**`docs/backends.md` free-tier techniques:** Add a section on
client-side batching explaining the `/phases` endpoint.

**`scripts/backends/dashboard/INTERFACE.md`:** Add `dashboard_write_phases`
to the required functions table.

### 7. Tests

- Add test: `dashboard: batch phases endpoint merges multiple updates`
  — verify that a `PUT /phases` with 3 phase updates produces the
  correct merged state.
- Add test: `dashboard: batch phases shares single checkpoint cycle`
  — verify that N transitions in one batch produce at most 1 KV
  checkpoint.
- Add test: `finish` works without phase-file reads (the current finish
  tests already pass, since the reads were no-ops — verify this
  explicitly).
- Verify `build-level.sh` batch collection works with the existing
  `run-with-progress.sh` tests.

## Trade-offs

- Two PUT paths in the Worker for phase updates (`phase-*` for singles,
  `/phases` for batches). Mitigated by shared `mergePhase` logic.
- `--defer-result` adds a flag to `run-with-progress.sh`. Complexity
  is minimal — it's a write-to-file vs write-to-HTTP switch at the
  final update point.
- Batch checkpoint semantics: a batch of 10 transitions produces at
  most 1 KV checkpoint instead of 2. More data is at risk if the cache
  evicts between checkpoints. Acceptable because finalize corrects stale
  `in_progress` phases from cached data.
- Batch event timestamps: all events in a batch share `Date.now()` from
  one Worker request. Loses sub-second ordering within a level's
  completion events. Acceptable — no consumer depends on this.

## Migration

No migration needed. The `/phases` endpoint is additive. The dead code
removal and `--parallel` flag removal are internal to overunity's
scripts — all callers are within the repo.

## References

- `scripts/backends/dashboard/cloudflare/worker/src/index.js` — phase handler (lines 137-184), merge target
- `scripts/update-progress.sh` — dead `phase` mode (lines 212-256), dead finish reads (lines 269-274), events_emit calls (lines 200-209)
- `scripts/run-with-progress.sh` — `--parallel` flag (line 146), completion PUTs (lines 431-433)
- `scripts/build-level.sh` — repo loop (lines 136-156), batch collection point
- `scripts/backends/dashboard/INTERFACE.md` — backend contract
- `scripts/backends/events/webhook/backend.sh` — events_emit implementation (affected by batch)
- `scripts/backends/events/github-artifacts/backend.sh` — events_emit implementation (affected by batch)
- `docs/backends.md` — daily budget table, free-tier techniques
- Issue #22 — write coalescing (made `phase` mode and finish reads dead)
- Issue #70 — cache-first writes (made phase-file KV keys vestigial)
- Issue #74 — history to R2 (finalize is now 1 KV + 1 R2)
- Issue #69 — parent epic
