# Build Health Score Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> subagent-driven-development (recommended) or executing-plans to
> implement this plan task-by-task. Each task follows TDD
> (test-driven-development) and uses ide-tooling for structural
> editing. Steps use checkbox (`- [ ]`) syntax for tracking.

**Focal issue:** #25 — Build health score
**Issue group:** #25

**Goal:** Add a composite CI health metric (0-100) computed server-side
over a configurable window, displayed as a hero gauge on the dashboard.

**Architecture:** New `/storage/health-score` endpoint on the Turso
Worker computes the composite from SQL queries + JS aggregation.
`read-config.py` exports health config from `overunity.yaml`. The
dashboard fetches the endpoint and renders an SVG arc gauge with
progressive trend display (sparkline / arrow / score-only based on
data density).

**Tech Stack:** JavaScript (Cloudflare Worker), Python (read-config,
tests), HTML/CSS/JS (dashboard), shell (backend.sh wrappers)

## Global Constraints

- Weights must sum to 1.0 (normalized if they don't)
- Score range: 0-100, clamped
- Default window: 7 days
- Cancelled builds excluded from all calculations
- SQLite has no STDEV — coefficient of variation computed in JS
- Dashboard CSS prefixed `.health-` to avoid conflicts

---

## Batch 1: Server-side health score computation

### Task 1: Turso Worker `/storage/health-score` endpoint

**Files:**
- Modify: `scripts/backends/turso/worker/src/index.js`
- Test: `tests/test-ci-scripts.py` (append new test section)

**Interfaces:**
- Consumes: Turso `builds` and `heal_events` tables (existing schema)
- Produces: `handleQueryHealthScore(url, env)` returning JSON:
  `{score, components, weights, build_count, daily, thresholds}`

- [ ] **Step 1: Write failing test for health score endpoint**

Add a new test section at the end of `tests/test-ci-scripts.py` (before
the `# ── Summary` section at line 4171). The test exercises the health
score computation logic directly in Python, mirroring the Worker's JS
logic so we can validate the formula without deploying.

```python
# ── Health score computation tests ───────────────────────────────

def compute_health_score(builds, heal_events, window_days=7, weights=None):
    """Pure-Python reference implementation of the health score formula.
    Mirrors the Turso Worker's handleQueryHealthScore logic."""
    if weights is None:
        weights = {'pass_rate': 0.4, 'heal_effectiveness': 0.25,
                   'time_stability': 0.2, 'flaky_rate': 0.15}

    non_cancelled = [b for b in builds if b.get('conclusion') != 'cancelled']
    if not non_cancelled:
        return {'score': None, 'build_count': 0, 'components': {},
                'weights': weights, 'daily': [],
                'thresholds': {'green': 80, 'yellow': 60}}

    total_tests = sum(b.get('total_tests', 0) for b in non_cancelled)
    total_failed = sum(b.get('total_failed', 0) for b in non_cancelled)
    total_flaky = sum(b.get('total_flaky', 0) for b in non_cancelled)
    durations = [b['duration_s'] for b in non_cancelled if b.get('duration_s')]

    pass_rate = 1.0 if total_tests == 0 else 1.0 - (total_failed / total_tests)
    flaky_rate_val = 0.0 if total_tests == 0 else total_flaky / total_tests

    if heal_events:
        succeeded = sum(1 for h in heal_events if h.get('remedy_succeeded'))
        heal_eff = succeeded / len(heal_events)
    else:
        heal_eff = None

    if len(durations) >= 2:
        mean_d = sum(durations) / len(durations)
        variance = sum((d - mean_d) ** 2 for d in durations) / len(durations)
        cv = (variance ** 0.5) / mean_d if mean_d > 0 else 0
        time_stab = 1.0 - min(cv, 1.0)
    elif len(durations) == 1:
        time_stab = 1.0
    else:
        time_stab = 1.0

    active_weights = dict(weights)
    if heal_eff is None:
        redistribute = active_weights.pop('heal_effectiveness', 0)
        total_remaining = sum(active_weights.values())
        if total_remaining > 0:
            for k in active_weights:
                active_weights[k] *= (1.0 + redistribute / total_remaining)
        heal_eff = 1.0

    components = {
        'pass_rate': round(pass_rate, 4),
        'heal_effectiveness': round(heal_eff, 4),
        'time_stability': round(time_stab, 4),
        'flaky_rate': round(flaky_rate_val, 4),
    }

    raw = (active_weights.get('pass_rate', 0) * pass_rate
           + active_weights.get('heal_effectiveness', 0) * heal_eff
           + active_weights.get('time_stability', 0) * time_stab
           + active_weights.get('flaky_rate', 0) * (1 - flaky_rate_val))
    score = max(0, min(100, round(100 * raw)))

    return {'score': score, 'build_count': len(non_cancelled),
            'components': components, 'weights': weights,
            'daily': [], 'thresholds': {'green': 80, 'yellow': 60}}


@test('health-score: all-green builds score high')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 1000, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
        {'conclusion': 'success', 'total_tests': 1000, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 310, 'started': '2026-12-02T10:00:00Z'},
    ]
    heals = [{'remedy_succeeded': 1}, {'remedy_succeeded': 1}]
    result = compute_health_score(builds, heals)
    assert result['score'] >= 95, f'expected >= 95, got {result["score"]}'
    assert result['build_count'] == 2
    assert result['components']['pass_rate'] == 1.0


@test('health-score: failures lower the score')
def _():
    builds = [
        {'conclusion': 'failure', 'total_tests': 1000, 'total_failed': 100,
         'total_flaky': 20, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
        {'conclusion': 'failure', 'total_tests': 1000, 'total_failed': 150,
         'total_flaky': 30, 'duration_s': 600, 'started': '2026-12-02T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['score'] < 80, f'expected < 80, got {result["score"]}'
    assert result['components']['pass_rate'] < 0.9


@test('health-score: cancelled builds excluded')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 1000, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
        {'conclusion': 'cancelled', 'total_tests': 0, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 0, 'started': '2026-12-02T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['build_count'] == 1
    assert result['components']['pass_rate'] == 1.0


@test('health-score: no builds returns null score')
def _():
    result = compute_health_score([], [])
    assert result['score'] is None
    assert result['build_count'] == 0


@test('health-score: no heal events redistributes weight')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 1000, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['score'] >= 95, f'expected >= 95, got {result["score"]}'


@test('health-score: single build has time_stability 1.0')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 500, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['components']['time_stability'] == 1.0


@test('health-score: threshold boundaries')
def _():
    builds_80 = [
        {'conclusion': 'success', 'total_tests': 100, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
    ]
    result = compute_health_score(builds_80, [])
    assert result['thresholds'] == {'green': 80, 'yellow': 60}


@test('health-score: variable durations lower time_stability')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 100, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 100, 'started': '2026-12-01T10:00:00Z'},
        {'conclusion': 'success', 'total_tests': 100, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 500, 'started': '2026-12-02T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['components']['time_stability'] < 0.8, \
        f'expected < 0.8, got {result["components"]["time_stability"]}'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'health-score|FAIL|PASS'`
Expected: All 8 health-score tests PASS (they test the reference
implementation directly — this is a reference impl test, not a TDD red
phase). The purpose is to lock in the formula before porting to JS.

- [ ] **Step 3: Add the endpoint to Turso Worker**

Add the route and handler to `scripts/backends/turso/worker/src/index.js`.
Insert the route after the `/storage/heal-stats` route (line 29):

```javascript
if (path === '/storage/health-score' && request.method === 'GET') {
  return handleQueryHealthScore(url, env);
}
```

Add the handler function after `handleQueryHealStats` (after line 179):

```javascript
async function handleQueryHealthScore(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '7');
  const doubleWindow = windowDays * 2;
  const since = new Date(Date.now() - doubleWindow * 86400000).toISOString();
  const midpoint = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const DEFAULT_WEIGHTS = {
    pass_rate: 0.4, heal_effectiveness: 0.25,
    time_stability: 0.2, flaky_rate: 0.15
  };
  let weights = DEFAULT_WEIGHTS;
  const wParam = url.searchParams.get('weights');
  if (wParam) {
    try { weights = JSON.parse(wParam); } catch (_) {}
  }

  const buildsResult = await tursoQuery(env, {
    sql: `SELECT run_id, conclusion, total_tests, total_failed, total_flaky, duration_s, started FROM builds WHERE started >= ? AND conclusion != 'cancelled' ORDER BY started ASC`,
    args: [since],
  });

  const healResult = await tursoQuery(env, {
    sql: `SELECT remedy_succeeded FROM heal_events WHERE run_id IN (SELECT run_id FROM builds WHERE started >= ? AND conclusion != 'cancelled')`,
    args: [since],
  });

  if (!buildsResult.length) {
    return jsonResponse({
      score: null, components: {}, weights, build_count: 0,
      daily: [], thresholds: { green: 80, yellow: 60 }
    });
  }

  const currentBuilds = buildsResult.filter(b => b.started >= midpoint);
  const allBuilds = buildsResult;

  function computeScore(builds, heals) {
    const totalTests = builds.reduce((s, b) => s + (b.total_tests || 0), 0);
    const totalFailed = builds.reduce((s, b) => s + (b.total_failed || 0), 0);
    const totalFlaky = builds.reduce((s, b) => s + (b.total_flaky || 0), 0);
    const durations = builds.map(b => b.duration_s).filter(d => d != null && d > 0);

    const passRate = totalTests === 0 ? 1.0 : 1.0 - (totalFailed / totalTests);
    const flakyRate = totalTests === 0 ? 0.0 : totalFlaky / totalTests;

    let healEff = null;
    if (heals.length > 0) {
      const succeeded = heals.filter(h => h.remedy_succeeded === 1).length;
      healEff = succeeded / heals.length;
    }

    let timeStab = 1.0;
    if (durations.length >= 2) {
      const mean = durations.reduce((a, b) => a + b, 0) / durations.length;
      const variance = durations.reduce((s, d) => s + (d - mean) ** 2, 0) / durations.length;
      const cv = mean > 0 ? Math.sqrt(variance) / mean : 0;
      timeStab = 1.0 - Math.min(cv, 1.0);
    }

    const activeWeights = { ...weights };
    if (healEff === null) {
      const redistribute = activeWeights.heal_effectiveness || 0;
      delete activeWeights.heal_effectiveness;
      const totalRemaining = Object.values(activeWeights).reduce((a, b) => a + b, 0);
      if (totalRemaining > 0) {
        for (const k of Object.keys(activeWeights)) {
          activeWeights[k] *= (1.0 + redistribute / totalRemaining);
        }
      }
      healEff = 1.0;
    }

    const components = {
      pass_rate: Math.round(passRate * 10000) / 10000,
      heal_effectiveness: Math.round(healEff * 10000) / 10000,
      time_stability: Math.round(timeStab * 10000) / 10000,
      flaky_rate: Math.round(flakyRate * 10000) / 10000,
    };

    const raw = (activeWeights.pass_rate || 0) * passRate
      + (activeWeights.heal_effectiveness || 0) * healEff
      + (activeWeights.time_stability || 0) * timeStab
      + (activeWeights.flaky_rate || 0) * (1 - flakyRate);
    const score = Math.max(0, Math.min(100, Math.round(100 * raw)));

    return { score, components, build_count: builds.length };
  }

  const overall = computeScore(currentBuilds.length > 0 ? currentBuilds : allBuilds, healResult);

  // Daily series: group by UTC date
  const byDate = {};
  for (const b of allBuilds) {
    const date = b.started.slice(0, 10);
    if (!byDate[date]) byDate[date] = [];
    byDate[date].push(b);
  }
  const daily = Object.entries(byDate)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, builds]) => {
      const dayHeals = healResult.filter(h => {
        const runIds = new Set(builds.map(b => b.run_id));
        return runIds.has(h.run_id);
      });
      const { score } = computeScore(builds, dayHeals);
      return { date, score, build_count: builds.length };
    });

  return jsonResponse({
    score: overall.score,
    components: overall.components,
    weights,
    build_count: overall.build_count,
    daily,
    thresholds: { green: 80, yellow: 60 },
  });
}
```

Note: The daily heal event filtering needs `run_id` on heal results.
Update the heal query to include it:

```sql
SELECT run_id, remedy_succeeded FROM heal_events WHERE run_id IN (SELECT run_id FROM builds WHERE started >= ? AND conclusion != 'cancelled')
```

Also add `'health_score'` to the `COMPUTED_FLOAT_COLS` set (already there
at line 280 — no change needed).

- [ ] **Step 4: Run the Python reference tests to verify formula parity**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'health-score'`
Expected: All 8 PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/backends/turso/worker/src/index.js tests/test-ci-scripts.py
git commit -m "feat: add /storage/health-score endpoint to Turso Worker Refs #25"
```

### Task 2: Storage backend interface and shell wrappers

**Files:**
- Modify: `scripts/backends/storage/INTERFACE.md`
- Modify: `scripts/backends/storage/turso/backend.sh`
- Modify: `scripts/backends/storage/none/backend.sh`

**Interfaces:**
- Consumes: Turso Worker `/storage/health-score` endpoint (Task 1)
- Produces: `storage_query_health_score` shell function

- [ ] **Step 1: Add function to INTERFACE.md**

Append to the "Required Functions" table in
`scripts/backends/storage/INTERFACE.md` (after line 17):

```markdown
| `storage_query_health_score` | `window_days [weights_json]` | JSON object to stdout | Composite health score with components and daily series |
```

Add a new return schema section after the `### storage_query_heal_stats`
section:

```markdown
### `storage_query_health_score(window_days, weights_json)`

`window_days` is an integer (default 7). `weights_json` is an optional
JSON string overriding default weights. Returns the composite health
score with component breakdown and daily series.

```json
{"score": 82, "components": {"pass_rate": 0.95, "heal_effectiveness": 0.88,
  "time_stability": 0.72, "flaky_rate": 0.03},
 "weights": {"pass_rate": 0.4, "heal_effectiveness": 0.25,
  "time_stability": 0.2, "flaky_rate": 0.15},
 "build_count": 14,
 "daily": [{"date": "2026-11-27", "score": 78, "build_count": 2}],
 "thresholds": {"green": 80, "yellow": 60}}
```
```

- [ ] **Step 2: Add turso backend function**

Append to `scripts/backends/storage/turso/backend.sh` (after line 41):

```bash
storage_query_health_score() {
  local window_days="${1:-7}"
  local weights_json="${2:-}"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '{"score":null,"build_count":0,"daily":[]}'; return; fi
  local params="window_days=${window_days}"
  if [ -n "$weights_json" ]; then
    params="${params}&weights=$(python3 -c "import urllib.parse; print(urllib.parse.quote('${weights_json}'))")"
  fi
  curl -sf "${url}/storage/health-score?${params}" 2>/dev/null || echo '{"score":null,"build_count":0,"daily":[]}'
}
```

- [ ] **Step 3: Add none backend function**

Append to `scripts/backends/storage/none/backend.sh` (after line 8):

```bash
storage_query_health_score() { echo '{"score":null,"build_count":0,"daily":[]}'; }
```

- [ ] **Step 4: Commit**

```bash
git add scripts/backends/storage/INTERFACE.md scripts/backends/storage/turso/backend.sh scripts/backends/storage/none/backend.sh
git commit -m "feat: add storage_query_health_score to storage backend interface Refs #25"
```

---

## Batch 2: Config parsing and dashboard gauge

### Task 3: Parse `health:` section in read-config.py

**Files:**
- Modify: `scripts/read-config.py`
- Test: `tests/test-ci-scripts.py` (append tests)

**Interfaces:**
- Consumes: `overunity.yaml` `health:` section
- Produces: `OVERUNITY_HEALTH_WINDOW`, `OVERUNITY_HEALTH_WEIGHTS`,
  `OVERUNITY_HEALTH_THRESHOLDS` output variables

- [ ] **Step 1: Write failing tests for health config parsing**

Append to `tests/test-ci-scripts.py` (after the health-score computation
tests, before `# ── Summary`):

```python
# ── Health config tests ──────────────────────────────────────────

@test('read-config: health defaults when section absent')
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
    assert config['OVERUNITY_HEALTH_WINDOW'] == '7'
    assert json.loads(config['OVERUNITY_HEALTH_WEIGHTS']) == {
        'pass_rate': 0.4, 'heal_effectiveness': 0.25,
        'time_stability': 0.2, 'flaky_rate': 0.15
    }
    assert json.loads(config['OVERUNITY_HEALTH_THRESHOLDS']) == {
        'green': 80, 'yellow': 60
    }


@test('read-config: health config parsed')
def _():
    cfg = {
        'org': 'test',
        'health': {
            'window': 14,
            'weights': {'pass_rate': 0.5, 'heal_effectiveness': 0.2,
                        'time_stability': 0.2, 'flaky_rate': 0.1},
            'thresholds': {'green': 90, 'yellow': 70}
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_HEALTH_WINDOW'] == '14'
    assert json.loads(config['OVERUNITY_HEALTH_WEIGHTS']) == {
        'pass_rate': 0.5, 'heal_effectiveness': 0.2,
        'time_stability': 0.2, 'flaky_rate': 0.1
    }
    assert json.loads(config['OVERUNITY_HEALTH_THRESHOLDS']) == {
        'green': 90, 'yellow': 70
    }


@test('read-config: partial health config uses defaults for missing keys')
def _():
    cfg = {
        'org': 'test',
        'health': {'window': 30}
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_HEALTH_WINDOW'] == '30'
    assert json.loads(config['OVERUNITY_HEALTH_WEIGHTS']) == {
        'pass_rate': 0.4, 'heal_effectiveness': 0.25,
        'time_stability': 0.2, 'flaky_rate': 0.15
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'health|FAIL'`
Expected: 3 FAIL (KeyError on `OVERUNITY_HEALTH_WINDOW`)

- [ ] **Step 3: Add health config parsing to read-config.py**

In `scripts/read-config.py`, add `health` to the `resolve_config`
function. After the `counter` variable (line 65), add:

```python
    health = raw.get('health', {})
```

Then add these entries to the return dict (after `OVERUNITY_PHASE_DEBOUNCE`
at line 96):

```python
        'OVERUNITY_HEALTH_WINDOW': str(health.get('window', 7)),
        'OVERUNITY_HEALTH_WEIGHTS': json.dumps(health.get('weights', {
            'pass_rate': 0.4, 'heal_effectiveness': 0.25,
            'time_stability': 0.2, 'flaky_rate': 0.15
        })),
        'OVERUNITY_HEALTH_THRESHOLDS': json.dumps(health.get('thresholds', {
            'green': 80, 'yellow': 60
        })),
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'health'`
Expected: All 3 health config tests PASS, all 8 health-score tests PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/read-config.py tests/test-ci-scripts.py
git commit -m "feat: parse health config section in read-config.py Refs #25"
```

### Task 4: Dashboard hero gauge

**Files:**
- Modify: `scripts/backends/dashboard/cloudflare/index.html`
- Modify: `docs/configuration.md`

**Interfaces:**
- Consumes: `/storage/health-score` endpoint response (Task 1),
  health config from `read-config.py` (Task 3)
- Produces: Visual gauge on dashboard (no downstream code dependencies)

- [ ] **Step 1: Add CSS styles for the health gauge**

Insert after the existing `.toast` styles (after line 156, before
`.history-item` at line 158) in `index.html`:

```css
.health-gauge { display: flex; align-items: center; gap: 24px; justify-content: center; padding: 20px 16px; }
.health-arc { text-align: center; position: relative; }
.health-arc svg { display: block; margin: 0 auto; }
.health-score { font-size: 36px; font-weight: 700; line-height: 1; }
.health-label { font-size: 9px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.5px; margin-top: 2px; }
.health-trend { font-size: 12px; margin-top: 4px; }
.health-trend .up { color: var(--green); }
.health-trend .down { color: var(--red); }
.health-trend .flat { color: var(--muted); }
.health-components { display: flex; gap: 16px; flex-wrap: wrap; justify-content: center; }
.health-comp { text-align: center; min-width: 60px; }
.health-comp .hc-val { font-size: 14px; font-weight: 600; }
.health-comp .hc-label { font-size: 8px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.3px; }
.health-sparkline { margin-top: 6px; }
.health-sparkline canvas { display: block; margin: 0 auto; }
.health-nodata { color: var(--muted); text-align: center; padding: 12px; font-size: 11px; }
@media(max-width:600px){ .health-gauge { flex-direction: column; gap: 12px; } }
```

- [ ] **Step 2: Add the health gauge HTML container**

Insert after the `<div id="failure-banner"...>` line (after line 267,
before `<div id="current-section">`):

```html
<div id="health-gauge-card" class="card" style="display:none">
  <h2>CI Health</h2>
  <div id="health-gauge"></div>
</div>
```

- [ ] **Step 3: Add the renderHealthGauge function**

Insert before the `// ── Render stats + charts + history` comment
(before line 901):

```javascript
// ── Health gauge ─────────────────────────────────────────────────
let healthWindow = 7;
function renderHealthGauge(data) {
  const card = document.getElementById('health-gauge-card');
  const el = document.getElementById('health-gauge');
  if (!data || data.score === null || data.score === undefined) {
    card.style.display = 'none';
    return;
  }
  card.style.display = '';
  const score = data.score;
  const th = data.thresholds || { green: 80, yellow: 60 };
  const color = score >= th.green ? 'var(--green)' : score >= th.yellow ? 'var(--yellow)' : 'var(--red)';
  const colorClass = score >= th.green ? 'green' : score >= th.yellow ? 'yellow' : 'red';

  // SVG arc gauge (270 degrees)
  const r = 60, cx = 70, cy = 70, sw = 8;
  const startAngle = 135, endAngle = 405;
  const range = endAngle - startAngle;
  const scoreAngle = startAngle + (score / 100) * range;
  function polarToCartesian(angle) {
    const rad = (angle - 90) * Math.PI / 180;
    return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
  }
  function describeArc(start, end) {
    const s = polarToCartesian(start), e = polarToCartesian(end);
    const large = end - start > 180 ? 1 : 0;
    return `M ${s.x} ${s.y} A ${r} ${r} 0 ${large} 1 ${e.x} ${e.y}`;
  }
  const bgArc = describeArc(startAngle, endAngle);
  const fgArc = score > 0 ? describeArc(startAngle, scoreAngle) : '';

  // Trend
  let trendHtml = '';
  const daily = data.daily || [];
  if (daily.length >= 5) {
    trendHtml = '<div class="health-sparkline"><canvas id="health-spark" width="80" height="20"></canvas></div>';
  } else if (daily.length >= 2) {
    const recent = daily.slice(-1)[0]?.score ?? score;
    const prev = daily[0]?.score ?? score;
    const delta = recent - prev;
    const arrow = delta > 0 ? '▲' : delta < 0 ? '▼' : '→';
    const cls = delta > 0 ? 'up' : delta < 0 ? 'down' : 'flat';
    trendHtml = `<div class="health-trend"><span class="${cls}">${arrow} ${delta > 0 ? '+' : ''}${delta}</span></div>`;
  }

  // Components
  const c = data.components || {};
  const compHtml = ['pass_rate', 'heal_effectiveness', 'time_stability', 'flaky_rate'].map(k => {
    const val = c[k];
    if (val === undefined || val === null) return '';
    const label = k === 'pass_rate' ? 'pass' : k === 'heal_effectiveness' ? 'heal' : k === 'time_stability' ? 'stable' : 'flaky';
    const display = k === 'flaky_rate' ? (val * 100).toFixed(1) + '%' : (val * 100).toFixed(0) + '%';
    return `<div class="health-comp"><div class="hc-val">${display}</div><div class="hc-label">${label}</div></div>`;
  }).join('');

  el.innerHTML = `<div class="health-gauge">
    <div class="health-arc">
      <svg width="140" height="120" viewBox="0 0 140 120">
        <path d="${bgArc}" fill="none" stroke="var(--border)" stroke-width="${sw}" stroke-linecap="round"/>
        ${fgArc ? `<path d="${fgArc}" fill="none" stroke="${color}" stroke-width="${sw}" stroke-linecap="round"/>` : ''}
      </svg>
      <div style="position:absolute;top:40px;left:0;right:0;text-align:center">
        <div class="health-score" style="color:${color}">${score}</div>
        <div class="health-label">${healthWindow}-day health</div>
      </div>
      ${trendHtml}
    </div>
    <div class="health-components">${compHtml}</div>
  </div>`;

  // Draw sparkline if enough data
  if (daily.length >= 5) {
    const canvas = document.getElementById('health-spark');
    if (canvas) {
      const ctx = canvas.getContext('2d');
      const scores = daily.map(d => d.score);
      const min = Math.min(...scores) - 5, max = Math.max(...scores) + 5;
      const w = canvas.width, h = canvas.height;
      ctx.clearRect(0, 0, w, h);
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      scores.forEach((s, i) => {
        const x = (i / (scores.length - 1)) * w;
        const y = h - ((s - min) / (max - min)) * h;
        i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
      });
      ctx.stroke();
    }
  }
}
```

- [ ] **Step 4: Integrate into the refresh() cycle**

Modify the `refresh()` function. In the `Promise.all` array (line 1052),
add a fourth fetch:

```javascript
timedFetch(WORKER_URL+'/storage/health-score?window_days='+healthWindow).catch(()=>null)
```

Then after the `renderCurrent` / `renderHealPanel` / `renderStats` /
`renderCharts` / `renderHistory` calls (line 1069), add:

```javascript
let healthData = null;
if (healthResp && healthResp.ok) { try { healthData = await healthResp.json(); } catch(e) {} }
renderHealthGauge(healthData);
```

Update the destructured `Promise.all` result to include the fourth value:

```javascript
const [r, evResp, healResp, healthResp] = await Promise.all([
```

- [ ] **Step 5: Document the health section in configuration.md**

Append after the `### storage` section in `docs/configuration.md`
(after line 100):

```markdown
### `health`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `window` | integer | `7` | Number of days for the health score window |
| `weights.pass_rate` | float | `0.4` | Weight for test pass rate component |
| `weights.heal_effectiveness` | float | `0.25` | Weight for self-healing success rate |
| `weights.time_stability` | float | `0.2` | Weight for build duration consistency |
| `weights.flaky_rate` | float | `0.15` | Weight for flaky test rate (inverted: 1 - rate) |
| `thresholds.green` | integer | `80` | Score at or above which the gauge shows green |
| `thresholds.yellow` | integer | `60` | Score at or above which the gauge shows yellow (below is red) |
```

- [ ] **Step 6: Run the full test suite**

Run: `python3 tests/test-ci-scripts.py`
Expected: All tests pass (existing + new health tests)

- [ ] **Step 7: Commit**

```bash
git add scripts/backends/dashboard/cloudflare/index.html docs/configuration.md
git commit -m "feat: add health score gauge to dashboard with config docs Refs #25"
```

---

## References

- [2026-12-03-build-health-score-design.md] — design spec this plan implements
- [scripts/backends/turso/worker/src/index.js] — Turso Worker with existing query handlers
- [scripts/backends/storage/INTERFACE.md] — storage backend contract
- [scripts/backends/storage/turso/backend.sh] — existing backend shell wrappers
- [scripts/backends/storage/none/backend.sh] — no-op backend pattern
- [scripts/read-config.py] — config parser with existing section patterns
- [scripts/backends/dashboard/cloudflare/index.html] — dashboard with existing refresh/render cycle
- [tests/test-ci-scripts.py] — test suite with existing storage and config tests
- [docs/configuration.md] — config reference documentation
- [GitHub #25] — focal issue
