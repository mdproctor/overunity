# Events

Overunity emits typed events at build lifecycle transitions. Consumers use
`scripts/listen-events.py` to subscribe; the backend that stores and serves
events is configured via `events-backend:` in `overunity.yaml`.

## Event Types

| Event | Fires when | Key data |
|-------|-----------|----------|
| `build.started` | Init payload written | run_id, commit, resume_from, test_mode |
| `build.success` | Build archived as success | run_id, duration_s, total_tests, test_mode |
| `build.failure` | Build archived as failure | run_id, duration_s, total_tests |
| `build.cancelled` | Build archived as cancelled | run_id |
| `phase.started` | Phase status → in_progress | phase, run_id |
| `phase.success` | Phase status → success | phase, run_id, duration_s, tests_run, tests_failed |
| `phase.failure` | Phase status → failure | phase, run_id, duration_s, tests_run, tests_failed |
| `heal.degradation` | Build finalize (per degraded class) | error_class, repair_rate, trigger, suggestion, run_id |

## Subscribing

```bash
# Wait for any build outcome
python3 scripts/listen-events.py "build.success,build.failure"

# Scope to a specific run
python3 scripts/listen-events.py "build.*" --run-id=49454109454

# Phase-level granularity
python3 scripts/listen-events.py "phase.failure:connectors"
```

The script polls the events backend every 5 seconds and exits with status 0
when a matching event arrives, triggering a task notification.

## Backend Interface

See `scripts/backends/events/INTERFACE.md` for the two functions each backend
must implement (`events_emit`, `events_query`) and the full event schema.
