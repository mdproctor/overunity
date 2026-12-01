---
layout: post
title: "Giving Overunity a Long-Term Memory"
date: 2026-12-01
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [storage, turso, cloudflare-workers, providers, build-intelligence]
series: issue-021-turso-backend
---

# Giving Overunity a Long-Term Memory

The storage interface from yesterday defined what a backend must do — four
functions, a payload schema, and a promise that the orchestration layer
would call them. Today I filled in the other side: a Turso-backed
Cloudflare Worker that actually stores build data and answers queries
against it.

Turso is SQLite over HTTP. 5 GB free, no credit card, 500 million reads
a month. The constraint that makes it interesting is the 10-day archival
window — stop writing for ten days and the database goes cold. I'll come
back to that.

## Five Tables, Three Problems

The schema has five tables: `builds`, `phases`, `test_results`,
`heal_events`, and `flaky_tests`. The first four are straightforward
normalisation of the flush payload. The fifth — `flaky_tests` — is a
materialised aggregate. Every flush UPSERTs flaky test counts rather
than computing them from a join at query time. The join approach
(`test_results` × `builds` with a window filter) works fine at small
scale, but the query gets expensive once test_results holds a few
million rows.

The three problems I hit were all in the Worker, not the schema.

**Problem one: Turso's pipeline limit.** A casehub-all build has 72
phases. Each phase can carry up to 500 test results (the cap we set in
the providers). That's 36,000 INSERT statements in a single flush.
Turso's HTTP pipeline API accepts them in one request, but a single
connection can't hold a transaction across multiple requests. I split
the flush into three independent segments: core data (builds + phases),
test results (chunked into sub-batches of 900), and heal events plus
flaky UPSERTs.

![Chunked flush pipeline](images/turso-flush-pipeline.svg)

If segment 2 fails, segment 1's data is still stored. If segment 3
fails, segments 1 and 2 are still there. The ordering is deliberate —
the most important data lands first.

**Problem two: type mapping.** The existing Worker sent every JavaScript
number as a hrana `integer` type. That silently truncates `0.75` to `0`
when inserting into a REAL column. The new schema has twelve REAL columns
(health_score, timing breakdowns, duration_s). I also found that `null`
values were being sent as `{"type": "text", "value": "null"}` — the
string `"null"`, not SQL NULL. The fix checks `Number.isInteger()` for
the int/float distinction and handles null explicitly.

**Problem three: query type coercion.** The hrana protocol returns a
`decltype` field for each column — but only for actual table columns.
Computed expressions like `COUNT(*)` and `CAST(x AS REAL) / COUNT(*)`
return `decltype: null`. The original Worker hardcoded column names for
parseInt/parseFloat. I replaced it with a hybrid: `decltype` for table
columns (auto-maintained as the schema evolves), plus two small Sets for
the computed column names that need coercion. The Sets are stable — they
only change when query aliases change, not when table columns are added.

## Enriching What Already Existed

The dashboard progress data was already carrying timing breakdowns,
failure classes, and self-healing results. The old payload assembler
just wasn't extracting them. `update-progress.sh` runs
`parse_build_stats` on each phase's log file, which parses
`[TIMING_BREAKDOWN]` and `[FAILURE_CLASS]` markers. The stats get merged
at the phase top level via `p.update(stats)`. All I had to do was read
the fields that were already there.

I also extended `provider_parse_stats` in all six providers (Maven, npm,
Gradle, Rust, dotnet, custom) to emit a `test_results` array. Maven was
the most interesting — the Surefire log format gives you class-level
timing (`Time elapsed: 1.234 s -- in com.example.FooTest`) and
method-level failures (`<<< FAILURE!`), but not method-level timing for
passing tests. The class-level entry becomes the test result for passing
classes. Failures get their own entries with the failure message.

The cap of 500 results per phase keeps the payload bounded. Priority:
all failures first, then passing tests sorted by duration descending.

![Data flow from providers to Turso](images/turso-data-flow.svg)

## Health Score

Each flush now carries a `health_score` — a composite metric between 0
and 1. The formula weights three factors:

- 60% test pass rate (1 − failed/total, 1.0 when no tests)
- 30% heal success rate (heals succeeded / total heals, 1.0 when no heals)
- 10% infrastructure stability (0.0 if any `infra_failure`, else 1.0)

The distinction between `infra_healed` and `infra_failure` matters here.
A build where self-healing repaired a corrupt JAR and the retry passed
gets full marks on the infrastructure factor — the system handled it.
Only unrecovered infrastructure failures penalise the score.

## Archival Handling

Turso archives databases after 10 days of inactivity. When a consumer
runs CI weekly and skips two weeks, the next build's storage flush would
hit an archived database and silently fail.

The Worker detects the archived error and calls the Turso Platform API
to unarchive, then polls with exponential backoff until the database
responds. The key design point: `ensureTables` — which runs on every
cold start — goes through the same `tursoExecute` wrapper that handles
unarchive. If I'd had `ensureTables` call the raw pipeline function
directly, the unarchive code would have been dead — every request hits
`ensureTables` before any data operation.

## What This Opens Up

The dashboard can now answer historical questions. Issue #25 (health
score display), #26 (flaky test tracker), and #24 (self-healing
effectiveness panel) all have a data source. The flaky_tests table is
specifically designed for #26 — a single query returns ranked flake
counts without scanning test_results.

The write-budget question (#22) is the next infrastructure concern.
Casehub-all runs 90,000 tests per build. At 500/phase × 72 phases,
that's 36,000 rows per flush. Turso's free tier allows 10 million
writes per month. At one build per day, that's roughly 1 million writes
per month — well within budget. But multiple builds per day or multiple
consumers sharing a database will need batching or sampling.
