---
layout: post
title: "Build Intelligence Gets a Memory"
date: 2026-11-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [storage, turso, backends, architecture]
series: issue-020-storage-backend-interface
---

# Build Intelligence Gets a Memory

Overunity's dashboard knows what's happening right now — which phases
are running, which passed, how many tests. But ask it what happened
last Tuesday and it draws a blank. The Cloudflare KV store holds two
keys: `current` and `history`. Everything in `current` gets
overwritten by the next build. `history` is a flat array with no query
capability.

I wanted three things: which tests keep flaking, whether self-healing
is actually working, and how build times trend over weeks. All three
need historical data the dashboard was never designed to hold.

## The Fourth Extension Point

The fix is the same pattern overunity already uses for dashboard,
publish, and events: a pluggable backend. A folder under
`backends/storage/` with a `backend.sh` that exports shell functions.
The orchestration layer sources it. Done.

The interface is deliberately small — four functions:

| Function | What it does |
|----------|-------------|
| `storage_flush` | Persist a complete build payload |
| `storage_query_builds` | Historical build list |
| `storage_query_flaky_tests` | Flaky test rankings over a window |
| `storage_query_heal_stats` | Healing effectiveness stats |

One write, three reads. The write is a single call at build completion
— everything batches into one JSON payload and ships in one HTTP
request.

![Storage backend architecture](images/storage-backend-architecture.svg)

## Why One Flush Instead of Four Writes

The original issue spec had four separate write functions — one each
for build summary, phase detail, heal events, and test results. The
decision review caught the problem: if everything batches at
completion anyway, four functions that are always called together from
the same place is unnecessary indirection. A single
`storage_flush(json)` honestly reflects the actual call pattern. The
Worker decomposes the payload into tables internally.

## Turso at the Edge

The primary backend is Turso — SQLite at the edge, 5 GB free, 500M
reads per month. For a system that produces maybe 50 KB per build,
that's effectively unlimited.

The interesting design choice was where the Worker lives. I initially
planned a separate Worker per backend type, following the R2 publish
pattern. The decision review pointed out the contradiction: if a
future Turso dashboard backend would share the same database, two
Workers hitting one DB is wasteful. We ended up with a shared Worker
at `backends/turso/worker/` that routes by URL prefix —
`/storage/...` now, `/dashboard/...` when the follow-on issue lands.
Single deployment, single auth, single schema migration path.

The Worker handles schema creation idempotently on first flush, runs
batch inserts inside a transaction, and serves query endpoints that
aggregate across builds. The flaky test query joins `test_failures`
with `builds` to compute failure rates over a sliding window. The
heal stats query does the same for self-healing effectiveness —
repair rate and retry success rate by failure class.

## What Doesn't Get Stored

The original proposal was to store all 90,000 individual test results
per build. The decision review did the maths: at 10 builds per day,
that's 5.4 GB per month of test data alone — blowing through Turso's
free tier within weeks. And the current pipeline doesn't even produce
individual test data. `provider_parse_stats` extracts aggregate counts
and the top-5 failures, not all 90K results.

The revised approach stores individual results only for failing and
flaky tests. That's what drives debugging and flaky detection —
passing tests don't contribute to either analysis. Volume drops by
roughly 100x, and no new data extraction pipeline is needed.

## The Dashboard Independence Question

One question that surfaced during design: does storage require a
dashboard backend? The answer is no — they're independent. You can
run `dashboard: none` with `storage: turso` and get full historical
analytics without any real-time dashboard. The flush step reads
whatever the dashboard has (`dashboard_read_progress`), and if the
dashboard is `none`, the assembler handles the empty response
gracefully.

The mental model: dashboard is what's happening now, storage is what
happened over time. Different time horizons, independent
configuration, potentially shared infrastructure underneath.

## What This Opens Up

With historical data in a queryable store, three things become
possible that weren't before: a flaky test tracker that ranks tests by
how often they fail across builds, DORA metric approximations computed
from build history, and healing effectiveness reports that tell you
whether the self-healing system is actually earning its keep. The DORA
computation sits downstream as a utility script — it's analytics over
`query_builds` data, not part of the storage interface itself.

The follow-on issue — a Turso dashboard backend — would let someone
run entirely on Turso with no Cloudflare account at all. Same Worker,
different routes, shared database.
