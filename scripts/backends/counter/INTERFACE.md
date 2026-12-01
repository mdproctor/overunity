# Counter Backend Interface

Each backend is a folder under `backends/counter/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

```bash
source "scripts/backends/counter/${OVERUNITY_COUNTER_BACKEND}/backend.sh"
```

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

```json
{
  "run_id": 12345,
  "started": "2026-12-01T10:00:00Z",
  "heal_events": [
    {"error_class": "corrupt_jar", "remedy_succeeded": 1}
  ]
}
```

### `counter_record_tests(test_json)`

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

## Query Return Schemas

### `counter_query_sparkline(metric, window_days)`

`metric` is one of: `build_duration`, `test_pass_rate`, `flaky_rate`,
`health_score`, `queue_time`, `heal_rate`.

Returns time-series data points sorted by timestamp ascending:

```json
[{"ts": "2026-11-25T10:00:00Z", "value": 2700, "run_id": 12340}]
```

### `counter_query_rates(metric, window_days)`

Returns aggregate rates over the window:

```json
{"metric": "heal_rate", "window_days": 7, "total": 15, "succeeded": 13, "rate": 0.867,
 "breakdown": {"corrupt_jar": {"total": 8, "succeeded": 8, "rate": 1.0}}}
```

## Environment

Backends can read these env vars set by the orchestration layer:

- `OVERUNITY_COUNTER_URL` — from `counter.url` in overunity.yaml
- `OVERUNITY_COUNTER_TOKEN` — from the secret named in `counter.token-secret`

## Existing Backends

| Backend | Storage | Queries | Infrastructure |
|---------|---------|---------|---------------|
| `upstash` | Upstash Redis (via Worker) | Sparklines, rates | Worker in `upstash/worker/` |
| `none` | — | Empty results | None |
