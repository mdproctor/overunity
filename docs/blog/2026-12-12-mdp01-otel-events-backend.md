---
layout: post
title: "From Flat Events to Distributed Traces"
date: 2026-12-12
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [otel, events, telemetry, backends]
series: otel-events
---

# From Flat Events to Distributed Traces

Overunity already emits build events with OTel semantic attributes —
`cicd.pipeline.name`, `vcs.ref.head.revision`, `overunity.failure.class`
— as flat dotted keys on every event. That work landed in #33 and made
the events interoperable with Grafana, Datadog, and Elastic dashboards.

But the events stayed flat. A Grafana Tempo instance couldn't ingest
them as traces because they weren't OTLP. The new `otel-json` events
backend closes that gap.

## What it does

A new backend at `scripts/backends/events/otel-json/backend.sh`
transforms each event into an OTLP-compatible JSON span and POSTs it
to any OTLP HTTP collector. Same interface as every other events
backend — `events_emit` and `events_query` — just a different wire
format.

The key design choice is attribute partitioning. OTel distinguishes
resource attributes (things that identify the pipeline) from span
attributes (things that describe this specific event). The backend
routes `cicd.pipeline.*` and `vcs.*` attributes to the resource level
and everything else — phase name, duration, test counts, failure class
— to the span.

All events in a single build share one trace ID (derived from the
run ID), so a collector like Tempo shows the entire build as one trace
with individual phase transitions as spans.

![Event flow from flat JSON through OTLP transform to collector](images/2026-12-12-otel-events-backend.svg)

## Wiring

The backend needs an endpoint and optional auth. Config flows through
five files: `overunity.yaml` → `read-config.py` → `reactor.yml` outputs
→ `build-level.yml` GITHUB_ENV → `backend.sh`. Consumer config is two
lines:

```yaml
events:
  backend: otel-json
  endpoint: https://tempo.example.com/v1/traces
```

A side fix: `event-subscribers` (used by the webhook backend) was
referenced in reactor.yml's finalize job but never declared as a
read-config output. It's been silently empty for all webhook users in
the finalize phase. Now wired.

## What's next

This is the foundation layer. The split issue (#113) covers the harder
parts: otel-cli for structured span creation within build steps, and
W3C traceparent propagation across GitHub Actions job boundaries — a
known fragile area. Those require a binary on runners and manual
threading through job outputs, so they're a separate piece of work.
