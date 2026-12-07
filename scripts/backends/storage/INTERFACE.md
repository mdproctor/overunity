# Storage Backend Interface

Each backend is a folder under `backends/storage/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

```bash
source "scripts/backends/storage/${OVERUNITY_STORAGE_BACKEND}/backend.sh"
```

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `storage_flush` | `build_data_json` | — | Persist complete build payload |
| `storage_query_builds` | `since limit` | JSON array to stdout | Historical build list |
| `storage_query_flaky_tests` | `window_days` | JSON array to stdout | Flaky test rankings |
| `storage_query_heal_stats` | `window_days` | JSON array to stdout | Healing effectiveness |
| `storage_query_health_score` | `window_days [weights_json]` | JSON object to stdout | Composite health score with components and daily series |
| `storage_query_dora_metrics` | `window_days` | JSON object to stdout | DORA-lite metrics with comparison |

## Flush Payload Schema

The `storage_flush` function receives a single JSON string containing
the complete build data. The backend decomposes it internally.

```json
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
  "failure_class": "test_failure",
  "total_tests": 2500,
  "total_failed": 2,
  "total_flaky": 1,
  "total_heals": 1,
  "health_score": 0.999,
  "queue_time": null,
  "setup_time": null,
  "build_time": 180,
  "test_time": 180,
  "artifact_time": null,
  "phases": [
    {
      "name": "platform",
      "level": 0,
      "status": "success",
      "duration_s": 120,
      "failure_class": null,
      "tests_run": 500,
      "tests_failed": 0,
      "tests_flaky": 0,
      "tests_skipped": 3,
      "build_time": 60,
      "test_time": 60,
      "failed_tests": [],
      "flaky_tests": [],
      "test_results": [
        {"test_name": "com.example.PlatformTest.testInit", "test_class": "com.example.PlatformTest",
         "status": "passed", "duration_ms": 234}
      ]
    }
  ],
  "heal_events": [
    {
      "phase": "engine",
      "error_class": "corrupt_jar",
      "detected": 1,
      "remedy": null,
      "remedy_attempted": 1,
      "remedy_succeeded": 1
    }
  ]
}
```

`failed_tests` and `flaky_tests` are arrays of test name strings within
each phase — sourced from `provider_parse_stats`' `test_errors` and
`tests_flaky` output.

`test_results` is an array of per-test results within each phase — sourced
from `provider_parse_stats`' `test_results` output. Capped at 500 per phase.

`heal_events` are mapped from phase-level `self_healing` data populated by
`[HEAL_RESULT]` log markers. Fields not yet available from logs
(`pattern_matched`, `detect_time_ms`, `repair_time_ms`) are null.

Build-level fields (`failure_class`, `health_score`, timing breakdowns)
are computed by `assemble-storage-payload.py` from phase-level data.
`queue_time`, `setup_time`, and `artifact_time` are not yet emitted by
the orchestration layer — stored as null.

## Query Return Schemas

### `storage_query_builds(since, limit)`

`since` is an ISO-8601 timestamp. `limit` caps results (default 50).
Returns newest-first.

```json
[{"run_id": 12345, "repo": "myorg/myrepo", "commit": "abc1234",
  "branch": "main", "started": "2026-11-30T10:00:00Z",
  "duration_s": 2700, "conclusion": "success",
  "failure_class": "test_failure", "health_score": 0.999,
  "total_tests": 5000, "total_failed": 0, "total_flaky": 1,
  "total_heals": 1, "build_time": 180, "test_time": 180,
  "phase_count": 8}]
```

### `storage_query_flaky_tests(window_days)`

Returns flaky tests with cross-build scoring, ranked by engineering cost
(flakiness_score = flake_rate × appearances). `flake_rate` is computed
from actual test appearances in `test_results`, not total distinct builds.

```json
[{"test_name": "com.example.FooTest.testBar", "test_class": "com.example.FooTest",
  "flake_count": 8, "appearances": 45, "flake_rate": 0.178,
  "flakiness_score": 8.0, "last_seen": "2026-12-06T14:00:00Z",
  "quarantine": true,
  "history": [0, 0, 1, 0, 0, 1, 0, 1, 0, 0]}]
```

- `appearances` — builds where this test appeared (from `test_results`)
- `flake_rate` — `flake_count / appearances`
- `flakiness_score` — `flake_rate × appearances` (ranking metric)
- `quarantine` — `true` if `flake_rate > 0.20`
- `history` — array of 0/1 for last 20 builds (0=passed, 1=flaky)

### `storage_query_heal_stats(window_days)`

Returns healing class effectiveness over the window. Only includes
classes where `remedy_attempted = 1` (excludes detect-only classes).

Optional query parameters (passed through to the Worker):
- `threshold` — rate below which a warning is triggered (default 0.7)
- `consec` — consecutive failure count that triggers a warning (default 3)

```json
[{"error_class": "corrupt_jar", "total": 12, "repaired": 11,
  "repair_rate": 0.917, "retry_success": 10,
  "retry_success_rate": 0.909,
  "consecutive_failures": 0, "warning": null,
  "daily": [
    {"date": "2026-12-01", "total": 3, "repaired": 3, "repair_rate": 1.0},
    {"date": "2026-12-04", "total": 2, "repaired": 1, "repair_rate": 0.5}
  ]},
 {"error_class": "network", "total": 8, "repaired": 4,
  "repair_rate": 0.5, "retry_success": 3,
  "retry_success_rate": 0.375,
  "consecutive_failures": 4,
  "warning": {"trigger": "rate",
    "suggestion": "Check GitHub Actions runner connectivity"},
  "daily": [
    {"date": "2026-12-03", "total": 4, "repaired": 2, "repair_rate": 0.5}
  ]}]
```

`repair_rate` = `repaired / total`. `retry_success_rate` =
`retry_success / repaired`. `consecutive_failures` = count of
in-window failures after the most recent in-window success.
`warning` is non-null when `repair_rate < threshold` (trigger:
`rate`) or `consecutive_failures >= consec` (trigger: `consecutive`).
`suggestion` is an escalation action from the Worker's static map.
`daily` is a per-class array of `{date, total, repaired, repair_rate}`
entries for each day that had heal events for that class within the
window. Days with no events are omitted. Empty array if no events.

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
