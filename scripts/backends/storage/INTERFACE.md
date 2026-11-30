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
```

`failed_tests` and `flaky_tests` are arrays of test name strings within
each phase — sourced from `provider_parse_stats`' `test_errors` and
`tests_flaky` output. No new data extraction pipeline needed.

## Query Return Schemas

### `storage_query_builds(since, limit)`

`since` is an ISO-8601 timestamp. `limit` caps results (default 50).
Returns newest-first.

```json
[{"run_id": 12345, "repo": "myorg/myrepo", "commit": "abc1234",
  "branch": "main", "started": "2026-11-30T10:00:00Z",
  "duration_s": 2700, "conclusion": "success",
  "total_tests": 5000, "total_failed": 0, "total_heals": 1,
  "phase_count": 8}]
```

### `storage_query_flaky_tests(window_days)`

Returns tests that have failed at least once in the window, ranked by
occurrence count descending.

```json
[{"test_name": "FooTest.testBar", "phase": "engine",
  "occurrences": 5, "last_seen": "2026-11-29T14:00:00Z",
  "failure_rate": 0.15}]
```

`failure_rate` is `occurrences / total_builds_in_window`.

### `storage_query_heal_stats(window_days)`

Returns healing class effectiveness over the window.

```json
[{"class": "corrupt_jar", "total": 12, "repaired": 11,
  "repair_rate": 0.917, "retry_success": 10,
  "retry_success_rate": 0.909}]
```

`repair_rate` = `repaired / total`. `retry_success_rate` =
`retry_success / repaired`.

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
