# Events

The event system notifies external consumers when build state changes.
Events fire on phase transitions and build lifecycle milestones.

## Event Types

| Event | Fires when | Data |
|-------|-----------|------|
| `build.started` | Init payload written | run_id, commit, resume_from, build_mode |
| `build.success` | Build archived as success | run_id, duration_s, total_tests, build_mode |
| `build.failure` | Build archived as failure | run_id, duration_s, total_tests, build_mode |
| `build.cancelled` | Build archived as cancelled | run_id |
| `phase.started` | Phase → in_progress | phase, run_id |
| `phase.success` | Phase → success | phase, run_id, duration_s, tests_run, tests_failed |
| `phase.failure` | Phase → failure | phase, run_id, duration_s, tests_run, tests_failed |
| `heal.degradation` | Build finalize (per degraded class) | error_class, repair_rate, trigger, suggestion, run_id |

## How Events Are Stored

Events are embedded in `current.events[]` within the Cloudflare KV
progress object. When a phase transition is written, the Worker appends
the event in the same KV PUT — zero extra writes:

```javascript
if (phase.status && phase.status !== prevStatus) {
    if (!current.events) current.events = [];
    let eventType = null;
    if (phase.status === 'in_progress') eventType = 'phase.started';
    else if (phase.status === 'success') eventType = 'phase.success';
    else if (phase.status === 'failure') eventType = 'phase.failure';
    if (eventType) {
      current.events.push({ type: eventType, phase: phase.name,
        run_id: current.run_id, ts: Date.now() });
    }
}
```

Build lifecycle events (`build.started`, `build.success`, etc.) are
appended during init and finalize writes. The array is capped at 200
entries — older events are discarded.

## The `/events` Endpoint

The Worker serves events via `GET /events`:

```
GET /events?since=1732712345000&filter=*.failure
```

| Parameter | Description |
|-----------|-------------|
| `since` | Unix timestamp (ms) — return events after this time |
| `filter` | Event filter pattern (see below) |

The endpoint reads from `current.events`, filters by timestamp and
pattern, and returns a JSON array.

## Event Filter Patterns

Glob-style with optional phase targeting. Comma separates alternatives
(OR):

```
build.*                    — any build termination
build.success              — only green builds
*.failure                  — any failure (build or phase)
phase.*                    — all phase events
phase.*:connectors         — anything happening to connectors
phase.failure:agency       — agency failing
build.success,*.failure    — green builds OR any failure
```

## Backends

| Backend | Emit | Query | Latency | Setup |
|---------|------|-------|---------|-------|
| `cloudflare-kv` | Server-side (Worker) | `GET /events` | ~1s | Deploy Worker |
| `webhook` | POST to URLs | N/A (push-only) | Instant | Subscriber config |
| `github-artifacts` | Append to JSON file | Download + parse | ~30s | None |
| `none` | No-op | Empty | — | None |

### Cloudflare KV

Events are emitted server-side by the dashboard Worker on state
transitions. The `events_query` shell function calls the Worker's
`/events` endpoint. Client-side `events_emit` is a no-op — the Worker
handles all emission.

Requires the Cloudflare dashboard backend to be deployed.

### Webhook

Push-based: POSTs each event to configured subscriber URLs immediately.
No query support — fire-and-forget.

```yaml
events:
  backend: webhook
  subscribers:
    - name: failure-alerter
      url: https://my-agent.workers.dev/webhook
      filter: "*.failure"
    - name: build-monitor
      url: https://hooks.slack.com/services/...
      filter: "build.*"
```

Each subscriber receives events matching their filter as HTTP POST
with a JSON body:

```json
{
  "type": "phase.failure",
  "ts": 1732712345678,
  "phase": "agency",
  "run_id": 46052245803,
  "duration_s": 131,
  "tests_run": 7084,
  "tests_failed": 2,
  "cicd.pipeline.task.run.result": "failure",
  "cicd.pipeline.task.type": "test",
  "overunity.failure.class": "test_failure",
  "cicd.pipeline.name": "CI",
  "vcs.repository.url.full": "https://github.com/myorg/myrepo"
}
```

Webhooks are signed with HMAC-SHA256 when a signing secret is configured.
The signature is sent in the `X-Webhook-Signature: sha256=<hex>` header.

### GitHub Artifacts

Zero-infrastructure alternative. Events are appended to a JSON file
(`/tmp/overunity-events.json`) during the build, uploaded as a GitHub
Actions artifact. Watchers download and parse it.

Higher latency (~30s) but no external services needed. Supports both
`events_emit` and `events_query`.

## listen-events.py (LLM sessions)

Async event listener optimised for LLM agent sessions. Polls the
Worker's `/events` endpoint using async I/O — no busy-wait, no
session turns consumed while waiting. Prints matching events as JSON
and exits, triggering the task notification.

```bash
# Run with run_in_background: true — returns immediately
python3 scripts/listen-events.py "build.success,build.failure"

# Scope to a specific run
python3 scripts/listen-events.py "build.*" --run-id=49454109454

# Phase-level granularity
python3 scripts/listen-events.py "phase.failure:connectors"
```

Requires `$CI_DASHBOARD_URL` to be set (or pass `--url=`).

## watch-events.sh (shell)

Shell wrapper around the events query endpoint. Blocks until a
matching event fires. Designed for CI automation and non-LLM scripts.

```bash
bash scripts/watch-events.sh "build.success,build.failure" --poll=30
```

For LLM sessions, prefer `listen-events.py` — it avoids the per-poll
output that fills context windows.

### Subscription Granularity Guide

| Scenario | Filter | Poll | Why |
|----------|--------|------|-----|
| Routine CI health | `build.success,build.failure` | 60s | Just want outcome |
| Watching a fix land | `build.success` | 30s | Waiting for green |
| Debugging a flaky repo | `phase.*:connectors` | 15s | Every state change |
| Debugging a level | `phase.*:engine,phase.*:agency` | 15s | Multiple repos |
| Full observability | `phase.*` | 10s | Every phase transition |
| Failure alerting | `*.failure` | 30s | Wake only on problems |

## Shell Interface

Each events backend implements two functions:

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `events_emit` | `type json_data` | — | Emit a state transition event |
| `events_query` | `since_ms filter` | JSON array to stdout | Query matching events since timestamp |

A backend can implement both emit and query (like `github-artifacts`),
only emit (like `webhook`), or only query (like `cloudflare-kv` where
emission happens server-side).

## Writing a New Events Backend

1. Create `scripts/backends/events/<name>/backend.sh`
2. Implement `events_emit` and `events_query`
3. Set `events.backend: <name>` in overunity.yaml

## OTel Semantic Convention Attributes

All events are automatically enriched with OpenTelemetry CI/CD semantic
convention attributes (v1.27+). No configuration needed.

**Resource attributes** (every event):
- `cicd.pipeline.name` -- pipeline name
- `cicd.pipeline.run.id` -- run ID
- `vcs.repository.url.full` -- full repository URL
- `vcs.ref.head.revision` -- commit SHA
- `vcs.ref.head.name` -- branch name

**Task-level attributes** (phase events):
- `cicd.pipeline.task.run.result` -- `success`, `failure`, `error`, or `timeout`
- `cicd.pipeline.task.type` -- `build` or `test`
- `cicd.pipeline.task.name` -- phase name
- `overunity.failure.class` -- Overunity-specific classification (failures only)

**Build-level attributes** (build.success/build.failure):
- `cicd.pipeline.result` -- `success`, `failure`, or `cancellation`
- `cicd.pipeline.run.url.full` -- full GitHub Actions run URL

See [configuration.md](configuration.md#otel-semantic-conventions) for
the full attribute mapping table.
