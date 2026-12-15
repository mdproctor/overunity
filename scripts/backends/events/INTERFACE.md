# Events Backend Interface

Each backend is a folder under `backends/events/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

```bash
source "scripts/backends/events/${OVERUNITY_EVENTS_BACKEND}/backend.sh"
```

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `events_emit` | `type json_data` | — | Emit a state transition event |
| `events_query` | `since_ms filter` | JSON array to stdout | Query events since timestamp matching filter |

## Event Types

| Event | Fires when | Data |
|-------|-----------|------|
| `build.started` | Init payload written | run_id, commit, resume_from, test_mode |
| `build.success` | Build archived as success | run_id, duration_s, total_tests, test_mode, repo, sha, cascade |
| `build.failure` | Build archived as failure | run_id, duration_s, total_tests, test_mode |
| `build.cancelled` | Build archived as cancelled | run_id |
| `phase.started` | Phase status → in_progress | phase, run_id |
| `phase.success` | Phase status → success | phase, run_id, duration_s, tests_run, tests_failed |
| `phase.failure` | Phase status → failure | phase, run_id, duration_s, tests_run, tests_failed |
| `heal.degradation` | Build finalize (per degraded class) | error_class, repair_rate, trigger, suggestion, run_id |

### OTel Semantic Convention Attributes

All events include OpenTelemetry CI/CD semantic convention attributes
(v1.27+, RC stability) as flat dotted keys alongside existing fields.

#### Resource attributes (all events)

| Attribute | Source | Description |
|-----------|--------|-------------|
| `cicd.pipeline.name` | `$GITHUB_WORKFLOW` | Pipeline name |
| `cicd.pipeline.run.id` | `$GITHUB_RUN_ID` | Pipeline run ID (string) |
| `cicd.pipeline.task.name` | Phase name | Task name |
| `vcs.repository.url.full` | `$GITHUB_SERVER_URL/$GITHUB_REPOSITORY` | Repository URL |
| `vcs.ref.head.revision` | `$GITHUB_SHA` | Commit SHA |
| `vcs.ref.head.name` | `$GITHUB_REF_NAME` | Branch/tag name |

#### Task-level attributes (phase events)

| Attribute | Values | Description |
|-----------|--------|-------------|
| `cicd.pipeline.task.run.result` | `success`, `failure`, `error`, `timeout` | OTel result mapping |
| `cicd.pipeline.task.type` | `build`, `test` | Heuristic: `test` when test failures or flaky tests detected |
| `overunity.failure.class` | `code_failure`, `test_failure`, `infra_failure`, `infra_healed`, `stale_cache`, `timeout`, `unknown` | Overunity-specific classification (failures only) |

#### Build-level attributes (build.success, build.failure events)

| Attribute | Values | Description |
|-----------|--------|-------------|
| `cicd.pipeline.result` | `success`, `failure`, `cancellation` | OTel build result |
| `cicd.pipeline.run.url.full` | URL | Full run URL |

### Extended fields (cascade)

When the events backend is `webhook` and cascade classification is
enabled, `build.success` events include additional fields:

| Field | Type | Description |
|-------|------|-------------|
| `repo` | string | Full repo name (e.g. `casehubio/engine`) |
| `sha` | string | Commit SHA that was built |
| `cascade` | boolean | Whether this build should trigger downstream builds |

### Webhook HMAC signing

When a subscriber has `secret-name` in its config, the webhook backend
computes HMAC-SHA256 over the JSON payload and adds it as
`X-Webhook-Signature: sha256=<hex>`. The secret is read from the
environment variable named by `secret-name`.

## Filter Patterns

Glob-style with optional phase targeting (comma = OR):

```
build.*                    — any build termination
build.success              — only green builds
*.failure                  — any failure (build or phase)
phase.*                    — all phase events
phase.*:connectors         — anything happening to connectors
phase.failure:agency       — agency failing
build.success,*.failure    — green builds OR any failure
```

## Adding a New Backend

1. Create `backends/events/<name>/backend.sh`
2. Implement `events_emit` and `events_query`
3. Users select it with `events.backend: <name>` in `overunity.yaml`

## Existing Backends

| Backend | Emit | Query | Latency | Infrastructure |
|---------|------|-------|---------|---------------|
| `cloudflare-kv` | Append to KV event log | GET /events endpoint | ~1s | Shared with dashboard Worker |
| `webhook` | POST to subscriber URLs | N/A (push-only) | Instant | None — subscribers provide URLs |
| `github-artifacts` | Append to JSON artifact | Download + parse | ~30s | None — uses Actions artifacts |
| `otel-json` | POST OTLP JSON spans to collector | N/A (push-only) | ~1s | OTLP HTTP endpoint (Tempo, Jaeger, etc.) |
| `none` | No-op | Empty array | — | None |

## Watcher

`scripts/watch-events.sh` is backend-agnostic — it calls `events_query`
in a loop until matching events arrive. Any backend that implements
`events_query` works with the watcher.

## LLM Integration

**Use `listen-events.py` (not `watch-events.sh`).** The Python script
polls every 5 seconds (vs 30s default for shell), uses async I/O so it
never busy-waits, and is structured to switch to true SSE push when
the Worker adds streaming support — the calling convention stays identical.

Run with `run_in_background: true`. Zero tokens while waiting.
Task-notification fires when a matching event arrives (exit 0).

```bash
# Wake on build completion — fires task notification, zero cost while waiting
python3 scripts/listen-events.py "build.success,build.failure"

# Watch for a specific run to finish
python3 scripts/listen-events.py "build.*" --run-id=49454109454

# Watch a specific repo for failures
python3 scripts/listen-events.py "phase.failure:connectors"

# Full control
python3 scripts/listen-events.py "build.*" --poll=5 --timeout=3600 \
  --url=https://casehub-ci-dashboard.casehub.workers.dev/t/casehub-all
```

The URL is read from `$CI_DASHBOARD_URL`. If the URL includes `/t/<topology>`,
the topology is derived automatically. Output is JSON on stdout; progress
to stderr so `run_in_background` captures it cleanly.

**Why not poll manually in a Bash loop or Python script?**
The pattern `while true; do curl /events; sleep 30; done` consumes a session
turn every iteration and fills context with curl output. `listen-events.py`
runs entirely in the background — the LLM fires it once and receives a single
task notification when done. No loop in the LLM's code, no context pollution.

### Subscription Granularity Guide

| Scenario | Filter | Poll | Why |
|----------|--------|------|-----|
| Routine CI health | `build.success,build.failure` | 5s | Just want outcome |
| Watching a fix land | `build.success` | 5s | Waiting for green |
| Debugging a flaky repo | `phase.*:connectors` | 5s | Every state change for one repo |
| Full observability | `phase.*` | 5s | Every phase transition |
| Failure alerting | `*.failure` | 5s | Wake only on problems |

### SSE upgrade path

`listen-events.py` is structured to switch to true SSE (server push,
no polling) when the Worker adds a streaming endpoint. The `_poll_once`
coroutine is the only thing that changes — the main loop, filter matching,
task-notification semantics, and calling convention stay identical.

```
Current:  GET /events?since=...  → JSON array → close → sleep 5s → repeat
SSE:      GET /events/stream     → text/event-stream → server pushes → no sleep
```
