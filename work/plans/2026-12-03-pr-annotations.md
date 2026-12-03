# PR Annotations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> subagent-driven-development (recommended) or executing-plans to
> implement this plan task-by-task. Each task follows TDD
> (test-driven-development) and uses ide-tooling for structural
> editing. Steps use checkbox (`- [ ]`) syntax for tracking.

**Focal issue:** #32 — GitHub PR annotations — enriched status checks and comments

**Goal:** Add enriched PR comments and GitHub Check Run annotations to
the finalize job, surfacing test results, self-healing events, and
health metrics directly on pull requests.

**Architecture:** A single new script `scripts/annotate-pr.sh` reads the
storage payload JSON (already assembled by finalize), renders a markdown
comment with collapsible detail sections, posts/updates it via `gh pr
comment`, and creates a Check Run via the Checks API. The script is
called from a new finalize step, gated on PR number availability.

**Tech Stack:** Bash (script), Python (test fixtures + comment rendering
helper), `gh` CLI (PR comments), GitHub REST API via `curl` (Checks API)

## Global Constraints

- Annotation failures never fail the build (`continue-on-error: true`)
- Storage payload schema matches `backends/storage/INTERFACE.md`
- Comment marker format: `<!-- overunity-build:$GITHUB_RUN_ID -->`
- All API calls use `set +e` with `::warning::` on failure
- The script is a no-op when `PR_NUMBER` is empty

---

## Batch 1: Core annotation script and comment rendering

### Task 1: Create `scripts/annotate-pr.sh` with comment rendering

**Files:**
- Create: `scripts/annotate-pr.sh`
- Test: `tests/test-annotate-pr.py`

**Interfaces:**
- Consumes: storage payload JSON (schema in `backends/storage/INTERFACE.md`)
- Produces: markdown string to stdout (when called with `--render-only`),
  or posts to GitHub (default mode)

- [ ] **Step 1: Write test fixtures**

Create two fixture files for the test scenarios:

`tests/fixtures/sample-storage-payload-failure.json`:
```json
{
  "run_id": 12345,
  "repo": "myorg/myrepo",
  "commit": "abc1234def5678",
  "branch": "feature-branch",
  "started": "2026-12-03T10:00:00Z",
  "finished": "2026-12-03T10:04:32Z",
  "duration_s": 272,
  "conclusion": "failure",
  "build_mode": "full",
  "failure_class": "test_failure",
  "total_tests": 42,
  "total_failed": 2,
  "total_flaky": 1,
  "total_heals": 1,
  "health_score": 0.920,
  "queue_time": null,
  "setup_time": null,
  "build_time": 130,
  "test_time": 142,
  "artifact_time": null,
  "phases": [
    {
      "name": "platform",
      "level": 0,
      "status": "success",
      "duration_s": 90,
      "failure_class": null,
      "tests_run": 20,
      "tests_failed": 0,
      "tests_flaky": 0,
      "tests_skipped": 1,
      "build_time": 45,
      "test_time": 45,
      "failed_tests": [],
      "flaky_tests": [],
      "test_results": []
    },
    {
      "name": "core-engine",
      "level": 1,
      "status": "failure",
      "duration_s": 100,
      "failure_class": "test_failure",
      "tests_run": 15,
      "tests_failed": 2,
      "tests_flaky": 1,
      "tests_skipped": 0,
      "build_time": 50,
      "test_time": 50,
      "failed_tests": ["com.example.FooTest#testBar", "com.example.BazTest#testQux"],
      "flaky_tests": ["com.example.FooTest#testBar"],
      "test_results": []
    },
    {
      "name": "api-gateway",
      "level": 2,
      "status": "success",
      "duration_s": 82,
      "failure_class": null,
      "tests_run": 7,
      "tests_failed": 0,
      "tests_flaky": 0,
      "tests_skipped": 0,
      "build_time": 35,
      "test_time": 47,
      "failed_tests": [],
      "flaky_tests": [],
      "test_results": []
    }
  ],
  "heal_events": [
    {
      "phase": "platform",
      "error_class": "corrupt_jar",
      "detected": 1,
      "remedy": null,
      "remedy_attempted": 1,
      "remedy_succeeded": 1
    }
  ]
}
```

`tests/fixtures/sample-storage-payload-success.json`:
```json
{
  "run_id": 12346,
  "repo": "myorg/myrepo",
  "commit": "def5678abc1234",
  "branch": "main",
  "started": "2026-12-03T11:00:00Z",
  "finished": "2026-12-03T11:04:00Z",
  "duration_s": 240,
  "conclusion": "success",
  "build_mode": "full",
  "failure_class": null,
  "total_tests": 42,
  "total_failed": 0,
  "total_flaky": 0,
  "total_heals": 0,
  "health_score": 1.000,
  "queue_time": null,
  "setup_time": null,
  "build_time": 120,
  "test_time": 120,
  "artifact_time": null,
  "phases": [
    {
      "name": "platform",
      "level": 0,
      "status": "success",
      "duration_s": 120,
      "failure_class": null,
      "tests_run": 20,
      "tests_failed": 0,
      "tests_flaky": 0,
      "tests_skipped": 1,
      "build_time": 60,
      "test_time": 60,
      "failed_tests": [],
      "flaky_tests": [],
      "test_results": []
    },
    {
      "name": "core-engine",
      "level": 1,
      "status": "success",
      "duration_s": 120,
      "failure_class": null,
      "tests_run": 22,
      "tests_failed": 0,
      "tests_flaky": 0,
      "tests_skipped": 0,
      "build_time": 60,
      "test_time": 60,
      "failed_tests": [],
      "flaky_tests": [],
      "test_results": []
    }
  ],
  "heal_events": []
}
```

- [ ] **Step 2: Write failing tests for comment rendering**

Create `tests/test-annotate-pr.py` following the existing test framework
pattern (custom `@test` decorator, `subprocess.run`):

```python
#!/usr/bin/env python3
"""
Tests for PR annotation script.

Run: python3 tests/test-annotate-pr.py
"""

import json
import os
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
ANNOTATE_SCRIPT = os.path.join(REPO_ROOT, 'scripts', 'annotate-pr.sh')
FIXTURE_FAILURE = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-storage-payload-failure.json')
FIXTURE_SUCCESS = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-storage-payload-success.json')

failures = []

def test(name):
    def decorator(fn):
        try:
            fn()
            print(f'  PASS  {name}')
        except AssertionError as e:
            failures.append(f'{name}: {e}')
            print(f'  FAIL  {name}: {e}')
        except Exception as e:
            failures.append(f'{name}: {e}')
            print(f'  FAIL  {name}: {type(e).__name__}: {e}')
    return decorator


def run_render(payload_path, env_overrides=None):
    """Run annotate-pr.sh in render-only mode and return the markdown output."""
    env = {
        'PR_NUMBER': '42',
        'GITHUB_RUN_ID': '99999',
        'GITHUB_SHA': 'abc1234def5678',
        'GITHUB_REPOSITORY': 'myorg/myrepo',
        'STORAGE_PAYLOAD': payload_path,
        'OVERUNITY_STORAGE_BACKEND': 'none',
        'CI_DASHBOARD_URL': '',
        'RENDER_ONLY': '1',
        'PATH': os.environ.get('PATH', ''),
    }
    if env_overrides:
        env.update(env_overrides)
    result = subprocess.run(
        ['bash', ANNOTATE_SCRIPT],
        capture_output=True, text=True, timeout=10, env=env)
    return result


# ── Comment rendering tests ──────────────────────────────────────

@test('render: failure build has marker comment')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '<!-- overunity-build:99999 -->' in result.stdout

@test('render: failure build shows failed status')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'Failed' in result.stdout

@test('render: failure build shows test counts')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '40 passed' in result.stdout
    assert '2 failed' in result.stdout
    assert '1 flaky' in result.stdout

@test('render: failure build shows test failure details section')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'com.example.FooTest#testBar' in result.stdout
    assert 'com.example.BazTest#testQux' in result.stdout

@test('render: failure build shows heal events section')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'corrupt_jar' in result.stdout
    assert 'Healed' in result.stdout

@test('render: success build shows passed status')
def _():
    result = run_render(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'Passed' in result.stdout

@test('render: success build has no failure details section')
def _():
    result = run_render(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'test failure' not in result.stdout.lower() or 'test failures' not in result.stdout

@test('render: success build has no heal section')
def _():
    result = run_render(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'self-healed' not in result.stdout.lower()
    assert 'corrupt_jar' not in result.stdout

@test('render: no PR number exits cleanly with no output')
def _():
    result = run_render(FIXTURE_SUCCESS, {'PR_NUMBER': ''})
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert result.stdout.strip() == '', f'expected no output, got: {result.stdout}'

@test('render: dashboard link included when URL set')
def _():
    result = run_render(FIXTURE_SUCCESS, {'CI_DASHBOARD_URL': 'https://dash.example.com'})
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'https://dash.example.com' in result.stdout
    assert 'View dashboard' in result.stdout

@test('render: no dashboard link when URL empty')
def _():
    result = run_render(FIXTURE_SUCCESS, {'CI_DASHBOARD_URL': ''})
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'View dashboard' not in result.stdout

@test('render: health score shown')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '0.92' in result.stdout

@test('render: duration formatted as minutes and seconds')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '4m 32s' in result.stdout

@test('render: flaky tests flagged in failure table')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    lines = result.stdout.split('\n')
    foo_line = [l for l in lines if 'FooTest#testBar' in l]
    assert len(foo_line) > 0, 'FooTest#testBar not found'
    assert 'Yes' in foo_line[0], f'flaky flag missing: {foo_line[0]}'

@test('render: collapsible details sections used')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '<details>' in result.stdout
    assert '</details>' in result.stdout

@test('render: missing payload file exits with warning')
def _():
    result = run_render('/nonexistent/payload.json')
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert result.stdout.strip() == '', f'expected no output, got: {result.stdout}'


# ── Main ─────────────────────────────────────────────────────────

if __name__ == '__main__':
    print()
    if failures:
        print(f'\n{len(failures)} FAILED:')
        for f in failures:
            print(f'  {f}')
        sys.exit(1)
    else:
        print('\nAll tests passed.')
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python3 tests/test-annotate-pr.py`
Expected: All tests fail (script doesn't exist yet)

- [ ] **Step 4: Implement `scripts/annotate-pr.sh`**

```bash
#!/usr/bin/env bash
# annotate-pr.sh — post enriched PR comment and Check Run for Overunity builds.
#
# Required env:
#   PR_NUMBER          — PR to annotate (empty = no-op)
#   STORAGE_PAYLOAD    — path to storage payload JSON
#   GITHUB_TOKEN       — for gh CLI and Checks API
#   GITHUB_REPOSITORY  — owner/repo
#   GITHUB_RUN_ID      — workflow run ID (comment marker)
#   GITHUB_SHA         — commit SHA
#
# Optional env:
#   OVERUNITY_STORAGE_BACKEND — if 'none' or empty, skip historical sections
#   CI_DASHBOARD_URL          — include dashboard link if set
#   RENDER_ONLY               — if '1', print markdown to stdout and exit

set -euo pipefail

if [ -z "${PR_NUMBER:-}" ]; then
  exit 0
fi

PAYLOAD_FILE="${STORAGE_PAYLOAD:-}"
if [ ! -f "$PAYLOAD_FILE" ]; then
  echo "::warning::annotate-pr: storage payload not found at $PAYLOAD_FILE"
  exit 0
fi

MARKER="<!-- overunity-build:${GITHUB_RUN_ID} -->"

format_duration() {
  local secs=$1
  local mins=$((secs / 60))
  local rem=$((secs % 60))
  if [ "$mins" -gt 0 ]; then
    echo "${mins}m ${rem}s"
  else
    echo "${rem}s"
  fi
}

render_comment() {
  local payload
  payload=$(cat "$PAYLOAD_FILE")

  local conclusion total_tests total_failed total_flaky total_heals health_score duration_s
  conclusion=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['conclusion'])")
  total_tests=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['total_tests'])")
  total_failed=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['total_failed'])")
  total_flaky=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['total_flaky'])")
  total_heals=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['total_heals'])")
  health_score=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['health_score'])")
  duration_s=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['duration_s'])")

  local passed=$((total_tests - total_failed))
  local duration_fmt
  duration_fmt=$(format_duration "$duration_s")

  local status_icon status_text
  if [ "$conclusion" = "success" ]; then
    status_icon="✅"
    status_text="Passed"
  elif [ "$conclusion" = "cancelled" ]; then
    status_icon="⚠️"
    status_text="Cancelled"
  else
    status_icon="❌"
    status_text="Failed"
  fi

  echo "$MARKER"
  echo "## Overunity Build — ${status_icon} ${status_text}"
  echo ""

  local test_line="**Tests:** ${passed} passed"
  if [ "$total_failed" -gt 0 ]; then
    test_line="${test_line}, ${total_failed} failed"
  fi
  if [ "$total_flaky" -gt 0 ]; then
    test_line="${test_line}, ${total_flaky} flaky"
  fi

  local heal_part=""
  if [ "$total_heals" -gt 0 ]; then
    local heal_word="issue"
    if [ "$total_heals" -gt 1 ]; then heal_word="issues"; fi
    heal_part=" | **Healed:** ${total_heals} infra ${heal_word}"
  fi

  echo "${test_line}${heal_part}"
  echo "**Health:** ${health_score} | **Duration:** ${duration_fmt}"

  if [ -n "${CI_DASHBOARD_URL:-}" ]; then
    echo ""
    echo "[View dashboard →](${CI_DASHBOARD_URL})"
  fi

  if [ "$total_failed" -gt 0 ]; then
    echo ""
    echo "<details>"
    echo "<summary>❌ ${total_failed} test failures</summary>"
    echo ""
    echo "| Phase | Test | Flaky? |"
    echo "|-------|------|--------|"
    echo "$payload" | python3 -c "
import json, sys
data = json.load(sys.stdin)
for phase in data.get('phases', []):
    flaky_set = set(phase.get('flaky_tests', []))
    for test in phase.get('failed_tests', []):
        flaky = 'Yes' if test in flaky_set else 'No'
        print(f'| Level {phase[\"level\"]} — {phase[\"name\"]} | {test} | {flaky} |')
"
    echo ""
    echo "</details>"
  fi

  if [ "$total_heals" -gt 0 ]; then
    echo ""
    echo "<details>"
    local heal_word="issue"
    if [ "$total_heals" -gt 1 ]; then heal_word="issues"; fi
    echo "<summary>🔧 ${total_heals} infrastructure ${heal_word} self-healed</summary>"
    echo ""
    echo "| Phase | Error Class | Outcome |"
    echo "|-------|-------------|---------|"
    echo "$payload" | python3 -c "
import json, sys
data = json.load(sys.stdin)
for h in data.get('heal_events', []):
    outcome = '✅ Healed' if h.get('remedy_succeeded') else '❌ Failed'
    print(f'| {h[\"phase\"]} | {h[\"error_class\"]} | {outcome} |')
"
    echo ""
    echo "</details>"
  fi
}

COMMENT_BODY=$(render_comment)

if [ "${RENDER_ONLY:-}" = "1" ]; then
  echo "$COMMENT_BODY"
  exit 0
fi

set +e

EXISTING_COMMENT_ID=$(gh api "repos/${GITHUB_REPOSITORY}/issues/${PR_NUMBER}/comments" \
  --jq ".[] | select(.body | contains(\"$MARKER\")) | .id" 2>/dev/null | head -1)

if [ -n "$EXISTING_COMMENT_ID" ]; then
  gh api "repos/${GITHUB_REPOSITORY}/issues/comments/${EXISTING_COMMENT_ID}" \
    -X PATCH -f body="$COMMENT_BODY" > /dev/null 2>&1 \
    || echo "::warning::annotate-pr: failed to update PR comment"
else
  gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "$COMMENT_BODY" > /dev/null 2>&1 \
    || echo "::warning::annotate-pr: failed to create PR comment"
fi

set -e
```

- [ ] **Step 5: Make script executable**

Run: `chmod +x scripts/annotate-pr.sh`

- [ ] **Step 6: Run tests to verify they pass**

Run: `python3 tests/test-annotate-pr.py`
Expected: All tests pass

- [ ] **Step 7: Commit**

```bash
git add scripts/annotate-pr.sh tests/test-annotate-pr.py tests/fixtures/sample-storage-payload-failure.json tests/fixtures/sample-storage-payload-success.json
git commit -m "feat: add annotate-pr.sh with comment rendering and tests Refs #32"
```

---

## Batch 2: Check Run creation and reactor.yml integration

### Task 2: Add Check Run creation to `annotate-pr.sh`

**Files:**
- Modify: `scripts/annotate-pr.sh`
- Modify: `tests/test-annotate-pr.py`

**Interfaces:**
- Consumes: storage payload JSON (same as Task 1)
- Produces: GitHub Check Run via Checks API

- [ ] **Step 1: Write failing tests for Check Run payload**

Add to `tests/test-annotate-pr.py`:

```python
def run_check_run_payload(payload_path, env_overrides=None):
    """Run annotate-pr.sh in check-run-payload mode and return the JSON."""
    env = {
        'PR_NUMBER': '42',
        'GITHUB_RUN_ID': '99999',
        'GITHUB_SHA': 'abc1234def5678',
        'GITHUB_REPOSITORY': 'myorg/myrepo',
        'STORAGE_PAYLOAD': payload_path,
        'OVERUNITY_STORAGE_BACKEND': 'none',
        'CI_DASHBOARD_URL': '',
        'CHECK_RUN_PAYLOAD_ONLY': '1',
        'PATH': os.environ.get('PATH', ''),
    }
    if env_overrides:
        env.update(env_overrides)
    result = subprocess.run(
        ['bash', ANNOTATE_SCRIPT],
        capture_output=True, text=True, timeout=10, env=env)
    return result


# ── Check Run payload tests ──────────────────────────────────────

@test('check-run: failure build has correct conclusion')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['conclusion'] == 'failure'

@test('check-run: success build has correct conclusion')
def _():
    result = run_check_run_payload(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['conclusion'] == 'success'

@test('check-run: title contains test counts')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert '42 tests' in data['output']['title']
    assert '2 failed' in data['output']['title'] or 'failed' in data['output']['title']

@test('check-run: annotations present for failures')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    annotations = data['output']['annotations']
    assert len(annotations) == 2, f'expected 2 annotations, got {len(annotations)}'
    assert annotations[0]['annotation_level'] == 'failure'
    assert 'FooTest#testBar' in annotations[0]['message']

@test('check-run: no annotations for success build')
def _():
    result = run_check_run_payload(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert len(data['output']['annotations']) == 0

@test('check-run: name is Overunity Build')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['name'] == 'Overunity Build'
```

- [ ] **Step 2: Run tests to verify new tests fail**

Run: `python3 tests/test-annotate-pr.py`
Expected: New check-run tests fail, comment rendering tests still pass

- [ ] **Step 3: Add Check Run payload generation to `annotate-pr.sh`**

Add this function and integration after `render_comment()` in
`scripts/annotate-pr.sh`:

```bash
build_check_run_payload() {
  local payload
  payload=$(cat "$PAYLOAD_FILE")

  local conclusion total_tests total_failed total_flaky total_heals
  conclusion=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['conclusion'])")
  total_tests=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['total_tests'])")
  total_failed=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['total_failed'])")
  total_flaky=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['total_flaky'])")
  total_heals=$(echo "$payload" | python3 -c "import json,sys; print(json.load(sys.stdin)['total_heals'])")

  local title_parts="${total_tests} tests"
  if [ "$total_failed" -gt 0 ]; then
    title_parts="${title_parts}, ${total_failed} failed"
  fi
  if [ "$total_flaky" -gt 0 ]; then
    title_parts="${title_parts}, ${total_flaky} flaky"
  fi
  if [ "$total_heals" -gt 0 ]; then
    title_parts="${title_parts}, ${total_heals} infra healed"
  fi

  local comment_body
  comment_body=$(render_comment)
  local summary
  summary=$(echo "$comment_body" | grep -v "^<!-- overunity-build:")

  echo "$payload" | python3 -c "
import json, sys

data = json.load(sys.stdin)
annotations = []
for phase in data.get('phases', []):
    for test in phase.get('failed_tests', []):
        annotations.append({
            'path': phase['name'],
            'start_line': 1,
            'end_line': 1,
            'annotation_level': 'failure',
            'message': f'Test failed: {test}',
            'title': f'Test Failure — Level {phase[\"level\"]} ({phase[\"name\"]})'
        })

result = {
    'name': 'Overunity Build',
    'head_sha': '${GITHUB_SHA}',
    'status': 'completed',
    'conclusion': '${conclusion}',
    'output': {
        'title': '${title_parts}',
        'summary': '''$(echo "$summary")''',
        'annotations': annotations
    }
}
print(json.dumps(result))
"
}
```

Then add after the `RENDER_ONLY` guard:

```bash
if [ "${CHECK_RUN_PAYLOAD_ONLY:-}" = "1" ]; then
  build_check_run_payload
  exit 0
fi
```

And after the PR comment posting section, add:

```bash
set +e

CHECK_RUN_JSON=$(build_check_run_payload)
EXISTING_CHECK=$(gh api "repos/${GITHUB_REPOSITORY}/commits/${GITHUB_SHA}/check-runs" \
  --jq '.check_runs[] | select(.name == "Overunity Build") | .id' 2>/dev/null | head -1)

if [ -n "$EXISTING_CHECK" ]; then
  echo "$CHECK_RUN_JSON" | gh api "repos/${GITHUB_REPOSITORY}/check-runs/${EXISTING_CHECK}" \
    -X PATCH --input - > /dev/null 2>&1 \
    || echo "::warning::annotate-pr: failed to update check run"
else
  echo "$CHECK_RUN_JSON" | gh api "repos/${GITHUB_REPOSITORY}/check-runs" \
    -X POST --input - > /dev/null 2>&1 \
    || echo "::warning::annotate-pr: failed to create check run"
fi

set -e
```

- [ ] **Step 4: Run tests to verify all pass**

Run: `python3 tests/test-annotate-pr.py`
Expected: All tests pass (comment rendering + check run payload)

- [ ] **Step 5: Commit**

```bash
git add scripts/annotate-pr.sh tests/test-annotate-pr.py
git commit -m "feat: add Check Run creation to annotate-pr.sh Refs #32"
```

### Task 3: Integrate into reactor.yml

**Files:**
- Modify: `.github/workflows/reactor.yml:4-50` (add `pr_number` input to `workflow_call`)
- Modify: `.github/workflows/reactor.yml:52-114` (add `pr_number` input to `workflow_dispatch`)
- Modify: `.github/workflows/reactor.yml:119-122` (add permissions)
- Modify: `.github/workflows/reactor.yml:1403-1423` (add steps after "Build summary")

**Interfaces:**
- Consumes: `annotate-pr.sh` from Task 1-2
- Produces: PR annotations as a finalize step

- [ ] **Step 1: Add `pr_number` input to `workflow_call` section**

After the `retry_count` input (line 45), add:

```yaml
      pr_number:
        description: "PR number for annotations (auto-detected from PR triggers, manual override for push triggers)"
        type: string
        default: ''
```

- [ ] **Step 2: Add `pr_number` input to `workflow_dispatch` section**

After the `retry_count` input in `workflow_dispatch` (line 113), add:

```yaml
      pr_number:
        description: "PR number for annotations (manual override)"
        type: string
        default: ''
```

- [ ] **Step 3: Add permissions**

Change the permissions block at line 119:

```yaml
permissions:
  contents: write
  packages: read
  actions: write
  pull-requests: write
  checks: write
```

- [ ] **Step 4: Add "Resolve PR number" and "Annotate PR" steps**

After the "Build summary" step (after line 1423) and before "Auto-retry"
(line 1424), add:

```yaml
      - name: Resolve PR number
        id: pr
        if: always()
        run: |
          PR="${{ inputs.pr_number }}"
          if [ -z "$PR" ]; then
            PR="${{ github.event.pull_request.number }}"
          fi
          echo "number=${PR}" >> "$GITHUB_OUTPUT"
      - name: Annotate PR
        if: always() && steps.pr.outputs.number != ''
        env:
          PR_NUMBER: ${{ steps.pr.outputs.number }}
          STORAGE_PAYLOAD: /tmp/storage-payload.json
          OVERUNITY_STORAGE_BACKEND: ${{ needs.read-config.outputs.storage-backend }}
          OVERUNITY_STORAGE_URL: ${{ needs.read-config.outputs.storage-url }}
          OVERUNITY_STORAGE_TOKEN: ${{ secrets[needs.read-config.outputs.storage-token-secret] }}
          CI_DASHBOARD_URL: ${{ needs.read-config.outputs.dashboard-url }}
        run: bash .overunity/scripts/annotate-pr.sh
        continue-on-error: true
```

- [ ] **Step 5: Run existing test suite to verify no regressions**

Run: `python3 tests/test-ci-scripts.py`
Expected: All existing tests pass

- [ ] **Step 6: Validate workflow YAML**

Run: `actionlint .github/workflows/reactor.yml` (if actionlint available)
Expected: No errors

- [ ] **Step 7: Commit**

```bash
git add .github/workflows/reactor.yml
git commit -m "feat: integrate PR annotations into reactor finalize job Refs #32"
```

---

## References

- [2026-12-03-pr-annotations-design.md] — design spec this plan implements
- reactor.yml:1180-1437 — finalize job
- reactor.yml:4-50 — workflow_call inputs
- reactor.yml:52-114 — workflow_dispatch inputs
- reactor.yml:119-122 — permissions block
- scripts/assemble-storage-payload.py — storage payload schema
- scripts/backends/storage/INTERFACE.md — storage query contracts
- scripts/backends/storage/turso/backend.sh — turso query implementation
- scripts/backends/storage/none/backend.sh — no-op backend
- tests/test-ci-scripts.py — existing test framework pattern
- GitHub #32 — focal issue
- GitHub #12 — failure taxonomy (closed, provides structured failure types)
- GitHub #13 — healing telemetry (open, limits heal detail)
