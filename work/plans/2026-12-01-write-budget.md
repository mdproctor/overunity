# Write Budget Management Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> subagent-driven-development (recommended) or executing-plans to
> implement this plan task-by-task. Each task follows TDD
> (test-driven-development) and uses ide-tooling for structural
> editing. Steps use checkbox (`- [ ]`) syntax for tracking.

**Focal issue:** #22 — Worker write-budget management — batch writes, route real-time vs historical
**Issue group:** #22

**Goal:** Cut KV writes ~50% via coalescing, add write budget monitoring,
and create a counter backend with Upstash Redis for real-time metrics
(sparklines, heal rates, test pass rates).

**Architecture:** KV write coalescing in the dashboard Worker (write only
on status transitions, not stat updates). New counter backend extension
point (`backends/counter/`) following the established backend pattern.
Upstash Worker proxies counter operations to Upstash Redis via REST API.

**Tech Stack:** Bash, Python 3, JavaScript (Cloudflare Workers), Upstash Redis REST API

## Global Constraints

- All files are shell scripts, Python, or plain JS — no TypeScript, no bundler
- Cloudflare Workers free tier: 10ms CPU, 1K KV writes/day
- Upstash Redis free tier: 256 MB, 500K commands/month
- Backend pattern: folder under `backends/<type>/` with `backend.sh` + INTERFACE.md
- Counter functions follow naming convention `counter_<verb>_<noun>`

---

## Batch 1: KV write coalescing and budget monitoring

After this batch: dashboard Worker writes to KV only on status
transitions (~40 writes/build instead of ~76). Budget monitoring
tracks daily writes and logs warnings at 80%.

### Task 1: Dashboard Worker — write coalescing + budget monitoring

**Files:**
- Modify: `scripts/backends/dashboard/cloudflare/worker/src/index.js:86-113`
- Test: `tests/test-ci-scripts.py` (new tests at end)

**Interfaces:**
- Produces: coalesced KV write behavior (transparent to callers)

- [ ] **Step 1: Write failing tests for coalescing behavior**

Add to `tests/test-ci-scripts.py`:

```python
# ── Dashboard write coalescing tests ─────────────────────────────

DASHBOARD_WORKER = os.path.join(REPO_ROOT, 'scripts', 'backends', 'dashboard', 'cloudflare', 'worker', 'src', 'index.js')

@test('dashboard: Worker has write coalescing logic')
def _():
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    assert 'isTransition' in content or 'is_transition' in content or 'prevStatus' in content, 'Missing status transition detection for write coalescing'
    kv_put_count = content.count("env.KV.put('current'") + content.count('env.KV.put("current"')
    phase_section = content[content.find("key.startsWith('phase-')"):content.find('} else if (key ===')]
    assert 'prevStatus' in phase_section, 'Phase handler should check prevStatus for coalescing'

@test('dashboard: Worker has budget monitoring')
def _():
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    assert '_budget' in content or 'writeCounter' in content or 'write_counter' in content, 'Missing KV write budget monitoring'
    assert '800' in content or '80%' in content or 'budget' in content.lower(), 'Missing 80% budget warning threshold'

@test('dashboard: stat-only updates do not trigger KV write in phase handler')
def _():
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    phase_handler = content[content.find("key.startsWith('phase-')"):]
    phase_handler = phase_handler[:phase_handler.find('} else if (key ===') if '} else if (key ===' in phase_handler else len(phase_handler)]
    kv_puts = [i for i in range(len(phase_handler)) if phase_handler[i:].startswith("env.KV.put(")]
    for put_idx in kv_puts:
        before = phase_handler[:put_idx]
        assert 'isTransition' in before or 'Transition' in before or 'prevStatus' in before, f'KV.put in phase handler at position {put_idx} not guarded by transition check'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'dashboard.*coalescing|dashboard.*budget|dashboard.*stat-only'`
Expected: FAIL

- [ ] **Step 3: Implement write coalescing in dashboard Worker**

Modify the phase-write handler in `scripts/backends/dashboard/cloudflare/worker/src/index.js`. Replace the unconditional `env.KV.put('current', ...)` at line 113 with a transition-guarded write:

```javascript
      // Write-time merge: phase updates merge into current immediately.
      // KV write only on status transitions — stat-only updates are deferred.
      // Budget: 2 (init) + ~36 (phases × 1 transition each) + 2 (finalize) = ~40 writes/build.
      if (key.startsWith('phase-') && body) {
        try {
          const phase = JSON.parse(body);
          if (phase.name) {
            const raw = await env.KV.get('current');
            if (raw) {
              const current = JSON.parse(raw);
              if (current?.phases) {
                const match = current.phases.find(
                  pp => pp.name.toLowerCase() === phase.name.toLowerCase()
                );
                if (match) {
                  const prevStatus = match.status;
                  const isTransition = phase.status && phase.status !== prevStatus;
                  Object.assign(match, { ...phase, name: match.name });

                  if (isTransition) {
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
                  // Stat-only update: merged in memory but not written to KV.
                  // Stats will be included in the next status transition write.
                }
              }
            }
          }
```

Add the budget monitoring function before `corsHeaders()`:

```javascript
async function incrementWriteCounter(env) {
  const today = new Date().toISOString().slice(0, 10);
  const key = `_budget:${today}`;
  const raw = await env.KV.get(key);
  const count = raw ? parseInt(raw) + 1 : 1;
  await env.KV.put(key, String(count), { expirationTtl: 86400 });
  if (count >= 800) {
    console.log(`KV write budget warning: ${count}/1000 writes today`);
  }
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'dashboard.*coalescing|dashboard.*budget|dashboard.*stat-only'`
Expected: PASS

- [ ] **Step 5: Verify full test suite**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures

- [ ] **Step 6: Commit**

```bash
git add scripts/backends/dashboard/cloudflare/worker/src/index.js tests/test-ci-scripts.py
git commit -m "feat(dashboard): KV write coalescing and budget monitoring Refs #22"
```

---

## Batch 2: Counter backend interface and none backend

After this batch: counter backend extension point exists with
INTERFACE.md, none backend works, config parsing handles counter
block, and reactor.yml has the counter flush step.

### Task 2: Counter interface, none backend, config, and reactor wiring

**Files:**
- Create: `scripts/backends/counter/INTERFACE.md`
- Create: `scripts/backends/counter/none/backend.sh`
- Modify: `scripts/read-config.py:60-87`
- Modify: `.github/workflows/reactor.yml:145-155` (outputs) and after line 1248 (flush step)
- Test: `tests/test-ci-scripts.py` (new tests)

**Interfaces:**
- Produces: `counter_record_build(json)`, `counter_record_heal(json)`,
  `counter_record_tests(json)`, `counter_query_sparkline(metric, window)`,
  `counter_query_rates(metric, window)` — shell functions exported by backend.sh

- [ ] **Step 1: Write failing tests**

Add to `tests/test-ci-scripts.py`:

```python
# ── Counter backend tests ────────────────────────────────────────

COUNTER_NONE = os.path.join(REPO_ROOT, 'scripts', 'backends', 'counter', 'none', 'backend.sh')

@test('counter: none backend sources without error')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_NONE}'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'source failed: {result.stderr}'

@test('counter: none record_build is no-op')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_NONE} && counter_record_build "{{}}"'],
        capture_output=True, text=True
    )
    assert result.returncode == 0

@test('counter: none query_sparkline returns empty array')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_NONE} && counter_query_sparkline build_duration 7'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []

@test('counter: none query_rates returns empty object')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_NONE} && counter_query_rates heal_rate 7'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == {}

@test('read-config: counter defaults to none')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config.get('OVERUNITY_COUNTER_BACKEND') == 'none'

@test('read-config: counter config parsed')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({
            'org': 'test',
            'counter': {
                'backend': 'upstash',
                'url': 'https://counter.example.com',
                'token-secret': 'MY_TOKEN',
            }
        }, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_COUNTER_BACKEND'] == 'upstash'
    assert config['OVERUNITY_COUNTER_URL'] == 'https://counter.example.com'
    assert config['OVERUNITY_COUNTER_TOKEN_SECRET'] == 'MY_TOKEN'

@test('reactor.yml: counter outputs declared in read-config')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'counter-backend:' in content, 'Missing counter-backend output'

@test('reactor.yml: counter flush step in finalize')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'Flush counters' in content or 'counter_record_build' in content, 'Missing counter flush in finalize'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'counter|read-config.*counter'`
Expected: FAIL (files don't exist yet)

- [ ] **Step 3: Create counter INTERFACE.md**

Create `scripts/backends/counter/INTERFACE.md`:

```markdown
# Counter Backend Interface

Each backend is a folder under `backends/counter/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

` ` `bash
source "scripts/backends/counter/${OVERUNITY_COUNTER_BACKEND}/backend.sh"
` ` `

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `counter_record_build` | `build_json` | — | Record build-level metrics (duration, conclusion, test rates, health score) |
| `counter_record_heal` | `heal_json` | — | Increment heal counters by error class |
| `counter_record_tests` | `test_json` | — | Record test pass/fail/flaky rates |
| `counter_query_sparkline` | `metric window_days` | JSON array to stdout | Time-series data for sparkline display |
| `counter_query_rates` | `metric window_days` | JSON object to stdout | Aggregate rates over window |

## Record Payload Schemas

### `counter_record_build(build_json)`

Receives the same payload as `storage_flush` (output of
`assemble-storage-payload.py`). Extracts build-level metrics.

### `counter_record_heal(heal_json)`

` ` `json
{
  "run_id": 12345,
  "started": "2026-12-01T10:00:00Z",
  "heal_events": [
    {"error_class": "corrupt_jar", "remedy_succeeded": 1}
  ]
}
` ` `

### `counter_record_tests(test_json)`

` ` `json
{
  "run_id": 12345,
  "started": "2026-12-01T10:00:00Z",
  "total_tests": 2500,
  "total_failed": 2,
  "total_flaky": 1,
  "test_pass_rate": 0.9992,
  "flaky_rate": 0.0004
}
` ` `

## Query Return Schemas

### `counter_query_sparkline(metric, window_days)`

`metric` is one of: `build_duration`, `test_pass_rate`, `flaky_rate`,
`health_score`, `queue_time`, `heal_rate`.

Returns time-series data points sorted by timestamp ascending:

` ` `json
[{"ts": "2026-11-25T10:00:00Z", "value": 2700, "run_id": 12340}]
` ` `

### `counter_query_rates(metric, window_days)`

Returns aggregate rates over the window:

` ` `json
{"metric": "heal_rate", "window_days": 7, "total": 15, "succeeded": 13, "rate": 0.867,
 "breakdown": {"corrupt_jar": {"total": 8, "succeeded": 8, "rate": 1.0}}}
` ` `

## Environment

Backends can read these env vars set by the orchestration layer:

- `OVERUNITY_COUNTER_URL` — from `counter.url` in overunity.yaml
- `OVERUNITY_COUNTER_TOKEN` — from the secret named in `counter.token-secret`

## Existing Backends

| Backend | Storage | Queries | Infrastructure |
|---------|---------|---------|---------------|
| `upstash` | Upstash Redis (via Worker) | Sparklines, rates | Worker in `upstash/worker/` |
| `none` | — | Empty results | None |
```

- [ ] **Step 4: Create none backend**

Create `scripts/backends/counter/none/backend.sh`:

```bash
#!/usr/bin/env bash
# No-op counter backend — all writes silently succeed, all queries return empty.
# Used when counter.backend is 'none' in overunity.yaml.

counter_record_build() { :; }
counter_record_heal() { :; }
counter_record_tests() { :; }
counter_query_sparkline() { echo '[]'; }
counter_query_rates() { echo '{}'; }
```

- [ ] **Step 5: Add counter config to read-config.py**

In `scripts/read-config.py`, add after the `storage` block (~line 60):

```python
counter = raw.get('counter', {})
```

Add to the return dict (~line 86):

```python
'OVERUNITY_COUNTER_BACKEND': counter.get('backend', 'none'),
'OVERUNITY_COUNTER_URL': counter.get('url', ''),
'OVERUNITY_COUNTER_TOKEN_SECRET': counter.get('token-secret', ''),
```

Also add to the docstring header (~line 31):

```python
#   OVERUNITY_COUNTER_BACKEND     — upstash | none
#   OVERUNITY_COUNTER_URL         — counter Worker URL
#   OVERUNITY_COUNTER_TOKEN_SECRET — secret name for counter auth
```

- [ ] **Step 6: Add counter outputs and flush step to reactor.yml**

In `.github/workflows/reactor.yml`, add after storage outputs (~line 154):

```yaml
      counter-backend: ${{ steps.config.outputs.OVERUNITY_COUNTER_BACKEND }}
      counter-url: ${{ steps.config.outputs.OVERUNITY_COUNTER_URL }}
      counter-token-secret: ${{ steps.config.outputs.OVERUNITY_COUNTER_TOKEN_SECRET }}
```

Add after the storage flush step (~line 1248):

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
          HEAL_JSON=$(python3 -c "
          import json, sys
          p = json.loads(sys.stdin.read())
          print(json.dumps({'run_id': p['run_id'], 'started': p['started'], 'heal_events': p.get('heal_events', [])}))
          " <<< "$PAYLOAD")
          counter_record_heal "$HEAL_JSON" || true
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

- [ ] **Step 7: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'counter|read-config.*counter'`
Expected: all PASS

- [ ] **Step 8: Verify full test suite**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures

- [ ] **Step 9: Commit**

```bash
git add scripts/backends/counter/ scripts/read-config.py .github/workflows/reactor.yml tests/test-ci-scripts.py
git commit -m "feat(counter): counter backend interface, none backend, config and reactor wiring Refs #22"
```

---

## Batch 3: Upstash backend — Worker and shell functions

After this batch: Upstash counter Worker proxies to Upstash Redis.
Shell backend functions curl the Worker. Full metrics suite: build
duration, conclusion, test pass rate, health score, queue time, heal
counters, flaky rate.

### Task 3: Upstash Worker

**Files:**
- Create: `scripts/backends/counter/upstash/worker/src/index.js`
- Create: `scripts/backends/counter/upstash/worker/wrangler.toml`
- Create: `scripts/backends/counter/upstash/worker/package.json`
- Test: `tests/test-ci-scripts.py` (new tests)

**Interfaces:**
- Produces: HTTP endpoints `/counter/build`, `/counter/heal`,
  `/counter/tests`, `/counter/sparkline`, `/counter/rates`, `/health`

- [ ] **Step 1: Write failing tests for Worker structure**

Add to `tests/test-ci-scripts.py`:

```python
COUNTER_WORKER = os.path.join(REPO_ROOT, 'scripts', 'backends', 'counter', 'upstash', 'worker', 'src', 'index.js')

@test('counter: upstash Worker has all required routes')
def _():
    with open(COUNTER_WORKER) as f:
        content = f.read()
    assert '/counter/build' in content, 'Missing /counter/build route'
    assert '/counter/heal' in content, 'Missing /counter/heal route'
    assert '/counter/tests' in content, 'Missing /counter/tests route'
    assert '/counter/sparkline' in content, 'Missing /counter/sparkline route'
    assert '/counter/rates' in content, 'Missing /counter/rates route'
    assert '/health' in content, 'Missing /health route'

@test('counter: upstash Worker has auth check on write routes')
def _():
    with open(COUNTER_WORKER) as f:
        content = f.read()
    assert 'WRITE_TOKEN' in content, 'Missing WRITE_TOKEN auth check'
    assert 'Unauthorized' in content or '401' in content, 'Missing 401 response for unauthorized'

@test('counter: upstash Worker uses Redis pipeline')
def _():
    with open(COUNTER_WORKER) as f:
        content = f.read()
    assert 'pipeline' in content.lower(), 'Missing Redis pipeline for batch operations'
    assert 'UPSTASH_REDIS_URL' in content, 'Missing UPSTASH_REDIS_URL env var'

@test('counter: upstash Worker trims old entries')
def _():
    with open(COUNTER_WORKER) as f:
        content = f.read()
    assert 'ZREMRANGEBYSCORE' in content or 'zremrangebyscore' in content, 'Missing ZREMRANGEBYSCORE for window maintenance'

@test('counter: upstash wrangler.toml has required vars')
def _():
    toml_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'counter', 'upstash', 'worker', 'wrangler.toml')
    with open(toml_path) as f:
        content = f.read()
    assert 'UPSTASH_REDIS_URL' in content, 'Missing UPSTASH_REDIS_URL in wrangler.toml'
    assert 'UPSTASH_REDIS_TOKEN' in content, 'Missing UPSTASH_REDIS_TOKEN reference'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'counter.*upstash'`
Expected: FAIL (files don't exist)

- [ ] **Step 3: Create Upstash Worker**

Create `scripts/backends/counter/upstash/worker/src/index.js`:

```javascript
export default {
  async fetch(request, env) {
    try {
      const url = new URL(request.url);
      const path = url.pathname;

      if (request.method === 'OPTIONS') {
        return new Response(null, { headers: corsHeaders() });
      }

      if (path === '/health') {
        return jsonResponse({ ok: true });
      }

      // Write routes — require auth
      if (request.method === 'POST') {
        const token = request.headers.get('Authorization')?.replace('Bearer ', '');
        if (token !== env.WRITE_TOKEN) {
          return new Response('Unauthorized', { status: 401, headers: corsHeaders() });
        }

        if (path === '/counter/build') return handleRecordBuild(request, env);
        if (path === '/counter/heal') return handleRecordHeal(request, env);
        if (path === '/counter/tests') return handleRecordTests(request, env);
      }

      // Read routes — public
      if (request.method === 'GET') {
        if (path === '/counter/sparkline') return handleSparkline(url, env);
        if (path === '/counter/rates') return handleRates(url, env);
      }

      return new Response('Not found', { status: 404, headers: corsHeaders() });
    } catch (e) {
      return jsonResponse({ error: e.message }, 500);
    }
  }
};

const WINDOW_MS = 7 * 86400 * 1000;

async function handleRecordBuild(request, env) {
  const data = await request.json();
  const ts = new Date(data.started || Date.now()).getTime();
  const runId = data.run_id;
  const now = Date.now();
  const cutoff = now - WINDOW_MS;

  const commands = [
    ['ZADD', 'build:duration:7d', ts, `${runId}:${data.duration_s || 0}`],
    ['ZADD', 'build:conclusion:7d', ts, `${runId}:${data.conclusion || 'unknown'}`],
    ['ZADD', 'build:health_score:7d', ts, `${runId}:${data.health_score ?? 1.0}`],
    ['ZREMRANGEBYSCORE', 'build:duration:7d', 0, cutoff],
    ['ZREMRANGEBYSCORE', 'build:conclusion:7d', 0, cutoff],
    ['ZREMRANGEBYSCORE', 'build:health_score:7d', 0, cutoff],
  ];

  const tt = data.total_tests || 0;
  const tf = data.total_failed || 0;
  const passRate = tt === 0 ? 1.0 : Math.round((1.0 - tf / tt) * 10000) / 10000;
  commands.push(['ZADD', 'build:test_pass_rate:7d', ts, `${runId}:${passRate}`]);
  commands.push(['ZREMRANGEBYSCORE', 'build:test_pass_rate:7d', 0, cutoff]);

  if (data.queue_time != null) {
    commands.push(['ZADD', 'build:queue_time:7d', ts, `${runId}:${data.queue_time}`]);
    commands.push(['ZREMRANGEBYSCORE', 'build:queue_time:7d', 0, cutoff]);
  }

  await redisPipeline(env, commands);
  return jsonResponse({ ok: true });
}

async function handleRecordHeal(request, env) {
  const data = await request.json();
  const ts = new Date(data.started || Date.now()).getTime();
  const cutoff = Date.now() - WINDOW_MS;
  const commands = [];

  for (const he of (data.heal_events || [])) {
    const cls = he.error_class;
    commands.push(['INCR', `heal:total:${cls}`]);
    if (he.remedy_succeeded) {
      commands.push(['INCR', `heal:success:${cls}`]);
    }
    const result = he.remedy_succeeded ? 'success' : 'fail';
    commands.push(['ZADD', 'heal:events:7d', ts, `${data.run_id}:${cls}:${result}`]);
  }

  if (commands.length > 0) {
    commands.push(['ZREMRANGEBYSCORE', 'heal:events:7d', 0, cutoff]);
    await redisPipeline(env, commands);
  }
  return jsonResponse({ ok: true });
}

async function handleRecordTests(request, env) {
  const data = await request.json();
  const ts = new Date(data.started || Date.now()).getTime();
  const cutoff = Date.now() - WINDOW_MS;

  const commands = [
    ['ZADD', 'test:total:7d', ts, `${data.run_id}:${data.total_tests || 0}`],
    ['ZADD', 'test:flaky_rate:7d', ts, `${data.run_id}:${data.flaky_rate || 0}`],
    ['ZREMRANGEBYSCORE', 'test:total:7d', 0, cutoff],
    ['ZREMRANGEBYSCORE', 'test:flaky_rate:7d', 0, cutoff],
  ];

  await redisPipeline(env, commands);
  return jsonResponse({ ok: true });
}

const METRIC_KEYS = {
  build_duration: 'build:duration:7d',
  test_pass_rate: 'build:test_pass_rate:7d',
  health_score: 'build:health_score:7d',
  queue_time: 'build:queue_time:7d',
  flaky_rate: 'test:flaky_rate:7d',
  heal_rate: 'heal:events:7d',
};

async function handleSparkline(url, env) {
  const metric = url.searchParams.get('metric') || 'build_duration';
  const windowDays = parseInt(url.searchParams.get('window') || '7');
  const key = METRIC_KEYS[metric];
  if (!key) return jsonResponse({ error: `Unknown metric: ${metric}` }, 400);

  const cutoff = Date.now() - windowDays * 86400 * 1000;
  const members = await redisCommand(env, 'ZRANGEBYSCORE', key, cutoff, '+inf', 'WITHSCORES');

  const points = [];
  for (let i = 0; i < (members || []).length; i += 2) {
    const member = members[i];
    const score = parseInt(members[i + 1]);
    const parts = member.split(':');
    const runId = parseInt(parts[0]);
    const value = parseFloat(parts.slice(1).join(':'));
    points.push({ ts: new Date(score).toISOString(), value, run_id: runId });
  }

  return jsonResponse(points);
}

async function handleRates(url, env) {
  const metric = url.searchParams.get('metric') || 'heal_rate';
  const windowDays = parseInt(url.searchParams.get('window') || '7');

  if (metric === 'heal_rate') {
    const cutoff = Date.now() - windowDays * 86400 * 1000;
    const events = await redisCommand(env, 'ZRANGEBYSCORE', 'heal:events:7d', cutoff, '+inf');

    const breakdown = {};
    let total = 0;
    let succeeded = 0;
    for (const member of (events || [])) {
      const parts = member.split(':');
      const cls = parts[1];
      const result = parts[2];
      if (!breakdown[cls]) breakdown[cls] = { total: 0, succeeded: 0, rate: 0 };
      breakdown[cls].total++;
      total++;
      if (result === 'success') {
        breakdown[cls].succeeded++;
        succeeded++;
      }
    }
    for (const cls of Object.keys(breakdown)) {
      breakdown[cls].rate = breakdown[cls].total > 0
        ? Math.round(breakdown[cls].succeeded / breakdown[cls].total * 1000) / 1000
        : 0;
    }

    return jsonResponse({
      metric: 'heal_rate',
      window_days: windowDays,
      total,
      succeeded,
      rate: total > 0 ? Math.round(succeeded / total * 1000) / 1000 : 0,
      breakdown,
    });
  }

  return jsonResponse({ error: `Rates not implemented for: ${metric}` }, 400);
}

async function redisPipeline(env, commands) {
  const resp = await fetch(`${env.UPSTASH_REDIS_URL}/pipeline`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${env.UPSTASH_REDIS_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(commands),
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Redis pipeline error ${resp.status}: ${text}`);
  }
  return resp.json();
}

async function redisCommand(env, ...args) {
  const resp = await fetch(
    `${env.UPSTASH_REDIS_URL}/${args.map(encodeURIComponent).join('/')}`,
    { headers: { 'Authorization': `Bearer ${env.UPSTASH_REDIS_TOKEN}` } }
  );
  if (!resp.ok) throw new Error(`Redis error: ${resp.status}`);
  const data = await resp.json();
  return data.result;
}

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...corsHeaders(), 'content-type': 'application/json' },
  });
}

function corsHeaders() {
  return {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'GET, POST, OPTIONS',
    'access-control-allow-headers': 'Content-Type, Authorization',
  };
}
```

- [ ] **Step 4: Create wrangler.toml**

Create `scripts/backends/counter/upstash/worker/wrangler.toml`:

```toml
name = "overunity-counter"
main = "src/index.js"
compatibility_date = "2024-01-01"

[vars]
UPSTASH_REDIS_URL = "https://YOUR-REDIS.upstash.io"
# Secrets (set via wrangler secret put):
#   UPSTASH_REDIS_TOKEN — Upstash REST API token
#   WRITE_TOKEN         — overunity counter write auth token
```

- [ ] **Step 5: Create package.json**

Create `scripts/backends/counter/upstash/worker/package.json`:

```json
{
  "name": "overunity-counter-worker",
  "version": "1.0.0",
  "private": true,
  "scripts": {
    "deploy": "wrangler deploy"
  },
  "devDependencies": {
    "wrangler": "^3.0.0"
  }
}
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'counter.*upstash'`
Expected: all PASS

- [ ] **Step 7: Verify full test suite**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures

- [ ] **Step 8: Commit**

```bash
git add scripts/backends/counter/upstash/
git commit -m "feat(counter): Upstash Redis Worker — full metrics suite Refs #22"
```

### Task 4: Upstash shell backend

**Files:**
- Create: `scripts/backends/counter/upstash/backend.sh`
- Test: `tests/test-ci-scripts.py` (new tests)

**Interfaces:**
- Consumes: Upstash Worker routes from Task 3
- Produces: shell functions matching INTERFACE.md from Task 2

- [ ] **Step 1: Write failing tests**

Add to `tests/test-ci-scripts.py`:

```python
COUNTER_UPSTASH = os.path.join(REPO_ROOT, 'scripts', 'backends', 'counter', 'upstash', 'backend.sh')

@test('counter: upstash backend sources without error')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_UPSTASH}'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'source failed: {result.stderr}'

@test('counter: upstash record_build gracefully fails without URL')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_UPSTASH} && counter_record_build "{{}}"'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
    )
    assert result.returncode == 0

@test('counter: upstash query_sparkline returns empty without URL')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_UPSTASH} && counter_query_sparkline build_duration 7'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []

@test('counter: upstash backend.sh endpoints match Worker routes')
def _():
    with open(COUNTER_UPSTASH) as f:
        content = f.read()
    assert '/counter/build' in content, 'backend.sh missing /counter/build endpoint'
    assert '/counter/heal' in content, 'backend.sh missing /counter/heal endpoint'
    assert '/counter/tests' in content, 'backend.sh missing /counter/tests endpoint'
    assert '/counter/sparkline' in content, 'backend.sh missing /counter/sparkline endpoint'
    assert '/counter/rates' in content, 'backend.sh missing /counter/rates endpoint'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep 'counter.*upstash.*backend'`
Expected: FAIL

- [ ] **Step 3: Create upstash backend.sh**

Create `scripts/backends/counter/upstash/backend.sh`:

```bash
#!/usr/bin/env bash
# Upstash counter backend — curls the counter Worker.
#
# Required env:
#   OVERUNITY_COUNTER_URL   — Worker URL (e.g. https://counter.myorg.workers.dev)
#   OVERUNITY_COUNTER_TOKEN — write auth token

counter_record_build() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X POST "${url}/counter/build" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile" > /dev/null || true
  rm -f "$tmpfile"
}

counter_record_heal() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X POST "${url}/counter/heal" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile" > /dev/null || true
  rm -f "$tmpfile"
}

counter_record_tests() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X POST "${url}/counter/tests" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile" > /dev/null || true
  rm -f "$tmpfile"
}

counter_query_sparkline() {
  local metric="$1" window="${2:-7}"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/counter/sparkline?metric=${metric}&window=${window}" 2>/dev/null || echo '[]'
}

counter_query_rates() {
  local metric="$1" window="${2:-7}"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then echo '{}'; return; fi
  curl -sf "${url}/counter/rates?metric=${metric}&window=${window}" 2>/dev/null || echo '{}'
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep 'counter.*upstash'`
Expected: all PASS

- [ ] **Step 5: Verify full test suite**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures

- [ ] **Step 6: Commit**

```bash
git add scripts/backends/counter/upstash/backend.sh tests/test-ci-scripts.py
git commit -m "feat(counter): Upstash shell backend — all 5 interface functions Refs #22"
```

---

## References

- [2026-12-01-write-budget-design.md] — design spec this plan implements
- [scripts/backends/dashboard/cloudflare/worker/src/index.js:83-113] — current write-time merge
- [scripts/backends/storage/turso/backend.sh] — shell backend pattern to follow
- [scripts/backends/storage/none/backend.sh] — none backend pattern
- [scripts/backends/turso/worker/src/index.js] — Worker pattern (auth, routes, response helpers)
- [scripts/read-config.py:55-87] — config parsing pattern
- [.github/workflows/reactor.yml:145-154] — output declaration pattern
- [.github/workflows/reactor.yml:1235-1248] — flush step pattern
- [tests/test-ci-scripts.py:2229-2318] — backend test patterns
- [GitHub #22] — write budget management issue
- [GitHub #21] — Turso backend (dependency, completed)
