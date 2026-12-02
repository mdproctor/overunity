# Cancelled Build Storage Recovery

**Issue:** #67
**Branch:** `issue-67-cancelled-build-storage`
**Date:** 2026-12-02

## Problem

When a GitHub Actions workflow is cancelled, the `finalize` job in
reactor.yml does not run (`if: always() && !cancelled()`). This means:

1. **Storage** — build data is never flushed. The build is invisible
   to historical queries.
2. **Dashboard** — progress stays "in progress" forever. No history
   entry is written.
3. **Counters** — build/heal/test counters are not recorded.

Dashboard phase data written by `update-progress.sh` during completed
levels survives in the dashboard backend, but nothing archives it.

## Design

### 1. Change finalize job condition

reactor.yml line 1183 — change:
```yaml
if: always() && !cancelled()
```
to:
```yaml
if: always()
```

This lets finalize run even after cancellation. GitHub Actions gives a
grace window for `always()` jobs.

### 2. Remove cancelled guards from flush steps

Three steps in finalize currently have `steps.result.outputs.cancelled != 'true'`
in their conditions:

| Step | Line | Change |
|------|------|--------|
| Finalize CI dashboard | 1255 | Remove `cancelled != 'true'` |
| Flush storage | 1263 | Remove `cancelled != 'true'` |
| Flush counters | 1277 | Remove `cancelled != 'true'` |

Each becomes `if: always() && <backend-configured>`.

### 3. Pass cancellation to dashboard finalization

reactor.yml dashboard finalize step (line 1256-1261) — add a cancelled
branch:

```yaml
if [ "${{ steps.result.outputs.cancelled }}" = "true" ]; then
  bash .overunity/scripts/update-progress.sh finish cancelled || true
elif [ "${{ steps.result.outputs.build_ok }}" = "true" ]; then
  bash .overunity/scripts/update-progress.sh finish success || true
else
  bash .overunity/scripts/update-progress.sh finish failure || true
fi
```

### 4. Handle cancelled conclusion in update-progress.sh

Line 257 — the phase status resolution for in-progress phases currently
maps non-success to failure. Add cancelled handling:

```python
if p.get('status') == 'in_progress':
    if workflow_conclusion == 'success':
        p['status'] = 'success'
    elif workflow_conclusion == 'cancelled':
        p['status'] = 'cancelled'
    else:
        p['status'] = 'failure'
    p['ended'] = '$NOW'
```

### 5. Pass cancellation to assemble-storage-payload.py

Add `--cancelled` flag. When set, `conclusion` is `'cancelled'`
regardless of phase statuses:

```python
parser.add_argument('--cancelled', action='store_true',
    help='Build was cancelled — sets conclusion to cancelled')
```

In `assemble()`, accept `cancelled` parameter:
```python
if cancelled:
    conclusion = 'cancelled'
```

reactor.yml storage flush step — pass the flag when cancelled:

```yaml
CANCELLED_FLAG=""
if [ "${{ steps.result.outputs.cancelled }}" = "true" ]; then
  CANCELLED_FLAG="--cancelled"
fi
python3 .overunity/scripts/assemble-storage-payload.py \
  --progress /tmp/progress.json --finished "$FINISHED" $CANCELLED_FLAG > /tmp/storage-payload.json
```

Same pattern for the counter flush step.

### 6. Auto-retry guard

The auto-retry step (line 1415) fires when `build_ok != 'true'`, which
includes cancellation. `auto-retry.sh` only looks for `failure` results
— when all levels are `cancelled`, it falls through to dispatch a full
rebuild, which is wrong.

Fix: add `steps.result.outputs.cancelled != 'true'` to the auto-retry
step condition:

```yaml
if: steps.result.outputs.build_ok != 'true' && steps.result.outputs.cancelled != 'true' && inputs.retry_count < 2
```

## What's NOT Changing

- Storage flush payload schema — `conclusion: 'cancelled'` is a new
  value but no schema change needed (it's a string field)
- Dashboard backend interface — `dashboard_write_progress` accepts any
  JSON; no change needed
- Counter backend — receives the same payload structure
- Event emission — already gated on `build_ok == 'true'`, correctly
  skips cancelled builds

## References

- reactor.yml:1183-1289 — finalize job
- scripts/update-progress.sh:234-312 — finish handler
- scripts/assemble-storage-payload.py — storage payload assembly
- backends/storage/INTERFACE.md — flush payload schema
