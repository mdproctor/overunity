# Turso Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> subagent-driven-development (recommended) or executing-plans to
> implement this plan task-by-task. Each task follows TDD
> (test-driven-development) and uses ide-tooling for structural
> editing. Steps use checkbox (`- [ ]`) syntax for tracking.

**Focal issue:** #21 — Turso backend — schema, HTTP API integration, archival handling
**Issue group:** #21

**Goal:** Align the Turso storage Worker with the full data model,
enrich the payload assembler, extend providers to emit per-test results,
and add archival handling.

**Architecture:** A Cloudflare Worker proxies to Turso via the libSQL
HTTP pipeline API. Shell functions in `backend.sh` curl the Worker.
`assemble-storage-payload.py` transforms dashboard progress JSON into
the flush payload. Each build provider's `provider_parse_stats` extracts
test data from build logs.

**Tech Stack:** Bash, Python 3, JavaScript (Cloudflare Workers), Turso/libSQL HTTP API

## Global Constraints

- All files are shell scripts, Python, or plain JS — no TypeScript, no bundler
- Provider functions are bash functions wrapping inline `python3 -c` for parsing
- Worker runs on Cloudflare Workers free tier (10ms CPU time per request, no
  persistent connections)
- Test results capped at 500 per phase in the payload
- Turso pipeline API limit: statements must be chunked into batches ≤ 900

---

## Batch 1: Provider test_results enrichment

After this batch: all 6 providers emit `test_results` arrays from
`provider_parse_stats`, the provider INTERFACE.md documents it, the
fixture is updated, and all existing + new tests pass.

### Task 1: Maven provider — emit test_results array

**Files:**
- Modify: `scripts/providers/maven/provider.sh:182-260`
- Test: `tests/test-ci-scripts.py` (new tests at end of file)

**Interfaces:**
- Produces: `provider_parse_stats` returns JSON with `test_results` array.
  Each element: `{"test_name": str, "test_class": str|null, "status": "passed"|"failed"|"skipped"|"flaky", "duration_ms": int|null, "failure_message": str|null}`

- [ ] **Step 1: Write failing test for test_results extraction**

Add to `tests/test-ci-scripts.py`:

```python
# ── Provider test_results tests ──────────────────────────────────

MAVEN_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')

@test('maven: parse_stats emits test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""[INFO] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0
[INFO] 
[INFO] -------------------------------------------------------
[INFO]  T E S T S
[INFO] -------------------------------------------------------
[INFO] Running com.example.FooTest
[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 1.234 s -- in com.example.FooTest
[INFO] Running com.example.bar.BarTest
[INFO] Tests run: 1, Failures: 1, Errors: 0, Skipped: 0, Time elapsed: 0.567 s -- in com.example.bar.BarTest
[ERROR] com.example.bar.BarTest.testQux -- Time elapsed: 0.123 s <<< FAILURE!
AssertionError: expected 3 but was 4
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    assert len(results) == 3, f'Expected 3 test_results, got {len(results)}'
    foo = [r for r in results if 'FooTest' in r['test_name']]
    assert len(foo) == 1
    assert foo[0]['status'] == 'passed'
    assert foo[0]['duration_ms'] == 1234
    assert foo[0]['test_class'] == 'com.example.FooTest'
    bar_fail = [r for r in results if 'testQux' in r['test_name']]
    assert len(bar_fail) == 1
    assert bar_fail[0]['status'] == 'failed'
    assert bar_fail[0]['test_class'] == 'com.example.bar.BarTest'
    assert 'expected 3' in (bar_fail[0].get('failure_message') or '')

@test('maven: test_results uses full dotted name')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.5 s -- in com.example.alpha.FooTest
[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.3 s -- in com.example.beta.FooTest
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    results = stats.get('test_results', [])
    names = [r['test_name'] for r in results]
    assert 'com.example.alpha.FooTest' in names, f'Missing alpha.FooTest: {names}'
    assert 'com.example.beta.FooTest' in names, f'Missing beta.FooTest: {names}'

@test('maven: test_results cap at 500')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        lines = []
        for i in range(600):
            lines.append(f'[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: {0.001 * i:.3f} s -- in com.example.Test{i}')
        f.write('\n'.join(lines))
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    results = stats.get('test_results', [])
    assert len(results) <= 500, f'Expected <= 500, got {len(results)}'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'maven.*test_results'`
Expected: FAIL — `test_results` not in stats

- [ ] **Step 3: Implement test_results extraction in Maven provider**

In `scripts/providers/maven/provider.sh`, extend the `provider_parse_stats`
Python block. After the existing `slowest_tests` section (~line 227), add
test_results extraction. Also fix the test_errors section to use full
dotted names.

The key regex is already there at line 223: `Time elapsed: ([0-9.]+)\s*s\s*.*?--\s*in\s+([\w.]+)`.
This matches class-level lines. For individual test failures, use the
`<<< FAILURE!` lines which have method-level names.

Add this block after the `slowest_tests` try/except:

```python
try:
    test_results = []
    # Collect class-level results (Time elapsed lines)
    class_lines = re.findall(r'Time elapsed:\s+([0-9.]+)\s*s\s*.*?--\s*in\s+([\w.]+)', log)
    failure_set = set()
    # Collect individual failures
    for i, line in enumerate(lines):
        if '<<< FAILURE!' in line or '<<< ERROR!' in line:
            m = re.search(r'\]\s+([\w.]+)\s+--\s+Time elapsed', line)
            if m:
                full_name = m.group(1)
                failure_set.add(full_name)
    # Collect flaky test names
    flaky_set = set()
    for m in re.finditer(r'Run\s+\d+:.*?PASS.*?([\w.]+)', log):
        flaky_set.add(m.group(1))
    # Build results from class-level lines
    error_map = {}
    if 'test_errors' in stats:
        for te in stats.get('test_errors', []):
            error_map[te['test']] = te.get('error', '')
    for duration_s, class_name in class_lines:
        dur_ms = int(float(duration_s) * 1000)
        # Check if any method in this class failed
        class_failures = [f for f in failure_set if f.startswith(class_name + '.') or f == class_name]
        if class_failures:
            for fail_name in class_failures:
                parts = fail_name.rsplit('.', 1)
                tc = parts[0] if len(parts) > 1 else class_name
                status = 'flaky' if fail_name in flaky_set else 'failed'
                msg = error_map.get(fail_name.split('.')[-2] + '.' + fail_name.split('.')[-1], '') if '.' in fail_name else ''
                test_results.append({'test_name': fail_name, 'test_class': tc, 'status': status, 'duration_ms': dur_ms, 'failure_message': msg[:500] if msg else None})
            # Add class as passed if it has non-failure tests too
            # (class line represents the whole class, failures are method-level)
        else:
            test_results.append({'test_name': class_name, 'test_class': class_name, 'status': 'passed', 'duration_ms': dur_ms})
    # Cap at 500: keep all failures, fill with passed sorted by duration desc
    if len(test_results) > 500:
        failures = [r for r in test_results if r['status'] in ('failed', 'flaky')]
        passed = sorted([r for r in test_results if r['status'] == 'passed'], key=lambda x: x.get('duration_ms', 0) or 0, reverse=True)
        test_results = failures + passed[:500 - len(failures)]
    stats['test_results'] = test_results
except Exception: pass
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'maven.*test_results|maven.*dotted'`
Expected: all PASS

- [ ] **Step 5: Verify existing tests still pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures

- [ ] **Step 6: Commit**

```bash
git add scripts/providers/maven/provider.sh tests/test-ci-scripts.py
git commit -m "feat(provider): Maven parse_stats emits test_results array Refs #21"
```

### Task 2: Remaining providers — emit test_results arrays

**Files:**
- Modify: `scripts/providers/npm/provider.sh:83-119`
- Modify: `scripts/providers/gradle/provider.sh:99-134`
- Modify: `scripts/providers/rust/provider.sh:68-91`
- Modify: `scripts/providers/dotnet/provider.sh:96-118`
- Modify: `scripts/providers/custom/provider.sh:84-91`
- Modify: `scripts/providers/INTERFACE.md`
- Test: `tests/test-ci-scripts.py` (new tests)

**Interfaces:**
- Produces: Same `test_results` array as Task 1 for each provider

- [ ] **Step 1: Write failing tests for all 5 providers**

Add to `tests/test-ci-scripts.py`:

```python
NPM_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'npm', 'provider.sh')
GRADLE_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'gradle', 'provider.sh')
RUST_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'rust', 'provider.sh')
DOTNET_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'dotnet', 'provider.sh')
CUSTOM_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'custom', 'provider.sh')

@test('npm: parse_stats emits test_results from Jest')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""  PASS src/utils.test.js
  ✓ adds numbers (5ms)
  ✓ subtracts numbers (2ms)
  FAIL src/api.test.js
  ✕ handles errors (12ms)
    Expected: 200
    Received: 500
Tests:  1 failed, 2 passed, 3 total
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {NPM_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    passed = [r for r in results if r['status'] == 'passed']
    failed = [r for r in results if r['status'] == 'failed']
    assert len(passed) >= 2, f'Expected >=2 passed, got {len(passed)}'
    assert len(failed) >= 1, f'Expected >=1 failed, got {len(failed)}'

@test('gradle: parse_stats emits test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""com.example.FooTest > testAdd() PASSED
com.example.FooTest > testSub() PASSED
com.example.BarTest > testMul() FAILED
3 tests completed, 1 failed
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {GRADLE_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    assert len(results) == 3, f'Expected 3, got {len(results)}'
    failed = [r for r in results if r['status'] == 'failed']
    assert len(failed) == 1
    assert 'BarTest' in failed[0]['test_name']

@test('rust: parse_stats emits test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""test utils::test_add ... ok
test utils::test_sub ... ok
test api::test_handler ... FAILED
test result: FAILED. 2 passed; 1 failed; 0 ignored
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {RUST_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    assert len(results) == 3
    failed = [r for r in results if r['status'] == 'failed']
    assert len(failed) == 1
    assert 'test_handler' in failed[0]['test_name']

@test('dotnet: parse_stats emits test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""  Passed TestAdd [15ms]
  Passed TestSub [8ms]
  Failed TestMul [23ms]
  Error Message:
   Assert.Equal() Failure
Passed!  -  Failed:     1, Passed:     2, Skipped:     0, Total:     3
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {DOTNET_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    assert len(results) == 3
    failed = [r for r in results if r['status'] == 'failed']
    assert len(failed) == 1
    assert failed[0]['duration_ms'] == 23

@test('custom: parse_stats test_results is empty')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write('some build output')
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {CUSTOM_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    # custom provider does not parse test_results — field is absent or empty
    results = stats.get('test_results', [])
    assert len(results) == 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E '(npm|gradle|rust|dotnet|custom).*test_results'`
Expected: FAIL for npm, gradle, rust, dotnet (custom should PASS since it returns `{}`)

- [ ] **Step 3: Implement npm test_results**

In `scripts/providers/npm/provider.sh`, add after the Vitest parsing block (~line 115):

```python
try:
    test_results = []
    # Jest/Vitest: ✓ test name (Xms) or ✕ test name (Xms)
    for m in re.finditer(r'[✓✔]\s+(.+?)\s+\((\d+)\s*m?s\)', log):
        test_results.append({'test_name': m.group(1).strip(), 'test_class': None, 'status': 'passed', 'duration_ms': int(m.group(2))})
    for m in re.finditer(r'[✕✗×]\s+(.+?)(?:\s+\((\d+)\s*m?s\))?$', log, re.MULTILINE):
        dur = int(m.group(2)) if m.group(2) else None
        test_results.append({'test_name': m.group(1).strip(), 'test_class': None, 'status': 'failed', 'duration_ms': dur})
    if test_results:
        if len(test_results) > 500:
            failures = [r for r in test_results if r['status'] == 'failed']
            passed = sorted([r for r in test_results if r['status'] == 'passed'], key=lambda x: x.get('duration_ms') or 0, reverse=True)
            test_results = failures + passed[:500 - len(failures)]
        stats['test_results'] = test_results
except Exception: pass
```

- [ ] **Step 4: Implement gradle test_results**

In `scripts/providers/gradle/provider.sh`, add after build_time parsing (~line 131):

```python
try:
    test_results = []
    # Gradle: ClassName > methodName() PASSED|FAILED
    for m in re.finditer(r'([\w.]+)\s+>\s+(\w+)\(\)\s+(PASSED|FAILED)', log):
        cls = m.group(1)
        method = m.group(2)
        status = 'passed' if m.group(3) == 'PASSED' else 'failed'
        test_results.append({'test_name': f'{cls}.{method}', 'test_class': cls, 'status': status, 'duration_ms': None})
    if test_results:
        if len(test_results) > 500:
            failures = [r for r in test_results if r['status'] == 'failed']
            passed = [r for r in test_results if r['status'] == 'passed']
            test_results = failures + passed[:500 - len(failures)]
        stats['test_results'] = test_results
except Exception: pass
```

- [ ] **Step 5: Implement rust test_results**

In `scripts/providers/rust/provider.sh`, add after warnings parsing (~line 87):

```python
try:
    test_results = []
    for m in re.finditer(r'^test\s+([\w:]+)\s+\.\.\.\s+(ok|FAILED|ignored)', log, re.MULTILINE):
        name = m.group(1)
        raw_status = m.group(2)
        status = 'passed' if raw_status == 'ok' else ('skipped' if raw_status == 'ignored' else 'failed')
        test_results.append({'test_name': name, 'test_class': None, 'status': status, 'duration_ms': None})
    if test_results:
        if len(test_results) > 500:
            failures = [r for r in test_results if r['status'] == 'failed']
            passed = [r for r in test_results if r['status'] == 'passed']
            test_results = failures + passed[:500 - len(failures)]
        stats['test_results'] = test_results
except Exception: pass
```

- [ ] **Step 6: Implement dotnet test_results**

In `scripts/providers/dotnet/provider.sh`, add after tests parsing (~line 114):

```python
try:
    test_results = []
    for m in re.finditer(r'^\s+(Passed|Failed)\s+(\S+)\s+\[(\d+)ms\]', log, re.MULTILINE):
        status = 'passed' if m.group(1) == 'Passed' else 'failed'
        test_results.append({'test_name': m.group(2), 'test_class': None, 'status': status, 'duration_ms': int(m.group(3))})
    if test_results:
        if len(test_results) > 500:
            failures = [r for r in test_results if r['status'] == 'failed']
            passed = sorted([r for r in test_results if r['status'] == 'passed'], key=lambda x: x.get('duration_ms') or 0, reverse=True)
            test_results = failures + passed[:500 - len(failures)]
        stats['test_results'] = test_results
except Exception: pass
```

- [ ] **Step 7: Run tests to verify all pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E '(npm|gradle|rust|dotnet|custom).*test_results'`
Expected: all PASS

- [ ] **Step 8: Update INTERFACE.md**

Add `test_results` to the `provider_parse_stats` return schema in
`scripts/providers/INTERFACE.md` after the existing JSON example (~line 72):

```markdown
  "test_results": [
    {"test_name": "com.example.FooTest.testBar", "test_class": "com.example.FooTest",
     "status": "passed", "duration_ms": 1234},
    {"test_name": "com.example.FooTest.testBaz", "test_class": "com.example.FooTest",
     "status": "failed", "duration_ms": 567,
     "failure_message": "AssertionError: expected 3 but was 4"}
  ]
```

Add after the JSON block:

```markdown
`test_results` is optional. Each element has: `test_name` (string, required),
`test_class` (string or null), `status` (`passed`|`failed`|`skipped`|`flaky`),
`duration_ms` (integer or null), `failure_message` (string or null, max 500
chars). Capped at 500 results per invocation — keep all failures, fill with
passed tests sorted by duration descending.
```

- [ ] **Step 9: Verify full test suite**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures

- [ ] **Step 10: Commit**

```bash
git add scripts/providers/ tests/test-ci-scripts.py
git commit -m "feat(provider): all providers emit test_results arrays Refs #21"
```

---

## Batch 2: Payload assembly enrichment

After this batch: `assemble-storage-payload.py` extracts timing
breakdowns, failure classes, test_results, enriched heal_events, and
health_score. The sample fixture reflects the runtime data structure.

### Task 3: Update sample-progress.json fixture

**Files:**
- Modify: `tests/fixtures/sample-progress.json`

**Interfaces:**
- Produces: fixture with top-level phase fields (`timing_breakdown`,
  `failure_class`, `self_healing`, `test_results`, `tests_flaky`)
  matching the runtime data path from `update-progress.sh`

- [ ] **Step 1: Update fixture to match runtime data structure**

The current fixture uses nested `stats` structure — the runtime merges
stats at the phase top level via `p.update(stats)`. Replace
`tests/fixtures/sample-progress.json`:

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
        "tests_flaky": 0,
        "test_errors": [],
        "timing_breakdown": {"build_time": 60, "test_time": 60},
        "test_results": [
          {"test_name": "com.example.PlatformTest.testInit", "test_class": "com.example.PlatformTest", "status": "passed", "duration_ms": 234}
        ]
      },
      {
        "name": "engine",
        "status": "failure",
        "duration_s": 240,
        "tests_run": 2000,
        "tests_failed": 2,
        "tests_skipped": 5,
        "tests_flaky": 1,
        "failure_class": "test_failure",
        "test_errors": [
          {"test": "FooTest.testBar", "error": "AssertionError"},
          {"test": "BazTest.testQux", "error": "NullPointerException"}
        ],
        "self_healing": {
          "result": "success",
          "classes": ["corrupt_jar"],
          "corrupt_jars_deleted": 1,
          "retries": 1
        },
        "timing_breakdown": {"build_time": 120, "test_time": 120},
        "test_results": [
          {"test_name": "com.example.FooTest.testBar", "test_class": "com.example.FooTest", "status": "flaky", "duration_ms": 1234, "failure_message": "AssertionError"},
          {"test_name": "com.example.BazTest.testQux", "test_class": "com.example.BazTest", "status": "failed", "duration_ms": 567, "failure_message": "NullPointerException"},
          {"test_name": "com.example.EngineTest.testRun", "test_class": "com.example.EngineTest", "status": "passed", "duration_ms": 890}
        ]
      }
    ]
  },
  "history": []
}
```

- [ ] **Step 2: Verify existing assemble tests still pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep assemble`
Expected: existing tests may need updating — `failed_tests` extraction
uses `stats.test_errors` path which is now at the phase top level.
If tests fail, update `assemble-storage-payload.py` in the next task.

- [ ] **Step 3: Commit**

```bash
git add tests/fixtures/sample-progress.json
git commit -m "fix(test): update sample-progress fixture to match runtime data path Refs #21"
```

### Task 4: Enrich assemble-storage-payload.py

**Files:**
- Modify: `scripts/assemble-storage-payload.py`
- Test: `tests/test-ci-scripts.py` (new tests + update existing)

**Interfaces:**
- Consumes: dashboard progress JSON with top-level phase fields
- Produces: flush payload with enriched phases, heal_events, timing, health_score

- [ ] **Step 1: Write failing tests for enriched payload**

Add to `tests/test-ci-scripts.py`:

```python
@test('assemble-payload: extracts timing breakdown')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine.get('build_time') == 120, f"build_time: {engine.get('build_time')}"
    assert engine.get('test_time') == 120
    assert payload.get('build_time') == 180  # 60 + 120
    assert payload.get('test_time') == 180   # 60 + 120

@test('assemble-payload: extracts failure_class')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine.get('failure_class') == 'test_failure'
    assert payload.get('failure_class') == 'test_failure'

@test('assemble-payload: computes health_score')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert 'health_score' in payload
    # 0.6 * (1 - 2/2500) + 0.3 * (1/1) + 0.1 * 1.0 ≈ 0.999
    assert 0.9 < payload['health_score'] <= 1.0, f"health_score: {payload['health_score']}"

@test('assemble-payload: extracts test_results')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert 'test_results' in engine, f'Missing test_results in engine phase'
    assert len(engine['test_results']) == 3

@test('assemble-payload: extracts phase level index')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    platform = [p for p in payload['phases'] if p['name'] == 'platform'][0]
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert platform.get('level') == 0
    assert engine.get('level') == 1

@test('assemble-payload: enriched heal_events from self_healing')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert len(payload['heal_events']) == 1
    he = payload['heal_events'][0]
    assert he['error_class'] == 'corrupt_jar'
    assert he['phase'] == 'engine'
    assert he['remedy_succeeded'] == 1
    assert he['remedy_attempted'] == 1

@test('assemble-payload: total_flaky aggregation')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert payload.get('total_flaky') == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'timing|failure_class|health_score|test_results|level|heal_events.*self|total_flaky'`
Expected: FAIL

- [ ] **Step 3: Implement enriched assemble function**

Rewrite `scripts/assemble-storage-payload.py`'s `assemble()` function.
Keep the existing structure, add new field extraction:

```python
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
    total_tests = 0
    total_failed = 0
    total_flaky = 0
    total_build_time = 0
    total_test_time = 0
    failure_classes = {}

    for i, p in enumerate(phases_raw):
        tests_run = p.get('tests_run', 0)
        tests_failed = p.get('tests_failed', 0)
        tests_flaky = p.get('tests_flaky', 0)
        tests_skipped = p.get('tests_skipped', 0)
        total_tests += tests_run
        total_failed += tests_failed
        total_flaky += tests_flaky

        # Timing breakdown
        tb = p.get('timing_breakdown', {})
        build_time = tb.get('build_time')
        test_time = tb.get('test_time')
        if build_time is not None:
            total_build_time += build_time
        if test_time is not None:
            total_test_time += test_time

        # Failure class
        fc = p.get('failure_class', '')
        if fc:
            failure_classes[fc] = failure_classes.get(fc, 0) + 1

        # Test errors → failed_tests / flaky_tests (backward compat)
        test_errors = p.get('test_errors', [])
        if not test_errors:
            stats = p.get('stats', {})
            test_errors = stats.get('test_errors', [])
        failed_tests = [e['test'] for e in test_errors if isinstance(e, dict) and 'test' in e]
        flaky_count = tests_flaky
        flaky_tests_list = failed_tests[:flaky_count] if flaky_count > 0 else []

        phase_data = {
            'name': p['name'],
            'level': i,
            'status': p.get('status', 'unknown'),
            'duration_s': p.get('duration_s', 0),
            'failure_class': fc or None,
            'tests_run': tests_run,
            'tests_failed': tests_failed,
            'tests_flaky': tests_flaky,
            'tests_skipped': tests_skipped,
            'build_time': build_time,
            'test_time': test_time,
            'failed_tests': failed_tests,
            'flaky_tests': flaky_tests_list,
            'test_results': p.get('test_results', []),
        }
        phases.append(phase_data)

        # Heal events from self_healing
        sh = p.get('self_healing', {})
        if sh and 'result' in sh:
            classes = sh.get('classes', [])
            result = sh.get('result', '')
            for cls in classes:
                all_heal_events.append({
                    'phase': p['name'],
                    'error_class': cls,
                    'detected': 1,
                    'remedy': None,
                    'remedy_attempted': 1,
                    'remedy_succeeded': 1 if result == 'success' else 0,
                })

    # Dominant failure class
    dominant_fc = None
    if failure_classes:
        dominant_fc = max(failure_classes, key=failure_classes.get)

    # Health score
    test_pass_rate = 1.0 if total_tests == 0 else 1.0 - (total_failed / total_tests)
    heals_succeeded = sum(1 for h in all_heal_events if h['remedy_succeeded'])
    total_heals = len(all_heal_events)
    heal_success_rate = 1.0 if total_heals == 0 else heals_succeeded / total_heals
    no_infra_failures = 0.0 if any(
        p.get('failure_class') == 'infra_failure' for p in phases
    ) else 1.0
    health_score = round(0.6 * test_pass_rate + 0.3 * heal_success_rate + 0.1 * no_infra_failures, 3)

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
        'failure_class': dominant_fc,
        'total_tests': total_tests,
        'total_failed': total_failed,
        'total_flaky': total_flaky,
        'total_heals': total_heals,
        'health_score': health_score,
        'queue_time': None,
        'setup_time': None,
        'build_time': total_build_time if total_build_time > 0 else None,
        'test_time': total_test_time if total_test_time > 0 else None,
        'artifact_time': None,
        'phases': phases,
        'heal_events': all_heal_events,
    }
```

- [ ] **Step 4: Update existing tests that break with fixture change**

The existing test `assemble-payload: extracts heal events` checks
`payload['heal_events'][0]['class']` — the enriched field is now
`error_class`. Update:

```python
# In the existing test:
assert payload['heal_events'][0]['error_class'] == 'corrupt_jar'
```

- [ ] **Step 5: Run full test suite**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures

- [ ] **Step 6: Commit**

```bash
git add scripts/assemble-storage-payload.py tests/test-ci-scripts.py tests/fixtures/sample-progress.json
git commit -m "feat(storage): enrich payload with timing, test_results, health_score Refs #21"
```

---

## Batch 3: Worker — schema, flush, queries, archival

After this batch: the Worker has the full schema, enriched flush handler
with chunking, updated query handlers with hybrid type coercion, and
archival auto-unarchive.

### Task 5: Worker — schema, type mapping, and flush handler

**Files:**
- Modify: `scripts/backends/turso/worker/src/index.js`
- Modify: `scripts/backends/turso/worker/wrangler.toml`

**Interfaces:**
- Consumes: enriched flush payload from Task 4
- Produces: Worker with `/storage/flush`, `/storage/builds`,
  `/storage/flaky-tests`, `/storage/heal-stats` endpoints

- [ ] **Step 1: Rewrite ensureTables with new schema**

Replace the `ensureTables` function in `index.js` with the new schema
from the spec. Use `CREATE TABLE IF NOT EXISTS` for all tables. Add
one-time migration: check for `test_failures` table and DROP it.

```javascript
let tablesCreated = false;

async function ensureTables(env) {
  if (tablesCreated) return;
  const stmts = [
    { sql: "SELECT name FROM sqlite_master WHERE type='table' AND name='test_failures'" },
  ];
  const checkResult = await tursoExecute(env, stmts);
  const hasOldTable = checkResult.results?.[0]?.response?.result?.rows?.length > 0;
  
  const ddl = [];
  if (hasOldTable) {
    ddl.push({ sql: 'DROP TABLE IF EXISTS test_failures' });
  }
  ddl.push(
    { sql: `CREATE TABLE IF NOT EXISTS builds (run_id INTEGER PRIMARY KEY, repo TEXT NOT NULL, commit TEXT NOT NULL, branch TEXT NOT NULL, started TEXT NOT NULL, finished TEXT NOT NULL, duration_s REAL, conclusion TEXT NOT NULL, build_mode TEXT, failure_class TEXT, total_tests INTEGER, total_failed INTEGER, total_flaky INTEGER, total_heals INTEGER, health_score REAL, queue_time REAL, setup_time REAL, build_time REAL, test_time REAL, artifact_time REAL)` },
    { sql: `CREATE TABLE IF NOT EXISTS phases (run_id INTEGER NOT NULL REFERENCES builds(run_id), name TEXT NOT NULL, level INTEGER, status TEXT NOT NULL, duration_s REAL, failure_class TEXT, tests_run INTEGER, tests_failed INTEGER, tests_flaky INTEGER, build_time REAL, test_time REAL, PRIMARY KEY (run_id, name))` },
    { sql: `CREATE TABLE IF NOT EXISTS test_results (run_id INTEGER NOT NULL, phase TEXT NOT NULL, test_name TEXT NOT NULL, test_class TEXT, status TEXT NOT NULL, duration_ms INTEGER, is_flaky INTEGER NOT NULL DEFAULT 0, failure_message TEXT, PRIMARY KEY (run_id, phase, test_name))` },
    { sql: `CREATE TABLE IF NOT EXISTS heal_events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, phase TEXT NOT NULL, error_class TEXT NOT NULL, detected INTEGER NOT NULL DEFAULT 1, pattern_matched TEXT, remedy TEXT, remedy_attempted INTEGER NOT NULL DEFAULT 0, remedy_succeeded INTEGER NOT NULL DEFAULT 0, detect_time_ms INTEGER, repair_time_ms INTEGER, ts TEXT)` },
    { sql: `CREATE TABLE IF NOT EXISTS flaky_tests (test_name TEXT PRIMARY KEY, test_class TEXT, flake_count INTEGER NOT NULL DEFAULT 0, last_seen TEXT)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_builds_started ON builds(started)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_builds_repo ON builds(repo)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_phases_run_id ON phases(run_id)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_test_results_run_phase ON test_results(run_id, phase)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_test_results_name ON test_results(test_name)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_heal_events_run_id ON heal_events(run_id)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_heal_events_class ON heal_events(error_class)` },
  );
  await tursoExecute(env, ddl);
  tablesCreated = true;
}
```

- [ ] **Step 2: Fix tursoExecuteRaw type mapping**

Rename existing `tursoExecute` to `tursoExecuteRaw`. Fix the arg type
mapping to handle floats and nulls:

```javascript
async function tursoExecuteRaw(env, stmts) {
  const resp = await fetch(`${env.TURSO_URL}/v3/pipeline`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${env.TURSO_AUTH_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      requests: stmts.map(s => ({
        type: 'execute',
        stmt: {
          sql: s.sql,
          args: (s.args || []).map(a => ({
            type: a === null || a === undefined ? 'null'
                : typeof a === 'number' ? (Number.isInteger(a) ? 'integer' : 'float')
                : 'text',
            value: a === null || a === undefined ? null : String(a),
          })),
        },
      })).concat([{ type: 'close' }]),
    }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Turso error ${resp.status}: ${text}`);
  }

  return resp.json();
}
```

- [ ] **Step 3: Add archival handling wrapper**

Create the new `tursoExecute` that wraps `tursoExecuteRaw`:

```javascript
async function tursoExecute(env, stmts) {
  try {
    return await tursoExecuteRaw(env, stmts);
  } catch (e) {
    if (e.message && (e.message.includes('archived') || e.message.includes('ARCHIVED'))) {
      await unarchiveDatabase(env);
      return await tursoExecuteRaw(env, stmts);
    }
    throw e;
  }
}

async function unarchiveDatabase(env) {
  const resp = await fetch(
    `https://api.turso.tech/v1/organizations/${env.TURSO_ORG}/databases/${env.TURSO_DB_NAME}/unarchive`,
    {
      method: 'POST',
      headers: { 'Authorization': `Bearer ${env.TURSO_PLATFORM_TOKEN}` },
    }
  );
  if (!resp.ok) {
    throw new Error(`Unarchive failed: ${resp.status}`);
  }
  for (let i = 0; i < 4; i++) {
    await new Promise(r => setTimeout(r, 2000 * Math.pow(2, i)));
    try {
      await tursoExecuteRaw(env, [{ sql: 'SELECT 1' }]);
      return;
    } catch (_) {}
  }
  throw new Error('Database did not become available after unarchive');
}
```

- [ ] **Step 4: Rewrite handleFlush with chunked pipeline**

Replace `handleFlush` with the new implementation. Build statements in
segments: core (builds + phases), test_results (chunked in sub-batches
of 900), heal + flaky.

```javascript
async function handleFlush(request, env) {
  const token = request.headers.get('Authorization')?.replace('Bearer ', '');
  if (token !== env.WRITE_TOKEN) {
    return new Response('Unauthorized', { status: 401, headers: corsHeaders() });
  }

  const data = await request.json();
  if (!data.run_id || !data.repo) {
    return jsonResponse({ error: 'schema_mismatch', detail: 'Missing required field: run_id or repo' }, 400);
  }
  await ensureTables(env);

  // Segment 1: core data (builds + phases)
  const core = [
    { sql: 'BEGIN' },
    { sql: 'DELETE FROM test_results WHERE run_id = ?', args: [data.run_id] },
    { sql: 'DELETE FROM heal_events WHERE run_id = ?', args: [data.run_id] },
    { sql: 'DELETE FROM phases WHERE run_id = ?', args: [data.run_id] },
    { sql: 'DELETE FROM builds WHERE run_id = ?', args: [data.run_id] },
    {
      sql: `INSERT INTO builds (run_id, repo, commit, branch, started, finished, duration_s, conclusion, build_mode, failure_class, total_tests, total_failed, total_flaky, total_heals, health_score, queue_time, setup_time, build_time, test_time, artifact_time) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      args: [
        data.run_id, data.repo, data.commit, data.branch,
        data.started, data.finished, data.duration_s, data.conclusion,
        data.build_mode || null, data.failure_class || null,
        data.total_tests || 0, data.total_failed || 0,
        data.total_flaky || 0, data.total_heals || 0,
        data.health_score ?? null, data.queue_time ?? null,
        data.setup_time ?? null, data.build_time ?? null,
        data.test_time ?? null, data.artifact_time ?? null,
      ],
    },
  ];

  for (const phase of (data.phases || [])) {
    core.push({
      sql: `INSERT INTO phases (run_id, name, level, status, duration_s, failure_class, tests_run, tests_failed, tests_flaky, build_time, test_time) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      args: [
        data.run_id, phase.name, phase.level ?? null,
        phase.status, phase.duration_s || 0,
        phase.failure_class || null,
        phase.tests_run || 0, phase.tests_failed || 0,
        phase.tests_flaky || 0,
        phase.build_time ?? null, phase.test_time ?? null,
      ],
    });
  }

  core.push({ sql: 'COMMIT' });
  await tursoExecute(env, core);

  // Segment 2: test results (chunked)
  const testStmts = [];
  for (const phase of (data.phases || [])) {
    for (const tr of (phase.test_results || [])) {
      testStmts.push({
        sql: `INSERT INTO test_results (run_id, phase, test_name, test_class, status, duration_ms, is_flaky, failure_message) VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
        args: [
          data.run_id, phase.name, tr.test_name,
          tr.test_class || null, tr.status,
          tr.duration_ms ?? null,
          tr.status === 'flaky' ? 1 : (tr.is_flaky ? 1 : 0),
          tr.failure_message || null,
        ],
      });
    }
  }

  for (let i = 0; i < testStmts.length; i += 900) {
    const batch = testStmts.slice(i, i + 900);
    await tursoExecute(env, batch);
  }

  // Segment 3: heal events + flaky upserts
  const healStmts = [];
  for (const he of (data.heal_events || [])) {
    healStmts.push({
      sql: `INSERT INTO heal_events (run_id, phase, error_class, detected, pattern_matched, remedy, remedy_attempted, remedy_succeeded, detect_time_ms, repair_time_ms, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      args: [
        data.run_id, he.phase, he.error_class,
        he.detected ?? 1, he.pattern_matched || null,
        he.remedy || null, he.remedy_attempted ?? 0,
        he.remedy_succeeded ?? 0,
        he.detect_time_ms ?? null, he.repair_time_ms ?? null,
        he.ts || null,
      ],
    });
  }

  // Flaky upserts — only for flaky tests
  for (const phase of (data.phases || [])) {
    for (const tr of (phase.test_results || [])) {
      if (tr.status === 'flaky' || tr.is_flaky) {
        healStmts.push({
          sql: `INSERT INTO flaky_tests (test_name, test_class, flake_count, last_seen) VALUES (?, ?, 1, ?) ON CONFLICT(test_name) DO UPDATE SET flake_count = flake_count + 1, last_seen = ?, test_class = COALESCE(?, test_class)`,
          args: [tr.test_name, tr.test_class || null, data.started, data.started, tr.test_class || null],
        });
      }
    }
  }

  if (healStmts.length > 0) {
    await tursoExecute(env, healStmts);
  }

  return jsonResponse({ ok: true, phases: (data.phases || []).length });
}
```

- [ ] **Step 5: Update tursoQuery with hybrid type coercion**

Replace the existing `tursoQuery` function:

```javascript
const COMPUTED_INT_COLS = new Set([
  'phase_count', 'total', 'repaired', 'retry_success',
]);
const COMPUTED_FLOAT_COLS = new Set([
  'repair_rate', 'retry_success_rate', 'flake_rate',
]);

async function tursoQuery(env, stmt) {
  const resp = await tursoExecute(env, [stmt]);
  const result = resp.results?.[0]?.response?.result;
  if (!result) return [];

  const cols = result.cols.map(c => ({ name: c.name, type: c.decltype }));
  return result.rows.map(row =>
    Object.fromEntries(cols.map((col, i) => {
      const val = row[i]?.value;
      if (val === null || val === undefined) return [col.name, null];
      if (col.type === 'INTEGER') return [col.name, parseInt(val)];
      if (col.type === 'REAL') return [col.name, parseFloat(val)];
      if (COMPUTED_INT_COLS.has(col.name)) return [col.name, parseInt(val)];
      if (COMPUTED_FLOAT_COLS.has(col.name)) return [col.name, parseFloat(val)];
      return [col.name, val];
    }))
  );
}
```

- [ ] **Step 6: Update query handlers**

Update `/storage/builds` SELECT:

```javascript
async function handleQueryBuilds(url, env) {
  const since = url.searchParams.get('since') || '1970-01-01T00:00:00Z';
  const limit = parseInt(url.searchParams.get('limit') || '50');
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT run_id, repo, commit, branch, started, duration_s, conclusion, failure_class, health_score, total_tests, total_failed, total_flaky, total_heals, build_time, test_time, (SELECT COUNT(*) FROM phases WHERE phases.run_id = builds.run_id) as phase_count FROM builds WHERE started >= ? ORDER BY started DESC LIMIT ?`,
    args: [since, limit],
  });

  return jsonResponse(result);
}
```

Update `/storage/flaky-tests`:

```javascript
async function handleQueryFlakyTests(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '30');
  const since = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT test_name, test_class, flake_count, last_seen, CAST(flake_count AS REAL) / (SELECT COUNT(DISTINCT run_id) FROM builds WHERE started >= ?) as flake_rate FROM flaky_tests WHERE last_seen >= ? ORDER BY flake_count DESC LIMIT 50`,
    args: [since, since],
  });

  return jsonResponse(result);
}
```

Update `/storage/heal-stats`:

```javascript
async function handleQueryHealStats(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '30');
  const since = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT error_class, COUNT(*) as total, SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) as repaired, CAST(SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) AS REAL) / COUNT(*) as repair_rate, SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) as retry_success, CASE WHEN SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) > 0 THEN CAST(SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) AS REAL) / SUM(CASE WHEN remedy_attempted = 1 THEN 1 ELSE 0 END) ELSE 0 END as retry_success_rate FROM heal_events WHERE run_id IN (SELECT run_id FROM builds WHERE started >= ?) GROUP BY error_class ORDER BY total DESC`,
    args: [since],
  });

  return jsonResponse(result);
}
```

- [ ] **Step 7: Update wrangler.toml**

```toml
[vars]
TURSO_URL = "libsql://YOUR-DB.turso.io"
TURSO_ORG = "your-org"
TURSO_DB_NAME = "your-db-name"
# Secrets (set via wrangler secret put):
#   TURSO_AUTH_TOKEN    — Turso database auth token
#   TURSO_PLATFORM_TOKEN — Turso Platform API token (for unarchive)
#   WRITE_TOKEN         — overunity storage write auth token
```

- [ ] **Step 8: Run full test suite**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures (Worker changes don't affect local tests, but
verify nothing broke)

- [ ] **Step 9: Commit**

```bash
git add scripts/backends/turso/worker/
git commit -m "feat(storage): Worker — full schema, chunked flush, archival handling Refs #21"
```

---

## Batch 4: Interface docs and integration verification

After this batch: storage INTERFACE.md reflects the enriched payload and
query schemas. All tests pass. The implementation is complete.

### Task 6: Update storage INTERFACE.md and final verification

**Files:**
- Modify: `scripts/backends/storage/INTERFACE.md`
- Test: `tests/test-ci-scripts.py` (verify full suite)

**Interfaces:**
- Consumes: all prior tasks
- Produces: updated INTERFACE.md with enriched payload and query schemas

- [ ] **Step 1: Update flush payload schema in INTERFACE.md**

Add the new fields to the flush payload JSON example. Each phase now
includes `level`, `failure_class`, `tests_flaky`, `build_time`,
`test_time`, and `test_results`. The top-level payload includes
`failure_class`, `total_flaky`, `total_heals`, `health_score`,
`queue_time`, `setup_time`, `build_time`, `test_time`, `artifact_time`.
Heal events use `error_class` (not `class`), `detected`,
`remedy_attempted`, `remedy_succeeded`.

- [ ] **Step 2: Update query return schemas**

Update `storage_query_builds` return to include `failure_class`,
`health_score`, `total_flaky`, `build_time`, `test_time`.

Update `storage_query_flaky_tests` to show it reads from the
materialized `flaky_tests` table: `flake_count` replaces `occurrences`,
`flake_rate` computed at query time.

Update `storage_query_heal_stats` column `class` → `error_class`.

- [ ] **Step 3: Run full test suite**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: 0 failures

- [ ] **Step 4: Commit**

```bash
git add scripts/backends/storage/INTERFACE.md
git commit -m "docs(storage): update INTERFACE.md with enriched payload and query schemas Refs #21"
```

---

## References

- [2026-12-01-turso-backend-design.md] — design spec this plan implements
- [scripts/providers/maven/provider.sh:182-260] — Maven provider_parse_stats
- [scripts/providers/npm/provider.sh:83-119] — npm provider_parse_stats
- [scripts/providers/gradle/provider.sh:99-134] — Gradle provider_parse_stats
- [scripts/providers/rust/provider.sh:68-91] — Rust provider_parse_stats
- [scripts/providers/dotnet/provider.sh:96-118] — dotnet provider_parse_stats
- [scripts/providers/custom/provider.sh:84-91] — custom provider_parse_stats
- [scripts/assemble-storage-payload.py] — payload assembler
- [scripts/backends/turso/worker/src/index.js] — Turso Worker
- [scripts/backends/storage/INTERFACE.md] — storage SPI
- [tests/test-ci-scripts.py:2118-2311] — existing storage tests
- [tests/fixtures/sample-progress.json] — test fixture
- [GitHub #21] — Turso backend issue
- [GitHub #20] — storage backend interface (dependency)
