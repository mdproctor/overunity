# heal.degradation Event Emission — Design Spec

**Issue:** #108
**Branch:** issue-108-heal-degradation-events
**Scale:** S/Med

## Problem

When healing effectiveness degrades below threshold, the dashboard shows
warnings and build-time annotations fire (if opted in). But there is no
event emitted — webhook subscribers, the event watcher, and
github-artifacts consumers have no way to react to degradation.

## Solution

Emit `heal.degradation` events during the build finalize flow, one per
degraded error class. Each event carries the class name, rate, trigger
type, and suggestion. Works across all events backends:

- **webhook / github-artifacts:** Shell-side `events_emit` from
  `update-progress.sh` finalize
- **cloudflare-kv:** Worker-side embedding during finalize KV write

## Architecture

```
Build finalize
─────────────
update-progress.sh "finish" flow
  ├─ archive build to history
  ├─ emit build.success/failure/cancelled event
  ├─ NEW: query /storage/heal-stats
  └─ NEW: for each degraded class:
       events_emit "heal.degradation" "$event_json"

Dashboard Worker finalize write (cloudflare-kv only)
  ├─ embed build.success/failure/cancelled in events[]
  └─ NEW: query handleQueryHealStats internally
       for each degraded class:
         events[].push({ type: "heal.degradation", ... })
```

## Components

### 1. Event type registration

Add `heal.degradation` to `docs/events.md` and
`scripts/backends/events/INTERFACE.md`:

```
| heal.degradation | Build finalize (per class) | error_class, repair_rate, trigger, suggestion, run_id |
```

**Event data shape:**

```json
{
  "type": "heal.degradation",
  "error_class": "network",
  "repair_rate": 0.5,
  "trigger": "rate",
  "suggestion": "Check GitHub Actions runner connectivity",
  "run_id": 12345,
  "ts": 1733529600000,
  "cicd.pipeline.name": "CI Build",
  "cicd.pipeline.run.id": "12345",
  "vcs.repository.url.full": "https://github.com/myorg/myrepo",
  "vcs.ref.head.revision": "abc1234",
  "vcs.ref.head.name": "main"
}
```

OTel attributes follow the existing pattern — same resource attributes
as other build-level events.

### 2. Shell-side emission (webhook, github-artifacts)

In `update-progress.sh`, after the existing `events_emit` for the
build conclusion event (line 416), add a heal-stats query and
degradation event emission:

```bash
if [ -n "${OVERUNITY_STORAGE_URL:-}" ]; then
  heal_response=$(curl -sf --connect-timeout 3 --max-time 10 \
    "${OVERUNITY_STORAGE_URL}/storage/heal-stats?window_days=${OVERUNITY_HEALTH_WINDOW:-7}&threshold=${OVERUNITY_HEAL_WARN_THRESHOLD:-0.7}&consec=${OVERUNITY_HEAL_CONSEC_FAILURES:-3}" \
    2>/dev/null || echo '[]')
  python3 -c "
import json, sys, os
data = json.loads(sys.stdin.read())
run_id = os.environ.get('GITHUB_RUN_ID', '0')
for r in data:
    if r.get('warning'):
        event = {
            'type': 'heal.degradation',
            'error_class': r['error_class'],
            'repair_rate': r.get('repair_rate', 0),
            'trigger': r['warning'].get('trigger', ''),
            'suggestion': r['warning'].get('suggestion', ''),
            'run_id': int(run_id),
            'ts': int(__import__('time').time() * 1000),
        }
        print(json.dumps(event))
" <<< "$heal_response" | while IFS= read -r event_json; do
    events_emit "heal.degradation" "$event_json" 2>/dev/null || true
  done
fi
```

**Curl timeout:** Same 3s connect / 10s max as build-time warnings.
On timeout, `|| echo '[]'` suppresses silently — degradation events
are advisory. The build must not block for Worker availability.

**When storage is unavailable:** No events emitted. `events:none` +
`storage:none` users get no degradation events — consistent with no
heal-stats data being available.

### 3. Worker-side embedding (cloudflare-kv)

In the dashboard Worker's finalize write path (index.js:257-271),
after embedding the build conclusion event and before writing to KV,
query heal-stats internally and embed degradation events:

```javascript
// After line 265: existing.events.push({ type: build conclusion ... })
// Before line 266: await env.KV.put(...)

// Query heal-stats internally (reuse handleQueryHealStats logic)
try {
  const healUrl = new URL(url);
  healUrl.pathname = '/storage/heal-stats';
  healUrl.searchParams.set('window_days', '7');
  healUrl.searchParams.set('threshold', '0.7');
  healUrl.searchParams.set('consec', '3');
  const healStats = await handleQueryHealStatsInternal(healUrl, env);
  for (const r of healStats) {
    if (r.warning) {
      existing.events.push({
        type: 'heal.degradation',
        error_class: r.error_class,
        repair_rate: r.repair_rate,
        trigger: r.warning.trigger,
        suggestion: r.warning.suggestion,
        run_id: existing.run_id,
        ts: Date.now(),
      });
    }
  }
} catch (_) {
  // Heal-stats query failure should not block finalize
}
```

**`handleQueryHealStatsInternal`:** Extract the core logic from
`handleQueryHealStats()` into a function that returns the results
array directly instead of wrapping in a Response. The existing
`handleQueryHealStats()` calls this and wraps in `jsonResponse()`.

```javascript
async function handleQueryHealStatsInternal(url, env) {
  // ... existing query logic, returns results array ...
}

async function handleQueryHealStats(url, env) {
  const results = await handleQueryHealStatsInternal(url, env);
  return jsonResponse(results);
}
```

**Error handling:** The `try/catch` around the heal-stats query ensures
that any failure (Turso unavailable, archived database) does not block
the finalize KV write. Degradation events are advisory.

### 4. Filter pattern support

The existing glob filter already handles `heal.*` and `heal.degradation`
patterns. The watcher can subscribe:

```bash
bash scripts/watch-events.sh "heal.degradation" --poll=30
```

Webhook subscribers can filter with `heal.degradation` or `heal.*` in
their subscription config.

### 5. Events TCK test

Add a test to the events backend TCK suite (`tests/test-ci-scripts.py`)
verifying that `heal.degradation` appears in the event type documentation
and that the event data shape matches the spec.

## Deferred

None.

## Testing

1. **Shell emission:** Test that `update-progress.sh finish` emits
   `heal.degradation` events when storage returns warnings. Mock the
   curl response with a fixture containing warning data. Verify one
   event per degraded class.

2. **Worker embedding:** Structural test verifying the Worker source
   contains `heal.degradation` event embedding in the finalize path.

3. **Event type registration:** Test that `docs/events.md` and
   `events/INTERFACE.md` include `heal.degradation`.

4. **Filter matching:** Verify `heal.degradation` matches `heal.*`,
   `*.degradation`, and exact `heal.degradation` filters.

5. **Existing tests pass:** All 388+ tests must still pass.

## Files Changed

| File | Change |
|------|--------|
| `scripts/update-progress.sh` | Add heal-stats query and degradation event emission in finalize flow |
| `scripts/backends/dashboard/cloudflare/worker/src/index.js` | Extract `handleQueryHealStatsInternal()`, embed degradation events in finalize KV write |
| `scripts/backends/events/INTERFACE.md` | Register `heal.degradation` event type with data schema |
| `docs/events.md` | Register `heal.degradation` event type |
| `tests/test-ci-scripts.py` | Tests for degradation event emission and registration |

## References

- `scripts/update-progress.sh:355-421` — build finalize flow
- `scripts/update-progress.sh:412-416` — existing build event emission
- `scripts/backends/dashboard/cloudflare/worker/src/index.js:257-271` — Worker finalize KV write
- `scripts/backends/dashboard/cloudflare/worker/src/index.js:261-265` — build conclusion event embedding
- `scripts/backends/turso/worker/src/index.js:186-249` — handleQueryHealStats with daily series
- `scripts/backends/events/INTERFACE.md` — events backend interface
- `scripts/run-with-progress.sh:509-523` — existing build-time heal-stats query pattern
- `docs/events.md` — existing event type registry
- Issue #19 — parent (heal feedback loop, deferred section)
- Issue #108 — this issue
