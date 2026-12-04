---
layout: post
title: "One mapping table, three surfaces — OTel for CI events"
date: 2026-12-04
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [otel, events, telemetry, interoperability]
---

# One mapping table, three surfaces — OTel for CI events

Overunity now speaks OTel. Every event, dashboard update, and storage
record carries OpenTelemetry CI/CD semantic convention attributes
alongside the existing fields — no config, no new backends, no otel-cli.
A consumer running Grafana, Datadog, or Elastic can query Overunity build
events using standard `cicd.pipeline.task.run.result` attributes without
knowing anything about Overunity's internals.

## The mapping problem

Overunity classifies build failures into seven categories: `code_failure`,
`test_failure`, `infra_failure`, `infra_healed`, `stale_cache`, `timeout`,
and `unknown`. OTel's CI/CD conventions define three result values that
matter here: `failure` (the code or tests broke), `error` (the CI system
itself broke), and `timeout`. The mapping is lossy — `code_failure` and
`test_failure` both become `failure` in OTel terms.

That's fine for interoperability. But losing the distinction locally would
be a step backwards. A dashboard user who can filter `test_failure` from
`code_failure` has better signal than one who sees undifferentiated
`failure`.

The solution is both: OTel's `cicd.pipeline.task.run.result` for
interoperability, and `overunity.failure.class` for the original
seven-class taxonomy. The annotation is only present on failures — a
successful phase gets `result: success` and nothing else.

![Overunity to OTel mapping](images/otel-mapping-flow.svg)

## Task type heuristic

OTel wants `cicd.pipeline.task.type` — `build` or `test`. Overunity
doesn't track this per-phase. The build mode is a pipeline-level input,
and a Maven phase that compiles and runs tests in one pass doesn't
cleanly separate the two.

I went with a heuristic: if the failure class is `test_failure`, or
there are flaky tests, or there are test failures — it's `test`.
Everything else is `build`. This means a phase that compiles and tests
gets `build` on success and `test` on test failure. That matches what the
phase *did* rather than what it was configured to do.

## Three integration points

The same mapping logic runs in three places:

**Events** — `update-progress.sh` enriches the JSON passed to
`events_emit()`. Phase events get task-level attributes (result, type,
failure class). Build events get pipeline-level attributes (conclusion
mapped to OTel's `success`/`failure`/`cancellation`). Every event gets
resource attributes — pipeline name, run ID, repo URL, commit SHA, branch
— pulled from GitHub Actions environment variables.

**Dashboard** — `init-dashboard.py` writes OTel resource attributes into
the `current` payload at build start. Phase data written via
`dashboard_write_phases()` carries the task-level attributes. The
dashboard frontend can display or ignore them.

**Storage** — `assemble-storage-payload.py` adds OTel fields at both
levels of the flush payload. Build-level gets the conclusion mapping and
resource attributes. Phase-level gets the same task result, type, and
failure class as the events.

The mapping table is duplicated — once in Python for the storage script,
once inline in the shell script's Python blocks. It's seven entries. A
shared module for shell-Python interop would add more complexity than it
removes.

## What this opens up

The immediate value is interoperability. Anyone with an OTel-compatible
backend can query Overunity events using standard attributes. `SELECT *
FROM events WHERE cicd.pipeline.task.run.result = 'error'` works without
knowing that Overunity calls it `infra_failure` internally.

The longer play is trace context. This change doesn't add span creation
or cross-job trace propagation — that's a separate piece of work. But
the attribute mapping is the foundation. When spans arrive, the
attributes are already correct.

One gap remains: the `build.success` and `build.failure` events emitted
directly in `reactor.yml` don't have OTel attributes yet. Filed as #85 —
the fix is to centralise that emission into `update-progress.sh` where
the enrichment logic already lives.
