# Federated Dashboard Views Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> subagent-driven-development (recommended) or executing-plans to
> implement this plan task-by-task. Each task follows TDD
> (test-driven-development) and uses ide-tooling for structural
> editing. Steps use checkbox (`- [ ]`) syntax for tracking.

**Focal issue:** #101 — Federated dashboard views: topology-agnostic, multi-org aggregation
**Issue group:** #101

**Goal:** Enable the overunity dashboard to aggregate build data from
multiple Worker deployments across orgs, with comparative analytics.

**Architecture:** The pages dashboard reads a `dashboard-sources.json`
config file listing N Worker URLs. It fetches `/org/{org}/summary` from
each, renders all topologies in a flat grid with source filter pills,
and provides comparative charts. Each Worker stores its pipeline
topology via a new `/topology` endpoint, making it self-describing for
remote drill-down.

**Tech Stack:** JavaScript (Cloudflare Worker), Python (init-dashboard.py),
HTML/CSS/JS (dashboard frontend), Python (tests)

## Global Constraints

- Zero new infrastructure — browser fetches directly from existing Workers
- Backward compatible — absent `dashboard-sources.json` falls back to single-source behavior
- Free-tier safe — no additional KV writes beyond one `topology` key per init
- Builds on #95 (multi-topology dashboard) — reuse existing org landing page, topology cards, hash navigation

---

## Batch 1: Worker /topology endpoint

### Task 1: Store and serve pipeline topology in Worker

**Files:**
- Modify: `scripts/init-dashboard.py:270-292` (add topology_yaml to init payload)
- Modify: `scripts/backends/dashboard/cloudflare/worker/src/index.js:122-178` (add GET /topology handler, store on init)
- Modify: `tests/test-ci-scripts.py` (add topology tests)

**Interfaces:**
- Consumes: `load_pipeline(pipeline_path)` from init-dashboard.py (returns parsed YAML dict)
- Produces: Worker GET `/topology` and `/t/{tid}/topology` returning raw pipeline YAML text; `init-dashboard.py --pipeline` now includes `topology_yaml` key in JSON output

- [ ] **Step 1: Write failing test — init payload includes topology_yaml**

Add after the existing init-dashboard tests (~line 1143):

```python
@test('init-dashboard: topology_yaml included in output')
def _():
    """init-dashboard.py should include raw pipeline.yaml content in output."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        f.write('levels:\n- id: L1\n  stacks:\n  - [platform]\n')
        pipeline_path = f.name
    try:
        result = subprocess.run(
            [sys.executable, INIT_SCRIPT,
             '--run-id', '999', '--run-url', 'https://x', '--commit', 'abc',
             '--pipeline', pipeline_path],
            capture_output=True, text=True)
        data = json.loads(result.stdout)
        assert 'topology_yaml' in data, 'output should include topology_yaml key'
        assert 'levels:' in data['topology_yaml'], 'topology_yaml should contain raw YAML'
        assert 'L1' in data['topology_yaml'], 'topology_yaml should contain level ID'
    finally:
        os.unlink(pipeline_path)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -A2 'topology_yaml included'`
Expected: FAIL — `topology_yaml` key not in output

- [ ] **Step 3: Implement — add topology_yaml to init payload**

In `scripts/init-dashboard.py`, after `pipeline = load_pipeline(args.pipeline)` (line 216), read the raw YAML text and include it in the output:

```python
# Read raw pipeline YAML for topology endpoint
with open(args.pipeline) as f:
    topology_yaml = f.read()
```

Then in the `data` dict (line 270), add after `'_archives'`:

```python
    'topology_yaml': topology_yaml,
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -A2 'topology_yaml included'`
Expected: PASS

- [ ] **Step 5: Write failing test — Worker stores topology on init**

Add a new test section for the Worker topology endpoint. Since the Worker
is a Cloudflare Worker (JS), test it via the init payload structure — the
Worker test is a contract test verifying the JSON shape. Add after the
init-dashboard tests:

```python
@test('init-dashboard: topology_yaml is raw string not parsed object')
def _():
    """topology_yaml should be a raw YAML string, not a parsed dict."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml_content = 'levels:\n- id: L1\n  stacks:\n  - [platform]\n- id: L2\n  stacks:\n  - [engine]\n'
        f.write(yaml_content)
        pipeline_path = f.name
    try:
        result = subprocess.run(
            [sys.executable, INIT_SCRIPT,
             '--run-id', '999', '--run-url', 'https://x', '--commit', 'abc',
             '--pipeline', pipeline_path],
            capture_output=True, text=True)
        data = json.loads(result.stdout)
        assert isinstance(data['topology_yaml'], str), 'topology_yaml should be a string'
        assert data['topology_yaml'] == yaml_content, f'topology_yaml should be raw YAML text'
    finally:
        os.unlink(pipeline_path)
```

- [ ] **Step 6: Run test to verify it passes (should pass with existing implementation)**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -A2 'topology_yaml is raw'`
Expected: PASS (the implementation from Step 3 already stores raw text)

- [ ] **Step 7: Implement Worker /topology handler**

In `scripts/backends/dashboard/cloudflare/worker/src/index.js`:

Add topology storage in the init branch (inside `else if (isInit)` block, after line 268):

```javascript
      // Store pipeline topology for /topology endpoint
      if (data.topology_yaml) {
        await env.KV.put(prefix + 'topology', data.topology_yaml);
      }
```

Add GET handler before the existing `if (key === 'progress')` block (after line 138):

```javascript
      if (key === 'topology') {
        const raw = await env.KV.get(prefix + 'topology');
        if (!raw) return new Response('', { status: 404, headers: corsHeaders() });
        return new Response(raw, {
          headers: { ...corsHeaders(), 'content-type': 'text/yaml', 'cache-control': 'max-age=300' }
        });
      }
```

- [ ] **Step 8: Run full test suite**

Run: `python3 tests/test-ci-scripts.py`
Expected: All tests pass (including existing tests — no regressions)

- [ ] **Step 9: Commit**

```bash
git add scripts/init-dashboard.py scripts/backends/dashboard/cloudflare/worker/src/index.js tests/test-ci-scripts.py
git commit -m "feat(#101): add /topology endpoint — store and serve pipeline YAML

Worker stores raw pipeline.yaml on init, serves it via GET /topology.
Makes each Worker self-describing for remote dashboard drill-down.

Co-Authored-By: Claude Opus 4.6 (1M context) <noreply@anthropic.com>"
```

---

## Batch 2: Dashboard multi-source config and data loading

### Task 2: Load dashboard-sources.json and fetch from multiple Workers

**Files:**
- Modify: `scripts/backends/dashboard/cloudflare/index-pages.html:133-175` (config loading, multi-source fetching)
- Create: `scripts/backends/dashboard/cloudflare/dashboard-sources.example.json` (template for users)

**Interfaces:**
- Consumes: `dashboard-sources.json` file (optional, served alongside dashboard)
- Consumes: Worker `/org/{org}/summary` endpoint (from #95)
- Produces: `window._sources` — array of `{id, url, org, label}` objects; `window._sourceData` — map of sourceId → org summary response; `fetchSourcesSummary()` — fetches all sources in parallel

- [ ] **Step 1: Create example config file**

```json
{
  "sources": [
    {
      "id": "my-org",
      "url": "https://my-dashboard.workers.dev",
      "org": "my-org",
      "label": "My Org"
    }
  ]
}
```

Write to `scripts/backends/dashboard/cloudflare/dashboard-sources.example.json`.

- [ ] **Step 2: Implement config loading with single-source fallback**

In `index-pages.html`, replace the hardcoded `const dashboardUrl = location.origin;` (line 135) with:

```javascript
  let _sources = null;
  let _sourceData = {};

  async function loadSources() {
    try {
      const r = await fetch('dashboard-sources.json');
      if (r.ok) {
        const cfg = await r.json();
        if (cfg.sources && cfg.sources.length > 0) {
          _sources = cfg.sources;
          return;
        }
      }
    } catch (e) {}
    _sources = null;
  }

  function isFederated() { return _sources !== null && _sources.length > 1; }

  function workerUrlForSource(sourceId) {
    if (!_sources) return location.origin;
    var s = _sources.find(function(s) { return s.id === sourceId; });
    return s ? s.url : location.origin;
  }

  async function fetchSourcesSummary() {
    if (!_sources) return {};
    var results = await Promise.allSettled(
      _sources.map(function(s) {
        return fetch(s.url + '/org/' + s.org + '/summary')
          .then(function(r) { return r.ok ? r.json() : null; });
      })
    );
    _sourceData = {};
    _sources.forEach(function(s, i) {
      _sourceData[s.id] = results[i].status === 'fulfilled' ? results[i].value : null;
    });
    return _sourceData;
  }

  await loadSources();
  const dashboardUrl = _sources && _sources.length === 1 ? _sources[0].url : location.origin;
```

- [ ] **Step 3: Verify single-source fallback works**

Manually test: open `index-pages.html` without a `dashboard-sources.json` file.
Expected: Dashboard loads and behaves exactly as before (no visible changes).

- [ ] **Step 4: Commit**

```bash
git add scripts/backends/dashboard/cloudflare/index-pages.html scripts/backends/dashboard/cloudflare/dashboard-sources.example.json
git commit -m "feat(#101): load dashboard-sources.json with single-source fallback

Dashboard reads optional config file for multi-source federation.
When absent, falls back to current single-source behavior unchanged.

Co-Authored-By: Claude Opus 4.6 (1M context) <noreply@anthropic.com>"
```

---

## Batch 3: Sources landing page with filter pills

### Task 3: Render sources landing page with flat topology grid and filter pills

**Files:**
- Modify: `scripts/backends/dashboard/cloudflare/index-pages.html` (add sources landing HTML, CSS, rendering logic, filter pills, navigation)

**Interfaces:**
- Consumes: `_sources`, `_sourceData`, `fetchSourcesSummary()` from Task 2
- Consumes: `workerUrlForSource(sourceId)` from Task 2
- Produces: Sources landing view with topology cards labeled by source; `renderSourcesLanding()` function; source filter pill state in localStorage

- [ ] **Step 1: Add HTML structure for sources landing**

Add after the `<div id="org-landing">` block (line 131), before `</div>` closing `<script>`:

```html
<div id="sources-landing" style="display:none">
  <div id="source-pills" style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px"></div>
  <div class="card">
    <h2>Overview</h2>
    <div class="stats" id="sources-stats"></div>
  </div>
  <div class="card">
    <h2>Topologies</h2>
    <div id="sources-topology-cards" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px"></div>
  </div>
</div>
```

- [ ] **Step 2: Add CSS for source filter pills and source labels**

Add to the `<style>` section:

```css
.source-pill {
  padding: 3px 10px; border-radius: 10px; font-size: 10px;
  font-weight: 600; cursor: pointer; border: 1px solid var(--border);
  background: transparent; color: var(--muted); transition: all 0.15s;
  font-family: inherit;
}
.source-pill:hover { border-color: var(--muted); }
.source-pill.active { background: rgba(255,255,255,0.1); color: var(--text); border-color: var(--text); }
.source-pill.error { opacity: 0.5; }
.source-tag { font-size: 9px; color: var(--muted); margin-top: 2px; }
.source-card-unreachable { opacity: 0.4; }
```

- [ ] **Step 3: Implement filter pill state management**

Add to the script section:

```javascript
  var _sourceFilters = {};

  function loadSourceFilters() {
    try {
      var saved = localStorage.getItem('overunity-source-filters');
      if (saved) _sourceFilters = JSON.parse(saved);
    } catch (e) {}
    if (_sources) {
      _sources.forEach(function(s) {
        if (_sourceFilters[s.id] === undefined) _sourceFilters[s.id] = true;
      });
    }
  }

  function saveSourceFilters() {
    try { localStorage.setItem('overunity-source-filters', JSON.stringify(_sourceFilters)); } catch (e) {}
  }

  function toggleSourceFilter(id) {
    _sourceFilters[id] = !_sourceFilters[id];
    saveSourceFilters();
    renderSourcesLanding();
  }
  window.toggleSourceFilter = toggleSourceFilter;
```

- [ ] **Step 4: Implement sources landing renderer**

```javascript
  async function renderSourcesLanding() {
    document.getElementById('current-section').style.display = 'none';
    document.getElementById('charts-section').style.display = 'none';
    document.getElementById('org-landing').style.display = 'none';
    document.getElementById('sources-landing').style.display = '';
    document.querySelector('.subtitle').textContent = 'federated dashboard';

    // Render filter pills
    var pillsHtml = _sources.map(function(s) {
      var isActive = _sourceFilters[s.id] !== false;
      var hasError = _sourceData[s.id] === null;
      return '<button class="source-pill' + (isActive ? ' active' : '') + (hasError ? ' error' : '') +
        '" onclick="toggleSourceFilter(\'' + s.id + '\')">' + s.label +
        (hasError ? ' ⚠' : '') + '</button>';
    }).join('');
    document.getElementById('source-pills').innerHTML = pillsHtml;

    // Collect all topologies from visible sources
    var allTopos = [];
    var totalRepos = 0, totalPass = 0, totalFail = 0, activeBuilds = 0;
    _sources.forEach(function(s) {
      if (_sourceFilters[s.id] === false) return;
      var data = _sourceData[s.id];
      if (!data) return;
      totalRepos += data.stats.total_repos || 0;
      totalFail += data.stats.recent_failures || 0;
      totalPass += Math.round((data.stats.pass_rate || 0) * (data.stats.total_repos || 0));
      (data.topologies || []).forEach(function(t) {
        allTopos.push({ topo: t, source: s });
        var ps = (t.current && t.current.phases_summary) || {};
        if (ps.in_progress) activeBuilds++;
      });
    });

    // Aggregate stats
    var overallPassRate = totalRepos > 0 ? Math.round(totalPass / totalRepos * 100) : 0;
    document.getElementById('sources-stats').innerHTML =
      '<div class="stat"><div class="value">' + allTopos.length + '</div><div class="label">topologies</div></div>' +
      '<div class="stat"><div class="value ' + (overallPassRate >= 80 ? 'green' : 'red') + '">' + overallPassRate + '%</div><div class="label">pass rate</div></div>' +
      '<div class="stat"><div class="value ' + (activeBuilds > 0 ? 'yellow' : '') + '">' + activeBuilds + '</div><div class="label">building</div></div>' +
      '<div class="stat"><div class="value ' + (totalFail > 0 ? 'red' : 'green') + '">' + totalFail + '</div><div class="label">failures</div></div>';

    // Render topology cards
    var cardsEl = document.getElementById('sources-topology-cards');
    cardsEl.innerHTML = allTopos.map(function(item) {
      var t = item.topo, s = item.source;
      var ps = (t.current && t.current.phases_summary) || {};
      var total = (ps.success || 0) + (ps.failure || 0) + (ps.pending || 0) + (ps.in_progress || 0);
      var status = ps.failure ? 'failure' : ps.in_progress ? 'in_progress' : ps.success ? 'success' : 'pending';
      var dotClass = { success: 'success', failure: 'failure', in_progress: 'in_progress' }[status] || '';
      var stale = t.current && t.current.started && (Date.now() - new Date(t.current.started).getTime()) > 30 * 86400000;

      return '<div class="card' + (stale ? ' source-card-unreachable' : '') + '" style="cursor:pointer" onclick="setHash({source:\'' + s.id + '\',topology:\'' + t.id + '\'})">' +
        '<div style="display:flex;align-items:center;gap:8px;margin-bottom:4px">' +
        '<span class="hdot ' + dotClass + '"></span>' +
        '<strong>' + t.id + '</strong>' +
        (stale ? '<span style="font-size:9px;color:var(--muted)">stale</span>' : '') +
        '</div>' +
        '<div class="source-tag">' + s.label + '</div>' +
        (t.current ? '<div style="font-size:11px;color:var(--muted);margin-top:4px">Run #' + t.current.run_id + ' · ' + (total ? (ps.success || 0) + '/' + total + ' passed' : 'pending') + '</div>' : '<div style="font-size:11px;color:var(--muted);margin-top:4px">No builds</div>') +
        '</div>';
    }).join('');
  }
```

- [ ] **Step 5: Wire up navigation — route to sources landing when federated**

Modify the routing logic (around line 200-209) to check for federated mode:

```javascript
  var params = parseHash();
  var viewMode;
  if (params.source && params.topology) {
    viewMode = 'federated-topology';
  } else if (isFederated() && !params.org) {
    viewMode = 'sources';
  } else if (params.org) {
    viewMode = params.topology ? 'topology' : 'org';
  } else {
    viewMode = 'legacy';
  }

  if (viewMode === 'sources') {
    document.getElementById('loading').style.display = 'none';
    document.getElementById('build-actions').style.display = 'none';
    loadSourceFilters();
    await fetchSourcesSummary();
    await renderSourcesLanding();
    setInterval(async function() {
      await fetchSourcesSummary();
      renderSourcesLanding();
    }, 30000);
    return;
  }

  if (viewMode === 'federated-topology') {
    document.getElementById('loading').style.display = 'none';
    var sourceUrl = workerUrlForSource(params.source);
    // Fetch topology for pipeline visualization
    var topoResp = await fetch(sourceUrl + '/t/' + params.topology + '/topology').catch(function() { return null; });
    var topoYaml = topoResp && topoResp.ok ? await topoResp.text() : null;
    if (topoYaml) {
      window._pipeline = jsyaml.load(topoYaml);
    }
    // Fetch progress from the source Worker
    var data = await fetch(sourceUrl + '/t/' + params.topology + '/progress')
      .then(function(r) { return r.ok ? r.json() : null; })
      .catch(function() { return null; });
    // Fall through to the existing topology rendering below
    // (reuse existing current build + history + charts rendering)
    if (!data || !data.current) {
      document.getElementById('loading').style.display = '';
      document.getElementById('loading').textContent = 'No data for ' + params.topology + ' on ' + params.source;
      return;
    }
    document.querySelector('.subtitle').innerHTML =
      '<a href="#" style="color:var(--muted);text-decoration:underline" onclick="event.preventDefault();setHash({})">All Sources</a> > ' +
      params.source + ' > ' + params.topology;
    // Continue with existing rendering (set current, show sections, etc.)
    var current = data.current;
    // ... existing rendering code picks up from here
  }
```

- [ ] **Step 6: Update hashchange handler for federated navigation**

The existing handler (line 198) reloads the page on hash change. This
continues to work — each hash change triggers a full re-render with the
correct view mode.

- [ ] **Step 7: Test manually — multi-source flow**

Create a `dashboard-sources.json` with two sources (can use the same
Worker URL twice with different IDs for testing). Open the dashboard.
Expected: sources landing page with topology cards, filter pills, aggregate stats.

- [ ] **Step 8: Commit**

```bash
git add scripts/backends/dashboard/cloudflare/index-pages.html
git commit -m "feat(#101): sources landing page with filter pills and topology grid

Federated view shows all topologies from all sources in a flat grid.
Source filter pills toggle visibility. Drill-down fetches topology
and progress from the correct Worker URL.

Co-Authored-By: Claude Opus 4.6 (1M context) <noreply@anthropic.com>"
```

---

## Batch 4: Comparative analytics

### Task 4: Cross-source comparative charts and rankings table

**Files:**
- Modify: `scripts/backends/dashboard/cloudflare/index-pages.html` (add comparative analytics section to sources landing)

**Interfaces:**
- Consumes: `_sources`, `_sourceData` from Task 2/3
- Consumes: `fetchSourcesSummary()` to get per-topology history
- Produces: Comparative overlay charts and sortable rankings table on the sources landing page

- [ ] **Step 1: Fetch per-topology history for visible sources**

The `/org/{org}/summary` endpoint returns limited data (no history).
For comparative analytics, fetch `/t/{tid}/progress` for each visible
topology to get the history array. Add a function:

```javascript
  async function fetchTopologyHistories() {
    if (!_sources) return {};
    var histories = {};
    var fetches = [];
    _sources.forEach(function(s) {
      if (_sourceFilters[s.id] === false) return;
      var data = _sourceData[s.id];
      if (!data) return;
      (data.topologies || []).forEach(function(t) {
        var key = s.id + ':' + t.id;
        fetches.push(
          fetch(s.url + '/t/' + t.id + '/progress')
            .then(function(r) { return r.ok ? r.json() : null; })
            .then(function(d) { histories[key] = d; })
            .catch(function() { histories[key] = null; })
        );
      });
    });
    await Promise.allSettled(fetches);
    return histories;
  }
```

- [ ] **Step 2: Add HTML for comparative analytics section**

Add after the topology cards div in the sources-landing section:

```html
  <div class="card" id="sources-compare" style="display:none">
    <h2>Comparison</h2>
    <div id="sources-rankings"></div>
    <div class="chart-grid" id="sources-charts" style="margin-top:16px"></div>
  </div>
```

- [ ] **Step 3: Implement rankings table renderer**

```javascript
  function renderRankingsTable(histories) {
    var rows = [];
    _sources.forEach(function(s) {
      if (_sourceFilters[s.id] === false) return;
      var data = _sourceData[s.id];
      if (!data) return;
      (data.topologies || []).forEach(function(t) {
        var key = s.id + ':' + t.id;
        var d = histories[key];
        var hist = d ? (d.history || []) : [];
        var completed = hist.filter(function(h) { return h.conclusion === 'success' || h.conclusion === 'failure'; });
        var passed = completed.filter(function(h) { return h.conclusion === 'success'; }).length;
        var passRate = completed.length > 0 ? Math.round(passed / completed.length * 100) : null;
        var avgDur = completed.length > 0 ? Math.round(completed.reduce(function(s, h) { return s + (h.duration_s || 0); }, 0) / completed.length) : null;
        var totalFlaky = completed.reduce(function(s, h) { return s + (h.total_flaky || 0); }, 0);
        var flakyRate = completed.length > 0 ? (totalFlaky / completed.length).toFixed(1) : null;

        // Trend: compare last 5 to 5 before that
        var trend = null;
        if (completed.length >= 10) {
          var recent5 = completed.slice(0, 5).filter(function(h) { return h.conclusion === 'success'; }).length / 5;
          var prev5 = completed.slice(5, 10).filter(function(h) { return h.conclusion === 'success'; }).length / 5;
          trend = Math.round((recent5 - prev5) * 100);
        }

        rows.push({
          topology: t.id, source: s.label,
          passRate: passRate, avgDur: avgDur, flakyRate: flakyRate, trend: trend
        });
      });
    });

    if (rows.length === 0) return;
    document.getElementById('sources-compare').style.display = '';

    // Sort by pass rate descending (default)
    rows.sort(function(a, b) { return (b.passRate || 0) - (a.passRate || 0); });

    var durFmt = function(s) {
      if (s === null) return '—';
      if (s < 60) return s + 's';
      return Math.floor(s / 60) + 'm';
    };
    var trendFmt = function(t) {
      if (t === null) return '—';
      var cls = t > 0 ? 'green' : t < 0 ? 'red' : '';
      return '<span class="value ' + cls + '">' + (t > 0 ? '+' : '') + t + '%</span>';
    };

    var html = '<table style="width:100%;font-size:11px;border-collapse:collapse">' +
      '<tr style="color:var(--muted);font-size:9px;text-transform:uppercase;letter-spacing:0.5px">' +
      '<th style="text-align:left;padding:4px 8px">Topology</th>' +
      '<th style="text-align:left;padding:4px 8px">Source</th>' +
      '<th style="text-align:right;padding:4px 8px">Pass Rate</th>' +
      '<th style="text-align:right;padding:4px 8px">Avg Duration</th>' +
      '<th style="text-align:right;padding:4px 8px">Flaky/Build</th>' +
      '<th style="text-align:right;padding:4px 8px">Trend</th>' +
      '</tr>';
    rows.forEach(function(r) {
      var prColor = r.passRate === null ? '' : r.passRate >= 80 ? 'green' : r.passRate >= 50 ? 'yellow' : 'red';
      html += '<tr style="border-top:1px solid var(--border)">' +
        '<td style="padding:4px 8px;font-weight:600">' + r.topology + '</td>' +
        '<td style="padding:4px 8px;color:var(--muted)">' + r.source + '</td>' +
        '<td style="padding:4px 8px;text-align:right"><span class="value ' + prColor + '">' + (r.passRate !== null ? r.passRate + '%' : '—') + '</span></td>' +
        '<td style="padding:4px 8px;text-align:right;color:var(--muted)">' + durFmt(r.avgDur) + '</td>' +
        '<td style="padding:4px 8px;text-align:right;color:var(--muted)">' + (r.flakyRate !== null ? r.flakyRate : '—') + '</td>' +
        '<td style="padding:4px 8px;text-align:right">' + trendFmt(r.trend) + '</td>' +
        '</tr>';
    });
    html += '</table>';
    document.getElementById('sources-rankings').innerHTML = html;
  }
```

- [ ] **Step 4: Implement comparative overlay charts**

```javascript
  function renderComparativeCharts(histories) {
    var chartsEl = document.getElementById('sources-charts');
    chartsEl.innerHTML = '';

    // Collect time-series data per topology
    var series = [];
    var colors = ['#3b82f6', '#22c55e', '#f59e0b', '#ef4444', '#a855f7', '#06b6d4', '#ec4899', '#84cc16'];
    var colorIdx = 0;

    _sources.forEach(function(s) {
      if (_sourceFilters[s.id] === false) return;
      var data = _sourceData[s.id];
      if (!data) return;
      (data.topologies || []).forEach(function(t) {
        var key = s.id + ':' + t.id;
        var d = histories[key];
        if (!d || !d.history || d.history.length < 2) return;
        var completed = d.history
          .filter(function(h) { return h.conclusion === 'success' || h.conclusion === 'failure'; })
          .slice(0, 30).reverse();
        if (completed.length < 2) return;
        series.push({
          label: t.id + ' (' + s.label + ')',
          color: colors[colorIdx++ % colors.length],
          runs: completed
        });
      });
    });

    if (series.length === 0) return;

    // Build duration overlay
    var durCard = document.createElement('div');
    durCard.className = 'chart-card';
    durCard.innerHTML = '<h3>Build Duration Comparison</h3>';
    var durChart = document.createElement('pages-line-chart');
    durCard.appendChild(durChart);
    chartsEl.appendChild(durCard);

    var monoFont = "'SF Mono','Cascadia Code','Fira Code',monospace";
    var maxLen = Math.max.apply(null, series.map(function(s) { return s.runs.length; }));
    var columns = ['Build'].concat(series.map(function(s) { return s.label; }));
    var rows = [];
    for (var i = 0; i < maxLen; i++) {
      var row = [String(i + 1)];
      series.forEach(function(s) {
        row.push(i < s.runs.length ? Math.round((s.runs[i].duration_s || 0) / 60) : null);
      });
      rows.push(row);
    }

    durChart.props = {
      height: 140,
      color: series.map(function(s) { return s.color; }),
      legend: { show: true },
      animation: false,
      extra: {
        textStyle: { fontFamily: monoFont, fontSize: 8, color: '#7d8590' },
        grid: { top: 20, bottom: 24, left: 32, right: 8 },
        xAxis: { axisLabel: { show: false }, axisLine: { show: false }, axisTick: { show: false }, splitLine: { show: false } },
        yAxis: { min: 0, splitLine: { show: false }, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { fontSize: 8, fontFamily: monoFont } },
        series: series.map(function() { return { smooth: true, symbol: 'none', lineStyle: { width: 1.5 } }; })
      }
    };

    var makeDataSet = function(cols, rows) {
      return {
        columns: cols.map(function(name, i) { return { id: 'c' + i, name: name, type: 'string' }; }),
        rows: rows.map(function(cells) { return { cells: cells.map(function(v) { return { type: v === null ? 'NULL' : 'VALUE', value: v }; }) }; })
      };
    };
    durChart.dataSet = makeDataSet(columns, rows);
  }
```

- [ ] **Step 5: Wire comparative analytics into renderSourcesLanding**

At the end of `renderSourcesLanding()`, after rendering topology cards:

```javascript
    // Fetch per-topology history for comparative analytics
    var histories = await fetchTopologyHistories();
    renderRankingsTable(histories);
    renderComparativeCharts(histories);
```

- [ ] **Step 6: Test manually — comparative analytics**

With two or more sources configured, open the dashboard.
Expected: Rankings table shows all topologies sorted by pass rate.
Build duration chart shows overlay lines per topology.

- [ ] **Step 7: Commit**

```bash
git add scripts/backends/dashboard/cloudflare/index-pages.html
git commit -m "feat(#101): comparative analytics — rankings table and overlay charts

Sources landing page shows cross-source comparison: sortable rankings
table (pass rate, duration, flaky rate, trend) and build duration
overlay chart with one line per topology.

Co-Authored-By: Claude Opus 4.6 (1M context) <noreply@anthropic.com>"
```

---

## Batch 5: Documentation and error handling

### Task 5: Documentation and error handling polish

**Files:**
- Modify: `scripts/backends/dashboard/cloudflare/index-pages.html` (error handling for unreachable sources)
- Modify: `docs/configuration.md` (document federated dashboard setup)
- Modify: `docs/backends.md` (document /topology endpoint)

**Interfaces:**
- Consumes: All prior tasks
- Produces: Complete user-facing documentation for federated dashboard setup

- [ ] **Step 1: Add error handling for unreachable sources**

In `renderSourcesLanding()`, after `fetchSourcesSummary()`, add visual
feedback for failed sources. The existing code already handles null
responses — ensure the pills show error state and unreachable topologies
are properly displayed. The `.error` CSS class and `⚠` indicator from
Task 3 handle this.

Verify: when a source URL is unreachable, its pill shows `⚠` and no
topology cards appear for it. Other sources continue to render normally.

- [ ] **Step 2: Document federated dashboard in configuration.md**

Add a new section after the existing dashboard configuration section:

```markdown
### Federated Dashboard

A federated dashboard aggregates build data from multiple Worker
deployments across orgs. Deploy the dashboard as static files on
GitHub Pages and configure data sources in `dashboard-sources.json`:

```json
{
  "sources": [
    {"id": "myorg", "url": "https://myorg-ci.workers.dev", "org": "myorg", "label": "My Org"},
    {"id": "oss", "url": "https://oss-ci.workers.dev", "org": "default", "label": "OSS"}
  ]
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `id` | yes | Unique identifier (used in URL hash) |
| `url` | yes | Worker base URL |
| `org` | yes | Org ID configured on this Worker |
| `label` | yes | Display name in the dashboard |

**Setup:**
1. Copy `index-pages.html`, `dashboard-bundle.js`, `overunity-pipeline.js` to a GitHub Pages repo
2. Create `dashboard-sources.json` with your Worker URLs
3. Push — your federated dashboard is live at `username.github.io/my-dashboard`

When `dashboard-sources.json` is absent, the dashboard operates in
single-source mode (existing behavior).
```

- [ ] **Step 3: Document /topology endpoint in backends.md**

Add to the Cloudflare Backend section:

```markdown
#### Topology Endpoint

Each Worker stores and serves its pipeline topology, making it
self-describing for remote dashboard drill-down.

**How it works:** `init-dashboard.py` includes the raw `pipeline.yaml`
content in the init payload. The Worker stores it in KV on init and
serves it via `GET /topology` (or `GET /t/{tid}/topology`).

**Response:** Raw YAML text with `content-type: text/yaml` and
`cache-control: max-age=300`. Returns 404 if no topology has been
stored (pre-existing Workers without this feature).

**Budget:** One additional KV key per topology. Written once per init.
```

- [ ] **Step 4: Commit**

```bash
git add scripts/backends/dashboard/cloudflare/index-pages.html docs/configuration.md docs/backends.md
git commit -m "docs(#101): document federated dashboard setup and /topology endpoint

Co-Authored-By: Claude Opus 4.6 (1M context) <noreply@anthropic.com>"
```

---

## References

- [2026-12-06-federated-dashboard-design.md] — design spec this plan implements
- [scripts/init-dashboard.py] — init payload builder (modified in Task 1)
- [scripts/backends/dashboard/cloudflare/worker/src/index.js] — Worker code (modified in Task 1)
- [scripts/backends/dashboard/cloudflare/index-pages.html] — pages dashboard (modified in Tasks 2-5)
- [docs/specs/issue-95-multi-topology-dashboard/2026-12-05-multi-topology-dashboard-design.md] — prerequisite spec (#95)
- [tests/test-ci-scripts.py] — test suite (modified in Task 1)
- [docs/configuration.md] — config reference (modified in Task 5)
- [docs/backends.md] — backend docs (modified in Task 5)
- GitHub #101 — federated dashboard views
- GitHub #95 — multi-topology dashboard (prerequisite, closed)
- GitHub #98 — pages-based dashboard (target frontend)
