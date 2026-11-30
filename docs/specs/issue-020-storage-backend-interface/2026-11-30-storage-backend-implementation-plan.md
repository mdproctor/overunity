# Storage Backend Interface — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> subagent-driven-development (recommended) or executing-plans to
> implement this plan task-by-task. Each task follows TDD
> (test-driven-development) and uses ide-tooling for structural
> editing. Steps use checkbox (`- [ ]`) syntax for tracking.

**Focal issue:** #20 — Storage backend interface
**Issue group:** #20

**Goal:** Add a pluggable storage backend for persisting build
intelligence (history, flaky tests, heal stats) with a Turso
implementation and a no-op fallback.

**Architecture:** Fourth backend extension point following the
established pattern (dashboard/publish/events). Shell `backend.sh`
exports 4 functions (1 flush, 3 queries). Turso backend curls a shared
Cloudflare Worker that proxies to a Turso SQLite database. A
`assemble-storage-payload.py` script transforms dashboard progress data
into the storage flush schema. The finalize job in reactor.yml calls the
flush after dashboard finalization.

**Tech Stack:** Bash (backend.sh), Python (payload assembler, tests),
JavaScript (Cloudflare Worker), SQL (Turso/libSQL)

## Global Constraints

- All shell backends export functions, no classes or frameworks
- Backend selection via `overunity.yaml` config key
- Storage failures must never break builds (`|| true`)
- Follow existing naming: `OVERUNITY_STORAGE_*` env vars
- Tests run via `python3 tests/test-ci-scripts.py`

---

## Batch 1: Interface + None Backend + Config

### Task 1: Storage INTERFACE.md + none/backend.sh

**Files:**
- Create: `scripts/backends/storage/INTERFACE.md`
- Create: `scripts/backends/storage/none/backend.sh`

**Interfaces:**
- Produces: `storage_flush(build_data_json)`,
  `storage_query_builds(since, limit)`,
  `storage_query_flaky_tests(window_days)`,
  `storage_query_heal_stats(window_days)` — shell functions sourced by
  the orchestration layer

- [ ] **Step 1: Write test for none backend**

Add to `tests/test-ci-scripts.py`:

```python
# ── Storage backend tests ────────────────────────────────────────

STORAGE_NONE = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'none', 'backend.sh')

@test('storage: none backend sources without error')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE}'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'source failed: {result.stderr}'

@test('storage: none flush is no-op')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE} && storage_flush "{{}}"'],
        capture_output=True, text=True
    )
    assert result.returncode == 0

@test('storage: none query_builds returns empty array')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE} && storage_query_builds "2026-01-01" 50'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []

@test('storage: none query_flaky_tests returns empty array')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE} && storage_query_flaky_tests 30'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []

@test('storage: none query_heal_stats returns empty array')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE} && storage_query_heal_stats 30'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'storage|FAIL'`
Expected: 5 FAILs (files don't exist yet)

- [ ] **Step 3: Create none/backend.sh**

```bash
#!/usr/bin/env bash
# No-op storage backend — all writes silently succeed, all queries return empty.
# Used when storage.backend is 'none' in overunity.yaml.

storage_flush() { :; }
storage_query_builds() { echo '[]'; }
storage_query_flaky_tests() { echo '[]'; }
storage_query_heal_stats() { echo '[]'; }
```

Make executable: `chmod +x scripts/backends/storage/none/backend.sh`

- [ ] **Step 4: Create INTERFACE.md**

```markdown
# Storage Backend Interface

Each backend is a folder under `backends/storage/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

\`\`\`bash
source "scripts/backends/storage/${OVERUNITY_STORAGE_BACKEND}/backend.sh"
\`\`\`

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `storage_flush` | `build_data_json` | — | Persist complete build payload |
| `storage_query_builds` | `since limit` | JSON array to stdout | Historical build list |
| `storage_query_flaky_tests` | `window_days` | JSON array to stdout | Flaky test rankings |
| `storage_query_heal_stats` | `window_days` | JSON array to stdout | Healing effectiveness |

## Flush Payload Schema

The `storage_flush` function receives a single JSON string containing
the complete build data. The backend decomposes it internally.

\`\`\`json
{
  "run_id": 12345,
  "repo": "myorg/myrepo",
  "commit": "abc1234",
  "branch": "main",
  "started": "2026-11-30T10:00:00Z",
  "finished": "2026-11-30T10:45:00Z",
  "duration_s": 2700,
  "conclusion": "success",
  "build_mode": "full",
  "phases": [
    {
      "name": "platform",
      "status": "success",
      "duration_s": 120,
      "tests_run": 500,
      "tests_failed": 0,
      "tests_skipped": 3,
      "failed_tests": [],
      "flaky_tests": []
    }
  ],
  "heal_events": [
    {
      "phase": "engine",
      "class": "corrupt_jar",
      "target": "core-api-1.0.jar",
      "result": "repaired",
      "retry_outcome": "success"
    }
  ]
}
\`\`\`

## Query Return Schemas

### `storage_query_builds(since, limit)`

`since` is an ISO-8601 timestamp. `limit` caps results (default 50).
Returns newest-first.

\`\`\`json
[{"run_id": 12345, "repo": "myorg/myrepo", "commit": "abc1234",
  "branch": "main", "started": "2026-11-30T10:00:00Z",
  "duration_s": 2700, "conclusion": "success",
  "total_tests": 5000, "total_failed": 0, "total_heals": 1,
  "phase_count": 8}]
\`\`\`

### `storage_query_flaky_tests(window_days)`

Returns tests that have failed at least once in the window, ranked by
occurrence count descending.

\`\`\`json
[{"test_name": "FooTest.testBar", "phase": "engine",
  "occurrences": 5, "last_seen": "2026-11-29T14:00:00Z",
  "failure_rate": 0.15}]
\`\`\`

### `storage_query_heal_stats(window_days)`

Returns healing class effectiveness over the window.

\`\`\`json
[{"class": "corrupt_jar", "total": 12, "repaired": 11,
  "repair_rate": 0.917, "retry_success": 10,
  "retry_success_rate": 0.909}]
\`\`\`

## Adding a New Backend

1. Create `backends/storage/<name>/backend.sh`
2. Implement all functions from the table above
3. Users select it with `storage.backend: <name>` in `overunity.yaml`
4. If the backend needs deployable infrastructure (a worker, a database),
   put it in the same folder or in `backends/turso/worker/` for shared
   Turso infrastructure.

## Environment

Backends can read these env vars set by the orchestration layer:

- `OVERUNITY_STORAGE_URL` — from `storage.url` in overunity.yaml
- `OVERUNITY_STORAGE_TOKEN` — from the secret named in `storage.token-secret`
- `GITHUB_RUN_ID` — current GitHub Actions run ID

## Existing Backends

| Backend | Storage | Queries | Infrastructure |
|---------|---------|---------|---------------|
| `turso` | Turso SQLite (via shared Worker) | Full history | Worker in `../turso/worker/` |
| `none` | — | Empty arrays | None |
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'storage|FAIL'`
Expected: 5 PASSes, no FAILs

- [ ] **Step 6: Commit**

```bash
git add scripts/backends/storage/ tests/test-ci-scripts.py
git commit -m "feat: add storage backend interface with none backend Refs #20"
```

### Task 2: Config parser — storage section in read-config.py

**Files:**
- Modify: `scripts/read-config.py:52-80` (add storage config to `resolve_config`)
- Modify: `overunity.yaml` (add storage section)

**Interfaces:**
- Consumes: `overunity.yaml` storage section
- Produces: `OVERUNITY_STORAGE_BACKEND`, `OVERUNITY_STORAGE_URL`,
  `OVERUNITY_STORAGE_TOKEN_SECRET` env vars

- [ ] **Step 1: Write test for storage config parsing**

Add to `tests/test-ci-scripts.py`:

```python
@test('read-config: storage defaults to none')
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
    assert config['OVERUNITY_STORAGE_BACKEND'] == 'none'
    assert config['OVERUNITY_STORAGE_URL'] == ''
    assert config['OVERUNITY_STORAGE_TOKEN_SECRET'] == ''

@test('read-config: storage config parsed')
def _():
    cfg = {
        'org': 'test',
        'storage': {
            'backend': 'turso',
            'url': 'https://storage.example.com',
            'token-secret': 'STORAGE_TOKEN'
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
    assert config['OVERUNITY_STORAGE_BACKEND'] == 'turso'
    assert config['OVERUNITY_STORAGE_URL'] == 'https://storage.example.com'
    assert config['OVERUNITY_STORAGE_TOKEN_SECRET'] == 'STORAGE_TOKEN'
```

Also add the constant near the top of the test file:

```python
READ_CONFIG = os.path.join(REPO_ROOT, 'scripts', 'read-config.py')
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'read-config.*storage|FAIL'`
Expected: 2 FAILs (key not found in config output)

- [ ] **Step 3: Add storage section to resolve_config**

In `scripts/read-config.py`, add to the `resolve_config` function:

```python
storage = raw.get('storage', {})
```

Add to the return dict:

```python
'OVERUNITY_STORAGE_BACKEND': storage.get('backend', 'none'),
'OVERUNITY_STORAGE_URL': storage.get('url', ''),
'OVERUNITY_STORAGE_TOKEN_SECRET': storage.get('token-secret', ''),
```

- [ ] **Step 4: Add storage section to overunity.yaml**

```yaml
storage:
  backend: none
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'read-config.*storage|FAIL'`
Expected: 2 PASSes, no FAILs

- [ ] **Step 6: Update read-config.py docstring**

Add to the docstring's output list:

```
  OVERUNITY_STORAGE_BACKEND     — turso | none
  OVERUNITY_STORAGE_URL         — storage Worker URL
  OVERUNITY_STORAGE_TOKEN_SECRET — secret name for storage auth
```

- [ ] **Step 7: Commit**

```bash
git add scripts/read-config.py overunity.yaml tests/test-ci-scripts.py
git commit -m "feat: add storage config to read-config.py Refs #20"
```

---

## Batch 2: Payload Assembler + Turso Backend Shell

### Task 3: assemble-storage-payload.py

**Files:**
- Create: `scripts/assemble-storage-payload.py`
- Create: `tests/fixtures/sample-progress.json` (test fixture)

**Interfaces:**
- Consumes: Dashboard progress JSON (from `dashboard_read_progress`)
- Produces: Storage flush payload JSON (schema defined in INTERFACE.md)

- [ ] **Step 1: Create test fixture**

Create `tests/fixtures/sample-progress.json` — a realistic dashboard
progress object that the assembler will transform:

```json
{
  "current": {
    "run_id": 12345,
    "run_url": "https://github.com/myorg/myrepo/actions/runs/12345",
    "commit": "abc1234",
    "branch": "main",
    "repo": "myorg/myrepo",
    "started": "2026-11-30T10:00:00Z",
    "build_mode": "full",
    "phases": [
      {
        "name": "platform",
        "status": "success",
        "duration_s": 120,
        "tests_run": 500,
        "tests_failed": 0,
        "tests_skipped": 3,
        "stats": {
          "tests_run": 500,
          "tests_failed": 0,
          "tests_skipped": 3,
          "tests_flaky": 0,
          "test_errors": [],
          "heal_events": []
        }
      },
      {
        "name": "engine",
        "status": "failure",
        "duration_s": 240,
        "tests_run": 2000,
        "tests_failed": 2,
        "tests_skipped": 5,
        "stats": {
          "tests_run": 2000,
          "tests_failed": 2,
          "tests_skipped": 5,
          "tests_flaky": 1,
          "test_errors": [
            {"test": "FooTest.testBar", "error": "AssertionError"},
            {"test": "BazTest.testQux", "error": "NullPointerException"}
          ],
          "heal_events": [
            {
              "class": "corrupt_jar",
              "target": "core-api-1.0.jar",
              "result": "repaired",
              "retry_outcome": "success"
            }
          ]
        }
      }
    ]
  },
  "history": []
}
```

- [ ] **Step 2: Write tests for assembler**

Add to `tests/test-ci-scripts.py`:

```python
ASSEMBLE_PAYLOAD = os.path.join(REPO_ROOT, 'scripts', 'assemble-storage-payload.py')
SAMPLE_PROGRESS = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-progress.json')

@test('assemble-payload: produces valid JSON')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'Failed: {result.stderr}'
    payload = json.loads(result.stdout)
    assert payload['run_id'] == 12345
    assert payload['repo'] == 'myorg/myrepo'
    assert payload['conclusion'] == 'failure'

@test('assemble-payload: extracts phases')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert len(payload['phases']) == 2
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine['tests_failed'] == 2
    assert len(engine['failed_tests']) == 2
    assert 'FooTest.testBar' in engine['failed_tests']

@test('assemble-payload: extracts flaky tests')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine['flaky_tests'] == ['FooTest.testBar']

@test('assemble-payload: extracts heal events')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert len(payload['heal_events']) == 1
    assert payload['heal_events'][0]['class'] == 'corrupt_jar'
    assert payload['heal_events'][0]['phase'] == 'engine'

@test('assemble-payload: computes duration')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert payload['duration_s'] == 2700
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'assemble|FAIL'`
Expected: 5 FAILs

- [ ] **Step 4: Implement assemble-storage-payload.py**

```python
#!/usr/bin/env python3
"""
assemble-storage-payload.py — transform dashboard progress into storage flush payload.

Reads the dashboard progress JSON and produces the storage flush payload
schema defined in backends/storage/INTERFACE.md.

Usage:
  python3 scripts/assemble-storage-payload.py --progress /tmp/progress.json --finished 2026-11-30T10:45:00Z
"""

import argparse
import json
import sys
from datetime import datetime


def assemble(progress_data, finished_time):
    current = progress_data.get('current', {})
    if not current:
        return None

    started = current.get('started', '')
    duration_s = 0
    if started and finished_time:
        try:
            t_start = datetime.fromisoformat(started.replace('Z', '+00:00'))
            t_end = datetime.fromisoformat(finished_time.replace('Z', '+00:00'))
            duration_s = int((t_end - t_start).total_seconds())
        except (ValueError, TypeError):
            duration_s = sum(p.get('duration_s', 0) for p in current.get('phases', []))

    phases_raw = current.get('phases', [])
    conclusion = 'success'
    for p in phases_raw:
        if p.get('status') == 'failure':
            conclusion = 'failure'
            break

    phases = []
    all_heal_events = []
    for p in phases_raw:
        stats = p.get('stats', {})
        test_errors = stats.get('test_errors', [])
        failed_tests = [e['test'] for e in test_errors if isinstance(e, dict) and 'test' in e]
        flaky_count = stats.get('tests_flaky', 0)
        flaky_tests = failed_tests[:flaky_count] if flaky_count > 0 else []

        phases.append({
            'name': p['name'],
            'status': p.get('status', 'unknown'),
            'duration_s': p.get('duration_s', 0),
            'tests_run': stats.get('tests_run', p.get('tests_run', 0)),
            'tests_failed': stats.get('tests_failed', p.get('tests_failed', 0)),
            'tests_skipped': stats.get('tests_skipped', p.get('tests_skipped', 0)),
            'failed_tests': failed_tests,
            'flaky_tests': flaky_tests,
        })

        for he in stats.get('heal_events', []):
            all_heal_events.append({
                'phase': p['name'],
                'class': he.get('class', ''),
                'target': he.get('target', ''),
                'result': he.get('result', ''),
                'retry_outcome': he.get('retry_outcome', ''),
            })

    return {
        'run_id': current.get('run_id', 0),
        'repo': current.get('repo', ''),
        'commit': current.get('commit', ''),
        'branch': current.get('branch', ''),
        'started': started,
        'finished': finished_time,
        'duration_s': duration_s,
        'conclusion': conclusion,
        'build_mode': current.get('build_mode', current.get('test_mode', 'full')),
        'phases': phases,
        'heal_events': all_heal_events,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--progress', required=True, help='Path to progress JSON')
    parser.add_argument('--finished', required=True, help='ISO-8601 finish time')
    args = parser.parse_args()

    with open(args.progress) as f:
        progress = json.load(f)

    payload = assemble(progress, args.finished)
    if payload is None:
        print('{}')
        return

    print(json.dumps(payload))


if __name__ == '__main__':
    main()
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'assemble|FAIL'`
Expected: 5 PASSes, no FAILs

- [ ] **Step 6: Commit**

```bash
git add scripts/assemble-storage-payload.py tests/test-ci-scripts.py tests/fixtures/sample-progress.json
git commit -m "feat: add assemble-storage-payload.py Refs #20"
```

### Task 4: Turso shell backend (turso/backend.sh)

**Files:**
- Create: `scripts/backends/storage/turso/backend.sh`

**Interfaces:**
- Consumes: `OVERUNITY_STORAGE_URL`, `OVERUNITY_STORAGE_TOKEN` env vars
- Produces: Same 4 functions as `none/backend.sh` — curl wrappers to
  the shared Turso Worker

- [ ] **Step 1: Write tests for turso backend**

Add to `tests/test-ci-scripts.py`:

```python
STORAGE_TURSO = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'turso', 'backend.sh')

@test('storage: turso backend sources without error')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_TURSO}'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'source failed: {result.stderr}'

@test('storage: turso flush gracefully fails without URL')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_TURSO} && storage_flush "{{}}"'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
    )
    assert result.returncode == 0

@test('storage: turso query_builds returns empty without URL')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_TURSO} && storage_query_builds "2026-01-01" 50'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'turso|FAIL'`
Expected: 3 FAILs

- [ ] **Step 3: Create turso/backend.sh**

```bash
#!/usr/bin/env bash
# Turso storage backend — curls the shared Turso Worker.
#
# Required env:
#   OVERUNITY_STORAGE_URL   — Worker URL (e.g. https://storage.myorg.workers.dev)
#   OVERUNITY_STORAGE_TOKEN — write auth token

storage_flush() {
  local body="$1"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X POST "${url}/storage/flush" \
    -H "Authorization: Bearer ${OVERUNITY_STORAGE_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile" > /dev/null || true
  rm -f "$tmpfile"
}

storage_query_builds() {
  local since="$1" limit="${2:-50}"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/storage/builds?since=${since}&limit=${limit}" 2>/dev/null || echo '[]'
}

storage_query_flaky_tests() {
  local window_days="$1"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/storage/flaky-tests?window_days=${window_days}" 2>/dev/null || echo '[]'
}

storage_query_heal_stats() {
  local window_days="$1"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/storage/heal-stats?window_days=${window_days}" 2>/dev/null || echo '[]'
}
```

Make executable: `chmod +x scripts/backends/storage/turso/backend.sh`

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'turso|FAIL'`
Expected: 3 PASSes, no FAILs

- [ ] **Step 5: Commit**

```bash
git add scripts/backends/storage/turso/ tests/test-ci-scripts.py
git commit -m "feat: add turso storage backend shell Refs #20"
```

---

## Batch 3: Shared Turso Worker

### Task 5: Cloudflare Worker with storage routes

**Files:**
- Create: `scripts/backends/turso/worker/src/index.js`
- Create: `scripts/backends/turso/worker/wrangler.toml`
- Create: `scripts/backends/turso/worker/package.json`

**Interfaces:**
- Consumes: HTTP requests from `turso/backend.sh` curl calls
- Produces: SQL queries to Turso via libSQL HTTP API

- [ ] **Step 1: Create package.json**

```json
{
  "name": "overunity-turso-worker",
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

- [ ] **Step 2: Create wrangler.toml**

```toml
name = "overunity-turso"
main = "src/index.js"
compatibility_date = "2024-01-01"

[vars]
TURSO_URL = "libsql://YOUR-DB.turso.io"
# Secrets (set via wrangler secret put):
#   TURSO_AUTH_TOKEN — Turso database auth token
#   WRITE_TOKEN      — overunity storage write auth token
```

- [ ] **Step 3: Create Worker src/index.js**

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

      if (path === '/storage/flush' && request.method === 'POST') {
        return handleFlush(request, env);
      }

      if (path === '/storage/builds' && request.method === 'GET') {
        return handleQueryBuilds(url, env);
      }

      if (path === '/storage/flaky-tests' && request.method === 'GET') {
        return handleQueryFlakyTests(url, env);
      }

      if (path === '/storage/heal-stats' && request.method === 'GET') {
        return handleQueryHealStats(url, env);
      }

      return new Response('Not found', { status: 404, headers: corsHeaders() });
    } catch (e) {
      return jsonResponse({ error: e.message }, 500);
    }
  }
};

async function handleFlush(request, env) {
  const token = request.headers.get('Authorization')?.replace('Bearer ', '');
  if (token !== env.WRITE_TOKEN) {
    return new Response('Unauthorized', { status: 401, headers: corsHeaders() });
  }

  const data = await request.json();
  await ensureTables(env);

  const stmts = [];

  stmts.push({
    sql: `INSERT OR REPLACE INTO builds (run_id, repo, commit_sha, branch, started, finished, duration_s, conclusion, build_mode, total_tests, total_failed, total_heals) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    args: [
      data.run_id, data.repo, data.commit, data.branch,
      data.started, data.finished, data.duration_s, data.conclusion,
      data.build_mode,
      (data.phases || []).reduce((s, p) => s + (p.tests_run || 0), 0),
      (data.phases || []).reduce((s, p) => s + (p.tests_failed || 0), 0),
      (data.heal_events || []).length,
    ],
  });

  for (const phase of (data.phases || [])) {
    stmts.push({
      sql: `INSERT INTO phases (run_id, name, status, duration_s, tests_run, tests_failed, tests_skipped) VALUES (?, ?, ?, ?, ?, ?, ?)`,
      args: [data.run_id, phase.name, phase.status, phase.duration_s || 0, phase.tests_run || 0, phase.tests_failed || 0, phase.tests_skipped || 0],
    });

    for (const test of (phase.failed_tests || [])) {
      const isFlaky = (phase.flaky_tests || []).includes(test) ? 1 : 0;
      stmts.push({
        sql: `INSERT INTO test_failures (run_id, phase, test_name, is_flaky) VALUES (?, ?, ?, ?)`,
        args: [data.run_id, phase.name, test, isFlaky],
      });
    }
  }

  for (const he of (data.heal_events || [])) {
    stmts.push({
      sql: `INSERT INTO heal_events (run_id, phase, class, target, result, retry_outcome) VALUES (?, ?, ?, ?, ?, ?)`,
      args: [data.run_id, he.phase, he.class, he.target || '', he.result, he.retry_outcome || ''],
    });
  }

  await tursoExecute(env, stmts);
  return jsonResponse({ ok: true, rows: stmts.length });
}

async function handleQueryBuilds(url, env) {
  const since = url.searchParams.get('since') || '1970-01-01T00:00:00Z';
  const limit = parseInt(url.searchParams.get('limit') || '50');
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT run_id, repo, commit_sha as commit, branch, started, duration_s, conclusion, total_tests, total_failed, total_heals, (SELECT COUNT(*) FROM phases WHERE phases.run_id = builds.run_id) as phase_count FROM builds WHERE started >= ? ORDER BY started DESC LIMIT ?`,
    args: [since, limit],
  });

  return jsonResponse(result);
}

async function handleQueryFlakyTests(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '30');
  const since = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT tf.test_name, tf.phase, COUNT(*) as occurrences, MAX(b.started) as last_seen, CAST(COUNT(*) AS REAL) / (SELECT COUNT(DISTINCT run_id) FROM builds WHERE started >= ?) as failure_rate FROM test_failures tf JOIN builds b ON tf.run_id = b.run_id WHERE b.started >= ? GROUP BY tf.test_name, tf.phase ORDER BY occurrences DESC LIMIT 50`,
    args: [since, since],
  });

  return jsonResponse(result);
}

async function handleQueryHealStats(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '30');
  const since = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT class, COUNT(*) as total, SUM(CASE WHEN result = 'repaired' THEN 1 ELSE 0 END) as repaired, CAST(SUM(CASE WHEN result = 'repaired' THEN 1 ELSE 0 END) AS REAL) / COUNT(*) as repair_rate, SUM(CASE WHEN result = 'repaired' AND retry_outcome = 'success' THEN 1 ELSE 0 END) as retry_success, CASE WHEN SUM(CASE WHEN result = 'repaired' THEN 1 ELSE 0 END) > 0 THEN CAST(SUM(CASE WHEN result = 'repaired' AND retry_outcome = 'success' THEN 1 ELSE 0 END) AS REAL) / SUM(CASE WHEN result = 'repaired' THEN 1 ELSE 0 END) ELSE 0 END as retry_success_rate FROM heal_events he JOIN builds b ON he.run_id = b.run_id WHERE b.started >= ? GROUP BY class ORDER BY total DESC`,
    args: [since],
  });

  return jsonResponse(result);
}

let tablesCreated = false;

async function ensureTables(env) {
  if (tablesCreated) return;
  const stmts = [
    { sql: `CREATE TABLE IF NOT EXISTS builds (run_id INTEGER PRIMARY KEY, repo TEXT NOT NULL, commit_sha TEXT NOT NULL, branch TEXT NOT NULL, started TEXT NOT NULL, finished TEXT NOT NULL, duration_s INTEGER NOT NULL, conclusion TEXT NOT NULL, build_mode TEXT NOT NULL, total_tests INTEGER, total_failed INTEGER, total_heals INTEGER)` },
    { sql: `CREATE TABLE IF NOT EXISTS phases (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES builds(run_id), name TEXT NOT NULL, status TEXT NOT NULL, duration_s INTEGER, tests_run INTEGER, tests_failed INTEGER, tests_skipped INTEGER)` },
    { sql: `CREATE TABLE IF NOT EXISTS test_failures (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES builds(run_id), phase TEXT NOT NULL, test_name TEXT NOT NULL, is_flaky INTEGER NOT NULL DEFAULT 0)` },
    { sql: `CREATE TABLE IF NOT EXISTS heal_events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES builds(run_id), phase TEXT NOT NULL, class TEXT NOT NULL, target TEXT, result TEXT NOT NULL, retry_outcome TEXT)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_builds_started ON builds(started)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_test_failures_test_name ON test_failures(test_name, run_id)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_heal_events_class ON heal_events(class, run_id)` },
  ];
  await tursoExecute(env, stmts);
  tablesCreated = true;
}

async function tursoExecute(env, stmts) {
  const resp = await fetch(`${env.TURSO_URL}/v3/pipeline`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${env.TURSO_AUTH_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      requests: stmts.map(s => ({
        type: 'execute',
        stmt: { sql: s.sql, args: (s.args || []).map(a => ({ type: typeof a === 'number' ? 'integer' : 'text', value: String(a) })) },
      })).concat([{ type: 'close' }]),
    }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Turso error ${resp.status}: ${text}`);
  }

  return resp.json();
}

async function tursoQuery(env, stmt) {
  const resp = await tursoExecute(env, [stmt]);
  const result = resp.results?.[0]?.response?.result;
  if (!result) return [];

  const cols = result.cols.map(c => c.name);
  return result.rows.map(row =>
    Object.fromEntries(cols.map((col, i) => {
      const val = row[i]?.value;
      if (val === null || val === undefined) return [col, null];
      if (['run_id', 'duration_s', 'total_tests', 'total_failed', 'total_heals', 'phase_count', 'occurrences', 'total', 'repaired', 'retry_success', 'tests_run', 'tests_failed', 'tests_skipped', 'is_flaky'].includes(col)) {
        return [col, parseInt(val)];
      }
      if (['failure_rate', 'repair_rate', 'retry_success_rate'].includes(col)) {
        return [col, parseFloat(val)];
      }
      return [col, val];
    }))
  );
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

- [ ] **Step 4: Commit**

```bash
git add scripts/backends/turso/
git commit -m "feat: add shared Turso Worker with storage routes Refs #20"
```

---

## Batch 4: Reactor Workflow Integration + Docs

### Task 6: Wire storage into reactor.yml + update docs

**Files:**
- Modify: `.github/workflows/reactor.yml:135-151` (add storage outputs to read-config)
- Modify: `.github/workflows/reactor.yml:1162-1310` (add storage flush to finalize)
- Modify: `docs/backends.md` (add storage section)
- Modify: `docs/configuration.md` (add storage config reference)
- Modify: `CLAUDE.md` (update architecture diagram and repository structure)

**Interfaces:**
- Consumes: `OVERUNITY_STORAGE_*` outputs from read-config,
  `assemble-storage-payload.py`, `storage_flush` from turso/backend.sh
- Produces: Storage flush step in the reactor workflow

- [ ] **Step 1: Write test for reactor workflow storage outputs**

Add to `tests/test-ci-scripts.py`:

```python
@test('reactor.yml: storage outputs declared in read-config')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'storage-backend:' in content, 'Missing storage-backend output'
    assert 'OVERUNITY_STORAGE_BACKEND' in content, 'Missing OVERUNITY_STORAGE_BACKEND'

@test('reactor.yml: storage flush step in finalize')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'storage_flush' in content or 'Flush storage' in content, 'Missing storage flush in finalize'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'reactor.*storage|FAIL'`
Expected: 2 FAILs

- [ ] **Step 3: Add storage outputs to read-config job**

In `.github/workflows/reactor.yml`, in the `read-config` job outputs
section (around line 135-151), add:

```yaml
      storage-backend: ${{ steps.config.outputs.OVERUNITY_STORAGE_BACKEND }}
      storage-url: ${{ steps.config.outputs.OVERUNITY_STORAGE_URL }}
      storage-token-secret: ${{ steps.config.outputs.OVERUNITY_STORAGE_TOKEN_SECRET }}
```

- [ ] **Step 4: Add storage flush step to finalize job**

In `.github/workflows/reactor.yml`, in the `finalize` job, after the
"Finalize CI dashboard" step (around line 1231), add:

```yaml
      - name: Flush storage
        if: always() && steps.result.outputs.cancelled != 'true' && needs.read-config.outputs.storage-backend != 'none' && needs.read-config.outputs.storage-backend != ''
        env:
          OVERUNITY_STORAGE_BACKEND: ${{ needs.read-config.outputs.storage-backend }}
          OVERUNITY_STORAGE_URL: ${{ needs.read-config.outputs.storage-url }}
          OVERUNITY_STORAGE_TOKEN: ${{ secrets[needs.read-config.outputs.storage-token-secret] }}
        run: |
          source .overunity/scripts/backends/storage/${OVERUNITY_STORAGE_BACKEND}/backend.sh
          FINISHED=$(date -u +%Y-%m-%dT%H:%M:%SZ)
          source .overunity/scripts/backends/dashboard/${OVERUNITY_DASHBOARD_BACKEND}/backend.sh
          dashboard_read_progress > /tmp/progress.json
          python3 .overunity/scripts/assemble-storage-payload.py \
            --progress /tmp/progress.json --finished "$FINISHED" > /tmp/storage-payload.json
          storage_flush "$(cat /tmp/storage-payload.json)" || true
```

Also add the storage env vars to the finalize job's `env:` block:

```yaml
      OVERUNITY_DASHBOARD_BACKEND: ${{ needs.read-config.outputs.dashboard-backend }}
```

(This is already present — just ensure the storage backend env vars are
also available if needed by the dashboard source step.)

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'reactor.*storage|FAIL'`
Expected: 2 PASSes, no FAILs

- [ ] **Step 6: Update docs/backends.md**

Add a new section `## Storage Backends` after the Events Backends section,
documenting:
- What storage stores (build history, flaky tests, heal stats)
- Interface table (4 functions)
- Turso backend details (shared Worker, deployment instructions)
- None backend
- Relationship to dashboard (independent, different time horizons)

- [ ] **Step 7: Update docs/configuration.md**

Add the `storage:` config section with keys: `backend`, `url`,
`token-secret`.

- [ ] **Step 8: Update CLAUDE.md**

Update the Architecture section to show 4 extension points (add
`Storage Backends`). Update Repository Structure to show
`scripts/backends/storage/` and `scripts/backends/turso/`.

- [ ] **Step 9: Run full test suite**

Run: `python3 tests/test-ci-scripts.py`
Expected: All tests pass (existing + new storage tests)

- [ ] **Step 10: Commit**

```bash
git add .github/workflows/reactor.yml docs/backends.md docs/configuration.md CLAUDE.md tests/test-ci-scripts.py
git commit -m "feat: wire storage backend into reactor workflow and docs Refs #20"
```

---

## References

- [2026-11-30-storage-backend-interface-design.md] — design spec this plan implements
- [scripts/backends/dashboard/INTERFACE.md] — dashboard backend contract (pattern to follow)
- [scripts/backends/events/INTERFACE.md] — events backend contract (pattern to follow)
- [scripts/backends/publish/INTERFACE.md] — publish backend contract (pattern to follow)
- [scripts/backends/dashboard/cloudflare/worker/src/index.js] — precedent Worker
- [scripts/backends/publish/r2/worker/] — precedent Worker deployment
- [scripts/read-config.py:52-80] — config parser to extend
- [.github/workflows/reactor.yml:1162-1310] — finalize job to modify
- [tests/test-ci-scripts.py] — test suite to extend
- [GitHub #20] — Storage backend interface issue
