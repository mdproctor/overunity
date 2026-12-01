# Debounce Rapid Phase Transitions

**Issue:** #73
**Parent:** #69 (Cloudflare free-tier cost reduction)
**Date:** 2026-12-01

## Problem

Every phase transition triggers an HTTP PUT to the dashboard Worker.
The `in_progress` write is synchronous and blocks build start by
~200-500ms per phase. For phases that complete in under a few seconds,
the `in_progress` state is never visible to any consumer:

- Dashboard UI has a 25s cache TTL — sub-5s states are invisible
- Events consumers can't react to `phase.started` before `phase.success`
  arrives 2 seconds later
- History/storage only needs final state + accurate timing

Each phase currently costs 4 HTTP calls (GET + PUT for `in_progress`,
GET + PUT for `success`). For casehub-all with 36 phases, that's 144
HTTP calls per build.

## Design

### Model: write-on-completion with deferred progress signaling

Instead of eagerly writing every state transition, the build lifecycle
defers the `in_progress` signal by a configurable debounce window
(default 3 seconds). If the phase completes within that window, only
the final status is sent — with the start timestamp included.

```
Phase starts (t=0)
  → record PHASE_START locally
  → spawn background: { sleep 3; send in_progress }
  → build runs...

Fast phase (completes at t=1.5):
  → kill background sender (never fired)
  → send success with started_at=PHASE_START        ← 1 HTTP call

Slow phase (still running at t=3):
  → background sender fires: send in_progress       ← normal path
  → build completes at t=45
  → send success with started_at=PHASE_START         ← 2 HTTP calls
```

### Debounce boundary

`run-with-progress.sh` is the only layer that knows both the start
time and the completion time in the same process. The debounce is a
timing decision between those two events — it belongs here, not in
`update-progress.sh` (would require cross-process coordination via
PID files) or the Worker (requests are independent, would need
Durable Objects).

### Threshold: 3 seconds, layered config

```bash
DEBOUNCE_SECONDS="${OVERUNITY_PHASE_DEBOUNCE:-3}"
```

Three layers, standard overunity pattern:
1. Hardcoded default: 3s in `run-with-progress.sh`
2. Environment variable: `OVERUNITY_PHASE_DEBOUNCE`
3. Config file: `dashboard.debounce` in `overunity.yaml` → `read-config.py`

3s filters phases that complete faster than human reaction time while
showing phases that take long enough for a human to notice. Consumers
needing all `phase.started` events set `dashboard.debounce: 0`.

### started_at passthrough

`update-progress.sh` accepts an optional 5th positional argument
(`started_at`). When provided:

- Skips `dashboard_read_phase` GET call (the read-back only retrieves
  the `started` field — redundant when the caller provides it)
- Uses `started_at` directly as the `started` timestamp
- Duration is computed from `started_at` to `$NOW`

When absent: existing read-back behavior (backward compatible).

Signature change:
```
update-progress.sh phase-file <name> <status> [logfile] [started_at]
update-progress.sh phase      <name> <status> [logfile] [started_at]
```

## Changes

### `scripts/run-with-progress.sh`

Replace synchronous `in_progress` call (line 166) with deferred
background sender:

```bash
DEBOUNCE_SECONDS="${OVERUNITY_PHASE_DEBOUNCE:-3}"
PHASE_START=$(date +%s)
PHASE_START_ISO=$(date -u +%Y-%m-%dT%H:%M:%SZ)

if [ "$DEBOUNCE_SECONDS" -gt 0 ]; then
  {
    sleep "$DEBOUNCE_SECONDS"
    bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" in_progress 2>&1 || true
  } &
  DEBOUNCE_PID=$!
else
  bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" in_progress 2>&1 || \
    echo "::warning::Dashboard update failed for $PHASE"
  DEBOUNCE_PID=""
fi
```

After build completes, cancel or acknowledge the deferred sender:

```bash
DEBOUNCE_CANCELLED=""
if [ -n "${DEBOUNCE_PID:-}" ]; then
  if kill "$DEBOUNCE_PID" 2>/dev/null; then
    wait "$DEBOUNCE_PID" 2>/dev/null || true
    DEBOUNCE_CANCELLED=1
  else
    wait "$DEBOUNCE_PID" 2>/dev/null || true
  fi
fi
```

Pass `started_at` to final status call:

```bash
bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" success \
  "$LOGFILE" "$PHASE_START_ISO"
```

Extend existing `cleanup` trap to kill deferred sender on unexpected exit:

```bash
cleanup() {
  local code=$?
  if [ -n "${DEBOUNCE_PID:-}" ]; then
    kill "$DEBOUNCE_PID" 2>/dev/null || true
    wait "$DEBOUNCE_PID" 2>/dev/null || true
  fi
  if [ "$code" -ne 0 ] && [ -z "${FINAL_SENT:-}" ]; then
    bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" failure \
      "$LOGFILE" "${PHASE_START_ISO:-}" 2>&1 || \
      echo "::warning::Dashboard update failed for $PHASE"
  fi
}
```

### `scripts/update-progress.sh`

Add 5th positional arg (`STARTED_AT`) to `phase-file` and `phase` cases.

In the `phase-file` case: when `STARTED_AT` is non-empty, skip
`dashboard_read_phase` GET and use `STARTED_AT` as `started`:

```bash
STARTED_AT="${5:-}"

if [ -n "$STARTED_AT" ]; then
  echo '{}' > "$TMPDIR_PF/existing.json"
  # Use provided started_at — no read-back needed
else
  dashboard_read_phase "phase-$SAFE_NAME" > "$TMPDIR_PF/existing.json" \
    2>/dev/null || echo '{}' > "$TMPDIR_PF/existing.json"
fi
```

In the Python block, prefer `STARTED_AT` over read-back:

```python
started_override = '$STARTED_AT'
if started_override:
    data['started'] = started_override
else:
    data['started'] = existing.get('started', '$NOW')
```

Apply the same pattern to the `phase` case (direct progress.json
update path).

### `scripts/read-config.py`

Map `dashboard.debounce` → `OVERUNITY_PHASE_DEBOUNCE`. Follow the
existing config key mapping pattern.

### No changes required

- Worker (`index.js`) — handles whatever arrives; one or two
  transitions both produce correct state
- Dashboard backend interface (`INTERFACE.md`) — no new functions
- `build-level.sh` — calls `run-with-progress.sh` unchanged
- Providers — no involvement
- Dashboard HTML — no changes

## Edge Cases

**Trap cleanup:** If `run-with-progress.sh` exits unexpectedly, the
extended `cleanup` trap kills `$DEBOUNCE_PID` and sends failure with
`started_at`.

**Debounce = 0:** Disables debounce. Sends `in_progress` synchronously
as before. For consumers needing all `phase.started` events.

**Dry run mode:** The debounce should be placed after the dry run
check (currently line 352-357) so the background process is never
spawned for dry runs. Dry runs send success directly and exit.

**Self-healing retry:** If the first attempt fails, the deferred sender
has already fired (the build took >3s to fail) or was killed. The retry
doesn't re-send `in_progress`. Duration is measured from original start.

**Race: kill vs. send:** `kill $DEBOUNCE_PID` might arrive while the
background sender is past `sleep` and executing `update-progress.sh`.
In this case, `kill` succeeds (the subshell is still alive) but the
child process (`bash update-progress.sh`) may complete or be interrupted.
Either outcome is correct:
- If in_progress was sent: the success write follows normally.
- If in_progress was interrupted: no phase file exists, success write
  creates the full record via `started_at`.

**Concurrent phases (--parallel mode):** Each phase runs in its own
`run-with-progress.sh` invocation with its own `DEBOUNCE_PID`. No
shared state — concurrent debounces don't interfere.

## Impact

| Metric | Before | After | Saving |
|--------|--------|-------|--------|
| HTTP calls/phase (fast) | 4 (GET+PUT×2) | 1 (PUT) | 3 |
| HTTP calls/phase (slow) | 4 (GET+PUT×2) | 2 (PUT×2) | 2 |
| HTTP calls/build (36 phases, 20 fast) | 144 | 52 | 92 (64%) |
| KV transitions/build | ~36 | ~16-20 | ~16-20 |
| Build latency overhead | ~7-18s | ~3-8s | ~4-10s |

## Testing

- Unit tests for debounce threshold: fast phase (<3s) produces 1 write,
  slow phase (>3s) produces 2 writes
- Verify duration accuracy: `duration_s` is correct regardless of
  whether `in_progress` was sent
- Verify `debounce=0` disables debounce (synchronous in_progress)
- Verify trap cleanup kills deferred sender on failure
- Verify concurrent phases don't interfere
- Verify existing test suite passes unchanged (97 tests)

## References

- `scripts/run-with-progress.sh:165-166` — current synchronous in_progress call
- `scripts/update-progress.sh:162-187` — phase-file handler with read-back GET
- `scripts/backends/dashboard/cloudflare/worker/src/index.js:129-172` — Worker phase-file handler
- `scripts/read-config.py` — config→env var mapping pattern
- Issue #72 — cache-first writes (Cache API for phase updates, KV at checkpoints)
- Issue #22 — write coalescing (CHECKPOINT_INTERVAL = 5)
- Issue #69 — parent: Cloudflare free-tier cost reduction
