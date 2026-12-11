---
layout: post
title: "The Silent Trap: When Zero Logging Means Zero Diagnosis"
date: 2026-12-11
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [debugging, observability, cloudflare, dashboard]
series: issue-116-phase-batch-fix
---

# The Silent Trap: When Zero Logging Means Zero Diagnosis

Phase-update batches stopped reaching the dashboard Worker. The init
and finalize calls worked fine — authenticated, correct tokens, correct
URLs. But zero phase metadata appeared: no durations, no module counts,
no test stats. Every phase showed green (from the conclusion fix) but
with no substance behind it.

The frustrating part: we couldn't tell *what* was wrong because the
entire deferred batch path was designed to be invisible.

## The deferred batch architecture

When a level job builds N repos, each repo's terminal result is written
to `/tmp/phase-result-<name>.json` by `run-with-progress.sh --defer-result`.
An EXIT trap in `build-level.sh` collects all these files into a JSON
array and sends one PUT to the Worker's `/phases` endpoint. This
replaced N individual HTTP calls with one batch — a KV budget
optimisation from #71.

The architecture was sound. The observability was not.

## Three layers of silence

![Deferred batch path before and after](images/2026-12-11-deferred-batch-diagnostics.svg)

**Layer 1: The trap had no voice.** `cleanup_deferred` had zero
`::notice::` or `::warning::` output on the happy path. If it ran and
found files and sent them successfully — silence. If it ran and found
*no* files — silence. If it didn't run at all — silence. All three
states produced identical CI logs: nothing.

**Layer 2: curl swallowed HTTP errors.** `dashboard_write_phases` used
`curl -sf ... > /dev/null`. The `-s` flag suppresses progress. The `-f`
flag makes curl fail silently on HTTP errors (no response body). The
`> /dev/null` discards any remaining output. A 401, 409, or 500 from
the Worker was indistinguishable from success.

**Layer 3: The Worker couldn't count what it couldn't see.**
`trackMetric(current, 'http_requests')` was called *inside* the
`if (current?.phases)` guard. If the Worker received a request but
`current` was null or had no `phases` array, the request was processed
(silently dropped), and the metric was never incremented. The
`_metrics.http_requests` counter — the one diagnostic we had — was
lying by omission.

## The fixes

**Layer 1:** `cleanup_deferred` now logs file count, batch size in
bytes, and call result via `::notice::`. Every execution path produces
visible output.

**Layer 2:** `dashboard_write_phases` uses `curl -s -o /dev/null -w
'%{http_code}'` and checks the response code. Non-200 responses produce
a `::warning::` with the actual HTTP status.

**Layer 3:** `trackMetric` moved before the `if (current?.phases)`
guard in both the batch and single-phase handlers. Requests are counted
whether or not the phase merge succeeds.

## The lesson

A silent failure path is not a robust failure path. The deferred batch
was designed to not break builds — `|| echo "::warning::..."` caught
errors from the subprocess. But it was designed to report only failure,
never success. When the failure handler itself was silent (because
curl's `-sf` suppressed the error that would trigger it), the entire
diagnostic chain collapsed.

The fix is not more error handling. It's positive confirmation:
"I ran. I found N files. I sent M bytes. The server said 200." When
that line doesn't appear, you know the trap didn't fire. When it says
"found 0 files," you know where to look next. Absence of evidence is
only evidence of absence when you've established what presence looks
like.
