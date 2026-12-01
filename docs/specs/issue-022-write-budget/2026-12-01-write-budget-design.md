# Write Budget Management — KV Coalescing, Counter Backend, Upstash Redis

**Issue:** mdproctor/overunity#22
**Date:** 2026-12-01
**Status:** Approved

## Context

The Cloudflare KV free tier allows 1,000 writes per day. The dashboard
Worker currently writes to KV on every phase update — approximately 76
writes per build (2 init + ~72 phase updates + 2 finalize). At 10
builds/day that's 760 writes — within budget but tight. At 15
builds/day it exceeds.

The Turso storage backend (#21) handles historical persistence with a
single batch flush per build. What's missing is real-time metrics for
dashboard sparklines and heal rate displays — queries that are too
expensive to run against Turso on every dashboard refresh.

This spec adds three things: KV write coalescing to cut writes ~50%,
a counter backend interface, and an Upstash Redis implementation for
real-time metrics.

## KV Write Coalescing

### Current write pattern

Each phase update triggers a KV write to `current`. A phase goes
through two status transitions (pending→in_progress, in_progress→
success/failure), and may receive intermediate stat updates (test
counts, timing) before the final status change.

Current budget: 2 (init) + ~72 (phase status changes + stat updates)
+ 2 (finalize with history) = ~76 writes/build.

### Coalesced write pattern

Write to KV only on status transitions. Stat-only updates (test
count changes, timing breakdown) are accepted by the Worker but
only merged into the in-memory state — the KV write happens on
the next status transition.

Detection: a write is a status transition when the incoming
`phase.status` differs from the existing phase's `status` in
`current`. If status is unchanged (or absent), the update is
stat-only and deferred.

Coalesced budget: 2 (init) + ~36 (one write per phase per status
transition: in_progress, then success/failure) + 2 (finalize) = ~40
writes/build. A ~47% reduction.

### Implementation in dashboard Worker

Modify the `phase-` write handler (`index.js:86-113`):

```javascript
if (key.startsWith('phase-') && body) {
  const phase = JSON.parse(body);
  if (phase.name) {
    const raw = await env.KV.get('current');
    if (raw) {
      const current = JSON.parse(raw);
      const match = current.phases?.find(
        pp => pp.name.toLowerCase() === phase.name.toLowerCase()
      );
      if (match) {
        const prevStatus = match.status;
        const isTransition = phase.status && phase.status !== prevStatus;
        Object.assign(match, { ...phase, name: match.name });

        if (isTransition) {
          // Status transition — write to KV
          if (!current.events) current.events = [];
          let eventType = null;
          if (phase.status === 'in_progress') eventType = 'phase.started';
          else if (phase.status === 'success') eventType = 'phase.success';
          else if (phase.status === 'failure') eventType = 'phase.failure';
          if (eventType) {
            current.events.push({ type: eventType, phase: phase.name, run_id: current.run_id, ts: Date.now() });
            if (current.events.length > 200) current.events = current.events.slice(-200);
          }
          await env.KV.put('current', JSON.stringify(current));
          await incrementWriteCounter(env);
        }
        // Stat-only update — no KV write, stats will be included
        // in the next status transition write
      }
    }
  }
}
```

### Write budget monitoring

Track KV writes using an embedded `_writeCount` field in the `current`
JSON object. Incremented inside the transition guard, written as part of
the same `KV.put` — zero additional KV operations:

```javascript
if (isTransition) {
  // ... event emission ...
  current._writeCount = (current._writeCount || 0) + 1;
  if (current._writeCount >= 800) {
    console.log(`KV write budget warning: ${current._writeCount}/1000 writes today`);
  }
  await env.KV.put('current', JSON.stringify(current));
}
```

The counter resets naturally when a new build initialises `current`.
No separate KV key, no extra writes, no TTL management.

### Stat-only update response

Stat-only updates still return 200 OK. The caller doesn't need to
know the write was deferred. The dashboard will show the updated
stats on the next page load after the status transition write occurs.

For the `progress` key (init and finalize), writes always go through
— these are critical state changes.

## Counter Backend Interface

### Extension point

New backend type under `backends/counter/`:

```
scripts/backends/counter/
  INTERFACE.md
  upstash/
    backend.sh
    worker/
      src/index.js
      wrangler.toml
      package.json
  none/
    backend.sh
```

### Required functions

| Function | Args | Returns | Purpose |
|---|---|---|---|
| `counter_record_build` | `build_json` | — | Record build-level metrics |
| `counter_record_heal` | `heal_json` | — | Increment heal counters by class |
| `counter_record_tests` | `test_json` | — | Record test pass/fail/flaky rates |
| `counter_query_sparkline` | `metric window_days` | JSON array to stdout | Time-series for sparkline |
| `counter_query_rates` | `metric window_days` | JSON object to stdout | Aggregate rates over window |

### Record payload schemas

**`counter_record_build`** receives the same payload as `storage_flush`
(output of `assemble-storage-payload.py`). Extracts:
- `run_id`, `started` (timestamp)
- `duration_s` (build duration)
- `conclusion` (success/failure/cancelled)
- `total_tests`, `total_failed` → test pass rate
- `total_flaky` → flaky rate
- `health_score`
- `queue_time` (when available)

**`counter_record_heal`** receives:
```json
{
  "run_id": 12345,
  "started": "2026-12-01T10:00:00Z",
  "heal_events": [
    {"error_class": "corrupt_jar", "remedy_succeeded": 1},
    {"error_class": "network", "remedy_succeeded": 0}
  ]
}
```

**`counter_record_tests`** receives:
```json
{
  "run_id": 12345,
  "started": "2026-12-01T10:00:00Z",
  "total_tests": 2500,
  "total_failed": 2,
  "total_flaky": 1,
  "test_pass_rate": 0.9992,
  "flaky_rate": 0.0004
}
```

### Query return schemas

**`counter_query_sparkline(metric, window_days)`**

`metric` is one of: `build_duration`, `test_pass_rate`, `flaky_rate`,
`health_score`, `queue_time`, `heal_rate`.

Returns time-series data points sorted by timestamp ascending:
```json
[
  {"ts": "2026-11-25T10:00:00Z", "value": 2700, "run_id": 12340},
  {"ts": "2026-11-26T10:00:00Z", "value": 2550, "run_id": 12341}
]
```

**`counter_query_rates(metric, window_days)`**

Returns aggregate rates over the window:
```json
{
  "metric": "heal_rate",
  "window_days": 7,
  "total": 15,
  "succeeded": 13,
  "rate": 0.867,
  "breakdown": {
    "corrupt_jar": {"total": 8, "succeeded": 8, "rate": 1.0},
    "network": {"total": 7, "succeeded": 5, "rate": 0.714}
  }
}
```

## Redis Key Schema

All keys use the Upstash REST API (HTTP calls from the Worker).
Time-windowed sorted sets use timestamp as score for range queries
and automatic expiry.

### Build metrics
```
build:duration:7d        ZSET  score=epoch_ms  member="run_id:duration_s"
build:conclusion:7d      ZSET  score=epoch_ms  member="run_id:conclusion"
build:test_pass_rate:7d  ZSET  score=epoch_ms  member="run_id:rate"
build:health_score:7d    ZSET  score=epoch_ms  member="run_id:score"
build:queue_time:7d      ZSET  score=epoch_ms  member="run_id:seconds"
```

### Heal metrics
```
heal:total:{class}       STRING  (INCR per attempt)
heal:success:{class}     STRING  (INCR per success)
heal:events:7d           ZSET  score=epoch_ms  member="run_id:class:result"
```

### Test metrics
```
test:flaky_rate:7d       ZSET  score=epoch_ms  member="run_id:rate"
test:total:7d            ZSET  score=epoch_ms  member="run_id:count"
```

### Window maintenance

On each write, trim entries older than the window:
```
ZREMRANGEBYSCORE key 0 (now - 7*86400*1000)
```

This keeps sorted sets bounded without a cron job. The trim cost
is O(log(N) + M) where M is removed entries — negligible for daily
builds.

## Upstash Worker

A Cloudflare Worker that proxies counter operations to Upstash Redis
via the Upstash REST API (HTTP, no TCP required — compatible with
Cloudflare Workers).

### Routes

| Method | Path | Purpose |
|---|---|---|
| POST | `/counter/build` | Record build metrics |
| POST | `/counter/heal` | Record heal events |
| POST | `/counter/tests` | Record test metrics |
| GET | `/counter/sparkline?metric=X&window=7` | Time-series data |
| GET | `/counter/rates?metric=X&window=7` | Aggregate rates |
| GET | `/health` | Health check |

### Auth

Write routes require `Authorization: Bearer <WRITE_TOKEN>`.
Read routes are public (dashboard reads).

### Upstash REST API pattern

```javascript
async function redisCommand(env, ...args) {
  const resp = await fetch(
    `${env.UPSTASH_REDIS_URL}/${args.map(encodeURIComponent).join('/')}`,
    { headers: { 'Authorization': `Bearer ${env.UPSTASH_REDIS_TOKEN}` } }
  );
  if (!resp.ok) throw new Error(`Redis error: ${resp.status}`);
  const data = await resp.json();
  return data.result;
}
```

Each Redis command is a single HTTP GET/POST. Upstash also supports
pipelining (POST multiple commands in one request) for batch operations
like recording all build metrics at once.

### Pipeline pattern for batch recording

```javascript
async function redisPipeline(env, commands) {
  const resp = await fetch(`${env.UPSTASH_REDIS_URL}/pipeline`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${env.UPSTASH_REDIS_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(commands),
  });
  if (!resp.ok) throw new Error(`Redis pipeline error: ${resp.status}`);
  return resp.json();
}
```

A build record uses one pipeline call with ~8-12 commands:
- 5 ZADD (duration, conclusion, pass rate, health score, queue time)
- 5 ZREMRANGEBYSCORE (trim old entries)
- N INCR (heal counters, 2 per class)

This stays well within Upstash's 500K commands/month. At 10 builds/day:
~15 commands × 10 × 30 = 4,500 commands/month.

### Env vars

```toml
[vars]
UPSTASH_REDIS_URL = "https://your-redis.upstash.io"
# Secrets (set via wrangler secret put):
#   UPSTASH_REDIS_TOKEN — Upstash REST API token
#   WRITE_TOKEN         — overunity counter write auth token
```

## Shell Backend — `counter/upstash/backend.sh`

```bash
counter_record_build() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  curl -sf -X POST "${url}/counter/build" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d "$body" > /dev/null || true
}

counter_record_heal() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  curl -sf -X POST "${url}/counter/heal" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d "$body" > /dev/null || true
}

counter_record_tests() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  curl -sf -X POST "${url}/counter/tests" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d "$body" > /dev/null || true
}

counter_query_sparkline() {
  local metric="$1" window="${2:-7}"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/counter/sparkline?metric=${metric}&window=${window}" \
    2>/dev/null || echo '[]'
}

counter_query_rates() {
  local metric="$1" window="${2:-7}"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then echo '{}'; return; fi
  curl -sf "${url}/counter/rates?metric=${metric}&window=${window}" \
    2>/dev/null || echo '{}'
}
```

## None Backend — `counter/none/backend.sh`

```bash
counter_record_build() { :; }
counter_record_heal() { :; }
counter_record_tests() { :; }
counter_query_sparkline() { echo '[]'; }
counter_query_rates() { echo '{}'; }
```

## Integration — reactor.yml

Add counter flush step after storage flush in the finalize job:

```yaml
- name: Flush counters
  if: always() && steps.result.outputs.cancelled != 'true' && needs.read-config.outputs.counter-backend != 'none' && needs.read-config.outputs.counter-backend != ''
  env:
    OVERUNITY_COUNTER_BACKEND: ${{ needs.read-config.outputs.counter-backend }}
    OVERUNITY_COUNTER_URL: ${{ needs.read-config.outputs.counter-url }}
    OVERUNITY_COUNTER_TOKEN: ${{ secrets[needs.read-config.outputs.counter-token-secret] }}
  run: |
    source .overunity/scripts/backends/counter/${OVERUNITY_COUNTER_BACKEND}/backend.sh
    PAYLOAD=$(cat /tmp/storage-payload.json)
    counter_record_build "$PAYLOAD" || true

    # Extract heal events for counter
    HEAL_JSON=$(python3 -c "
    import json, sys
    p = json.loads(sys.stdin.read())
    print(json.dumps({'run_id': p['run_id'], 'started': p['started'], 'heal_events': p.get('heal_events', [])}))
    " <<< "$PAYLOAD")
    counter_record_heal "$HEAL_JSON" || true

    # Extract test metrics for counter
    TEST_JSON=$(python3 -c "
    import json, sys
    p = json.loads(sys.stdin.read())
    tt = p.get('total_tests', 0)
    tf = p.get('total_failed', 0)
    rate = 1.0 if tt == 0 else round(1.0 - tf/tt, 4)
    fl = p.get('total_flaky', 0)
    fr = round(fl/tt, 4) if tt > 0 else 0.0
    print(json.dumps({'run_id': p['run_id'], 'started': p['started'], 'total_tests': tt, 'total_failed': tf, 'total_flaky': fl, 'test_pass_rate': rate, 'flaky_rate': fr}))
    " <<< "$PAYLOAD")
    counter_record_tests "$TEST_JSON" || true
```

## Configuration — read-config.py

Add counter config parsing alongside storage:

```python
counter = raw.get('counter', {})
# ...
'OVERUNITY_COUNTER_BACKEND': counter.get('backend', 'none'),
'OVERUNITY_COUNTER_URL': counter.get('url', ''),
'OVERUNITY_COUNTER_TOKEN_SECRET': counter.get('token-secret', ''),
```

## Consumer configuration — overunity.yaml

```yaml
counter:
  backend: upstash
  url: https://counter.myorg.workers.dev
  token-secret: UPSTASH_COUNTER_TOKEN
```

## Testing

### Unit tests (test-ci-scripts.py)

- KV write coalescing: stat-only update doesn't trigger KV write
  (test via Worker response or mock)
- Counter config: `read-config.py` parses counter block, defaults to none
- Counter none backend: sources without error, all functions return
  empty
- Counter upstash backend: sources without error, functions gracefully
  fail without URL
- reactor.yml: counter outputs declared, flush step present

### Worker structure tests

- Dashboard Worker: coalescing logic present (status comparison before
  KV write)
- Counter Worker: all 5 routes present, auth check on write routes
- Counter Worker: Redis key schema matches INTERFACE.md

## Files Changed

| File | Change |
|---|---|
| `scripts/backends/counter/INTERFACE.md` | New — counter backend interface |
| `scripts/backends/counter/upstash/backend.sh` | New — shell functions |
| `scripts/backends/counter/upstash/worker/src/index.js` | New — Upstash proxy Worker |
| `scripts/backends/counter/upstash/worker/wrangler.toml` | New — Worker config |
| `scripts/backends/counter/upstash/worker/package.json` | New — Worker deps |
| `scripts/backends/counter/none/backend.sh` | New — no-op backend |
| `scripts/backends/dashboard/cloudflare/worker/src/index.js` | Write coalescing + budget monitoring |
| `scripts/read-config.py` | Parse `counter.*` config |
| `.github/workflows/reactor.yml` | Add counter outputs + flush step |
| `tests/test-ci-scripts.py` | Tests for coalescing, counter config, backends |

## References

- `scripts/backends/dashboard/cloudflare/worker/src/index.js:83-113` — current write-time merge
- `scripts/backends/storage/INTERFACE.md` — storage backend pattern to follow
- `scripts/backends/turso/worker/src/index.js` — Turso Worker pattern
- `scripts/read-config.py:60-86` — existing config parsing pattern
- `.github/workflows/reactor.yml:1235-1248` — storage flush step pattern
- Issue #22 — write budget management
- Issue #21 — Turso backend (dependency, completed)
- Issue #20 — storage backend interface (dependency, completed)
