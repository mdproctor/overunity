# OpenTelemetry Semantic Conventions for Build Events

**Issue:** #33
**Status:** Design
**Date:** 2026-12-04

## Summary

Enrich Overunity's existing event JSON, dashboard payload, and storage
payload with OpenTelemetry CI/CD semantic convention attributes (v1.27+,
RC stability). No new backends, no otel-cli, no trace context propagation.

Consumers using OTel-compatible backends (Grafana, Datadog, Elastic) get
interoperable attributes from their existing event pipeline. Existing
consumers see no breaking changes — all new fields are additive.

## Attribute Mapping

### Task-Level Result Mapping

| Overunity `failure_class` | `cicd.pipeline.task.run.result` | `overunity.failure.class` |
|---|---|---|
| `code_failure` | `failure` | `code_failure` |
| `test_failure` | `failure` | `test_failure` |
| `infra_failure` | `error` | `infra_failure` |
| `infra_healed` | `error` | `infra_healed` |
| `stale_cache` | `error` | `stale_cache` |
| `timeout` | `timeout` | `timeout` |
| `unknown` | `failure` | `unknown` |
| _(success)_ | `success` | _(absent)_ |

The `overunity.failure.class` attribute preserves Overunity's 7-class
taxonomy alongside the OTel 3-value mapping. It is only present on
non-success outcomes.

### Build-Level Result Mapping

| Overunity `conclusion` | `cicd.pipeline.result` |
|---|---|
| `success` | `success` |
| `failure` | `failure` |
| `cancelled` | `cancellation` |

### Task Type Mapping

Overunity phases map to `cicd.pipeline.task.type`. The build mode is a
pipeline-level input, not available per-phase in update-progress.sh.
Determination uses available signals:

- `failure_class` is `test_failure` → `test`
- `tests_flaky > 0` → `test`
- `tests_run > 0` and `tests_failed > 0` → `test`
- Otherwise → `build`

This is a heuristic — a phase that compiles and tests in one pass gets
`build` on success and `test` on test failure. This matches user intent:
the type describes what the phase *did*, not what it was configured to do.

### Resource Attributes

Populated from GitHub Actions environment variables. Included in every
event and at the build level in storage payloads.

| OTel attribute | Source |
|---|---|
| `cicd.pipeline.name` | `$GITHUB_WORKFLOW` |
| `cicd.pipeline.run.id` | `$GITHUB_RUN_ID` |
| `cicd.pipeline.run.url.full` | `$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID` |
| `vcs.repository.url.full` | `$GITHUB_SERVER_URL/$GITHUB_REPOSITORY` |
| `vcs.ref.head.revision` | `$GITHUB_SHA` |
| `vcs.ref.head.name` | `$GITHUB_REF_NAME` |

## Integration Points

### 1. Events (update-progress.sh)

Three emit sites construct event JSON: `phase-update`, `phase-batch`,
and `finish`. Each gets OTel enrichment before the JSON reaches
`events_emit()`.

A Python enrichment function takes the existing event dict and merges
OTel fields based on the mapping table. The function is called inline
via `python3 -c` in the existing event construction blocks.

**phase-update example (before):**
```json
{"phase": "engine", "run_id": 123}
```

**phase-update example (after):**
```json
{
  "phase": "engine",
  "run_id": 123,
  "cicd.pipeline.name": "CI",
  "cicd.pipeline.run.id": "123",
  "cicd.pipeline.task.name": "engine",
  "cicd.pipeline.task.type": "build",
  "vcs.repository.url.full": "https://github.com/myorg/myrepo",
  "vcs.ref.head.revision": "abc123",
  "vcs.ref.head.name": "main"
}
```

For failure events, the phase stats are parsed first (in the existing
log-parsing block), then OTel enrichment adds `cicd.pipeline.task.run.result`
and `overunity.failure.class` based on the parsed `failure_class`.

**phase.failure example:**
```json
{
  "phase": "engine",
  "run_id": 123,
  "cicd.pipeline.name": "CI",
  "cicd.pipeline.run.id": "123",
  "cicd.pipeline.task.name": "engine",
  "cicd.pipeline.task.run.result": "failure",
  "cicd.pipeline.task.type": "test",
  "overunity.failure.class": "test_failure",
  "vcs.repository.url.full": "https://github.com/myorg/myrepo",
  "vcs.ref.head.revision": "abc123",
  "vcs.ref.head.name": "main"
}
```

**finish (build-level) example:**
```json
{
  "type": "build.success",
  "run_id": 123,
  "cicd.pipeline.name": "CI",
  "cicd.pipeline.run.id": "123",
  "cicd.pipeline.result": "success",
  "cicd.pipeline.run.url.full": "https://github.com/myorg/myrepo/actions/runs/123",
  "vcs.repository.url.full": "https://github.com/myorg/myrepo",
  "vcs.ref.head.revision": "abc123",
  "vcs.ref.head.name": "main"
}
```

### 2. Dashboard Payload (update-progress.sh)

Phase stats written via `dashboard_write_phases()` include OTel fields
in each phase entry. The dashboard frontend can display or ignore them.

Fields added to each phase dict:
- `cicd.pipeline.task.run.result` — mapped from `failure_class` or `success`
- `cicd.pipeline.task.type` — `build` or `test`
- `cicd.pipeline.task.name` — phase name
- `overunity.failure.class` — original classification (failures only)

### 3. Storage Payload (assemble-storage-payload.py)

The `assemble()` function adds OTel fields at two levels:

**Build level** (top-level dict):
- `cicd.pipeline.result` — mapped from `conclusion`
- `cicd.pipeline.name` — from `current.workflow` (populated by init)
- `cicd.pipeline.run.id` — string form of `run_id`
- `cicd.pipeline.run.url.full` — constructed from repo + run_id
- `vcs.repository.url.full` — from `current.repo`
- `vcs.ref.head.revision` — from `current.commit`
- `vcs.ref.head.name` — from `current.branch`

**Phase level** (each phase dict):
- `cicd.pipeline.task.run.result` — mapped from `failure_class`/status
- `cicd.pipeline.task.type` — `build` or `test`
- `cicd.pipeline.task.name` — phase name
- `overunity.failure.class` — original classification (failures only)

The mapping dict is a 7-entry literal in the Python file. No shared
module needed for shell+Python interop.

## Files Modified

| File | Change |
|---|---|
| `scripts/update-progress.sh` | Add OTel enrichment to `phase-update`, `phase-batch`, `finish`; add OTel fields to dashboard phase stats |
| `scripts/init-dashboard.py` | Add OTel resource attributes to init payload |
| `scripts/assemble-storage-payload.py` | Add OTel fields to build-level and phase-level payload |
| `scripts/backends/events/INTERFACE.md` | Document OTel fields in event schema |
| `docs/configuration.md` | Document OTel attributes available to consumers |

## Files NOT Modified

- **Backend implementations** — pass through whatever JSON they receive
- **run-with-progress.sh** — failure classification unchanged; mapping happens in update-progress.sh
- **providers/** — no provider changes
- **overunity.yaml / read-config.py** — no config; OTel enrichment is always-on

## Backward Compatibility

Fully backward compatible. Existing JSON keys unchanged. OTel attributes
are additive flat keys with dotted names. No consumer needs to change.

## Testing

Add test cases to `tests/test-ci-scripts.py`:

1. Phase events contain correct OTel attributes for each failure class
   (all 7 failure_class values → correct cicd.pipeline.task.run.result)
2. Build finish events contain OTel resource attributes
3. Storage payload contains OTel fields at build and phase levels
4. Success case: `cicd.pipeline.task.run.result` = `success`,
   no `overunity.failure.class` present
5. Cancelled build: `cicd.pipeline.result` = `cancellation`

## References

- [OTel CI/CD span conventions](https://opentelemetry.io/docs/specs/semconv/cicd/cicd-spans/)
- [OTel CI/CD attribute registry](https://opentelemetry.io/docs/specs/semconv/registry/attributes/cicd/)
- [OTel CI/CD resource conventions](https://opentelemetry.io/docs/specs/semconv/resource/cicd/)
- scripts/update-progress.sh — event construction and dashboard writes
- scripts/assemble-storage-payload.py — storage flush payload builder
- scripts/run-with-progress.sh:404-463 — FAILURE_CLASS markers
- scripts/backends/events/INTERFACE.md — current event schema
- Issue #12 (closed) — failure taxonomy (prerequisite)
- Issue #13 (closed) — healing telemetry structured records
