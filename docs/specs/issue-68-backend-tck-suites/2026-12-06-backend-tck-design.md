# Backend TCK Suites — Design

## Problem

Each backend type (storage, dashboard, events, publish, cache, counter) has
an INTERFACE.md contract and multiple implementations. No shared conformance
suite validates that implementations conform to their interface. The existing
backend tests in `test-ci-scripts.py` cover individual functions in isolation
but don't parameterize across implementations or validate return schemas
systematically.

## Solution

A Technology Compatibility Kit (TCK) per backend type. One Python test file
per type in `tests/tck/`. Each file:

1. Discovers all implementations for its backend type
2. Calls every interface function via `subprocess.run()`
3. Validates at three conformance levels

```bash
python3 tests/tck/test_storage.py          # all storage backends
python3 tests/tck/test_storage.py turso     # just turso
python3 -m pytest tests/tck/               # full suite, all types
```

## Architecture

```
tests/tck/
  __init__.py
  tck_common.py           ← shared helpers: discover backends, call functions,
                             check reachability, schema validation
  test_storage.py         ← storage conformance (5 functions, 2 backends)
  test_dashboard.py       ← dashboard conformance (6 functions, 3 backends)
  test_events.py          ← events conformance (2 functions, 4 backends)
  test_publish.py         ← publish conformance (3 functions, 3 backends)
  test_cache.py           ← cache conformance (2 functions, 2 backends)
  test_counter.py         ← counter conformance (5 functions, 2 backends)
  fixtures/
    storage_flush.json    ← known payloads for level 3 semantic tests
    counter_build.json
    counter_heal.json
    counter_tests.json
```

No bash runner scripts. Python calls backend functions directly:

```python
result = subprocess.run(
    ['bash', '-c', f'source {backend_path} && storage_query_builds "2026-01-01" 50'],
    capture_output=True, text=True,
    env={**os.environ, **env_overrides}
)
```

This is the same pattern already used in `test-ci-scripts.py` lines 2849-2940.

## Conformance Levels

### Level 1: Existence

Backend sources without error. All required functions are declared.

```python
# Source check
result = run_bash(f'source {backend}')
assert result.returncode == 0

# Function existence — bash `type` returns 0 for declared functions
result = run_bash(f'source {backend} && type -t storage_flush')
assert result.stdout.strip() == 'function'
```

Runs against every backend, every time. No infrastructure needed.

### Level 2: Shape

Query functions return valid JSON matching expected structure. Validates:
- Correct top-level type (array vs object)
- Required keys present
- Value types correct (string, number, array, object, null)

```python
result = run_bash(f'source {backend} && storage_query_builds "2026-01-01" 50')
data = json.loads(result.stdout)
assert isinstance(data, list)
if data:  # non-empty only for real backends with data
    record = data[0]
    assert_keys(record, STORAGE_BUILD_SCHEMA)
```

Runs against every backend. For `none` backends, validates empty/default
returns match the interface contract. For real backends without infrastructure,
validates graceful degradation (empty results, not errors).

### Level 3: Semantics

Write known data, then verify queries return it correctly. Only runs when
infrastructure is reachable.

```python
if not is_reachable(backend_type, backend_name):
    skip(f'{backend_name} level 3 — {env_var} not set')

# Flush known payload
run_bash(f'source {backend} && storage_flush \'{fixture_json}\'')

# Verify round-trip
result = run_bash(f'source {backend} && storage_query_builds "2026-01-01" 50')
builds = json.loads(result.stdout)
assert any(b['run_id'] == fixture['run_id'] for b in builds)
```

### Reachability Probes

Each backend type has a reachability check gated on its env var:

| Type | Env var | Probe |
|------|---------|-------|
| storage | `OVERUNITY_STORAGE_URL` | env var set and non-empty |
| dashboard | `CI_DASHBOARD_URL` | env var set and non-empty |
| events | `OVERUNITY_EVENTS_BACKEND` | backend-specific (cloudflare-kv needs URL) |
| publish | `OVERUNITY_PUBLISH_URL` | env var set and non-empty |
| cache | n/a | `cache_check` function (exit code) |
| counter | `OVERUNITY_COUNTER_URL` | env var set and non-empty |

## Shared Helpers (`tck_common.py`)

```python
def discover_backends(backend_type: str) -> list[str]:
    """Find all implementation dirs under scripts/backends/{type}/
    that contain a backend.sh. Excludes dirs with only INTERFACE.md."""

def run_bash(cmd: str, env: dict = None) -> subprocess.CompletedProcess:
    """subprocess.run wrapper with capture and timeout."""

def backend_path(backend_type: str, backend_name: str) -> str:
    """Resolve scripts/backends/{type}/{name}/backend.sh"""

def is_reachable(backend_type: str, backend_name: str) -> bool:
    """Check if the backend's infrastructure is available."""

def assert_keys(obj: dict, schema: dict):
    """Verify all required keys exist with correct types.
    schema is {key: type} where type is one of:
    str, int, float, list, dict, type(None), or a tuple for unions."""

def skip(reason: str):
    """Print skip message and mark test as skipped."""
```

## Per-Type Coverage

### Storage (5 functions)

| Function | Level 1 | Level 2 | Level 3 |
|----------|---------|---------|---------|
| `storage_flush` | exists | exit 0 on call | flush fixture, verify persisted |
| `storage_query_builds` | exists | returns list, items match schema | query returns flushed data |
| `storage_query_flaky_tests` | exists | returns list, items match schema | — (needs build data with flaky tests) |
| `storage_query_heal_stats` | exists | returns list, items match schema | — (needs build data with heal events) |
| `storage_query_health_score` | exists | returns object with score, components, daily | query returns computed score |

Schemas (from INTERFACE.md):
- `query_builds` item: `{run_id: int, repo: str, commit: str, branch: str, started: str, duration_s: int, conclusion: str, failure_class: str|null, health_score: float|null, total_tests: int, total_failed: int, total_flaky: int, total_heals: int, build_time: int|null, test_time: int|null, phase_count: int}`
- `query_flaky_tests` item: `{test_name: str, test_class: str, flake_count: int, last_seen: str, flake_rate: float}`
- `query_heal_stats` item: `{error_class: str, total: int, repaired: int, repair_rate: float, retry_success: int, retry_success_rate: float}`
- `query_health_score`: `{score: int|null, components: dict|null, weights: dict|null, build_count: int, daily: list, thresholds: dict|null}`

### Dashboard (6 functions)

| Function | Level 1 | Level 2 | Level 3 |
|----------|---------|---------|---------|
| `dashboard_read_progress` | exists | returns object | write then read round-trip |
| `dashboard_write_progress` | exists | exit 0 | — (tested via read) |
| `dashboard_read_phase` | exists | returns object | write then read round-trip |
| `dashboard_write_phase` | exists | exit 0 | — (tested via read) |
| `dashboard_write_phases` | exists | exit 0 | batch write then read |
| `dashboard_write_init` | exists | exit 0 | write then read |

### Events (2 functions)

| Function | Level 1 | Level 2 | Level 3 |
|----------|---------|---------|---------|
| `events_emit` | exists | exit 0 | emit then query round-trip |
| `events_query` | exists | returns list | query returns emitted event |

Note: `webhook` backend is push-only (`events_query` returns empty). Level 3
round-trip applies to `cloudflare-kv` and `github-artifacts` only.

### Publish (3 functions)

| Function | Level 1 | Level 2 | Level 3 |
|----------|---------|---------|---------|
| `publish_upload` | exists | exit 0 | upload then verify (backend-specific) |
| `publish_finalize` | exists | exit 0 | — |
| `publish_check` | exists | exit code 0 or 1 | — (exit code IS the semantics) |

### Cache (2 functions)

| Function | Level 1 | Level 2 | Level 3 |
|----------|---------|---------|---------|
| `cache_check` | exists | exit code 0 or 1 | — (exit code IS the semantics) |
| `cache_url` | exists | returns non-empty string | URL is reachable |

### Counter (5 functions)

| Function | Level 1 | Level 2 | Level 3 |
|----------|---------|---------|---------|
| `counter_record_build` | exists | exit 0 | record then query round-trip |
| `counter_record_heal` | exists | exit 0 | — (tested via query) |
| `counter_record_tests` | exists | exit 0 | — (tested via query) |
| `counter_query_sparkline` | exists | returns list, items match schema | returns recorded data |
| `counter_query_rates` | exists | returns object matching schema | returns recorded data |

Schemas (from INTERFACE.md):
- `query_sparkline` item: `{ts: str, value: int|float, run_id: int}`
- `query_rates`: `{metric: str, window_days: int, total: int, succeeded: int, rate: float, breakdown: dict}`

## CI Integration

TCK runs as part of `ci-tests.yml`. Level 1-2 runs unconditionally
(all backends, no infrastructure needed). Level 3 runs only when
secrets/env vars are configured.

```yaml
- name: Run TCK suites
  run: python3 -m pytest tests/tck/ -v
```

## Implementation Order

1. `tck_common.py` — shared helpers
2. `test_storage.py` — template, all three levels
3. Remaining 5 types — follow the template
4. CI wiring

## Relationship to Existing Tests

The backend tests in `test-ci-scripts.py` stay where they are. They test
backend integration with the orchestration layer (reactor.yml wiring,
config parsing, payload assembly). The TCK tests interface conformance —
does the backend satisfy its INTERFACE.md contract? Different concerns,
complementary coverage.

## References

- `scripts/backends/storage/INTERFACE.md` — storage contract
- `scripts/backends/dashboard/INTERFACE.md` — dashboard contract
- `scripts/backends/events/INTERFACE.md` — events contract
- `scripts/backends/publish/INTERFACE.md` — publish contract
- `scripts/backends/cache/INTERFACE.md` — cache contract
- `scripts/backends/counter/INTERFACE.md` — counter contract
- `tests/test-ci-scripts.py:2849-2940` — existing subprocess.run pattern
- `tests/test-ci-scripts.py:3545-3710` — existing counter backend tests
- Issue #68 — Backend TCK suites
