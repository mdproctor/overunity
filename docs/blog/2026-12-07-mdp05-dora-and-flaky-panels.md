---
layout: post
title: "DORA metrics and flaky test tracking — two panels from the same playbook"
date: 2026-12-07
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [dashboard, dora, flaky-tests, turso, metrics]
---

# DORA metrics and flaky test tracking — two panels from the same playbook

Both #28 and #26 landed in the same session because they're structurally
identical: a Turso Worker endpoint that computes metrics from existing
tables, a storage interface shell function that wraps the HTTP call, and
a dashboard card that renders the result with sparklines. Once the first
one was done, the second was fill-in-the-blanks.

![Dashboard to storage stack](images/dora-flaky-dashboard-stack.svg)

## DORA-lite

Four metrics engineering leadership asks for, computed from data we
already store. Build frequency, lead time (started → finished), failure
rate, and MTTR — all from the `builds` table. No schema migration, no
new tables, no payload changes.

The endpoint uses the same double-window pattern as the health score:
fetch 2× the requested window, split at the midpoint, compute metrics
for both halves. The dashboard shows current values with delta arrows
and sparklines from a per-day series. Toggle between 7d and 30d views.

MTTR was the interesting part. It needs sequential red→green pairing —
walk the builds in order, start the clock on the first failure in a
streak, stop it when a success follows. Consecutive failures don't
start new incidents. SQLite handles this fine; the Worker walks the
result set in JS rather than trying to express it in a window function.

The "lead time" metric is pragmatic, not pure DORA. True commit-to-green
would need a commit timestamp in the flush payload, which doesn't exist
yet. Build duration (started → finished) is what we can measure today,
and it's the actionable number anyway — queue delays are a different
problem with a different fix.

## Flaky test tracker

The existing `/storage/flaky-tests` endpoint already returned a basic
ranking — `flake_count` and a crude `flake_rate` computed against total
distinct builds. The problem: a test that appeared in 4 builds with 2
flakes (50% rate) ranked below one that appeared in 100 builds with 5
flakes (5% rate but higher count). Neither ranking tells you where to
spend engineering time.

The fix: compute `appearances` from `test_results` (how many builds
actually ran this test), derive `flake_rate = flake_count / appearances`,
and rank by `flakiness_score = flake_rate × appearances`. That
algebraically simplifies to `flake_count` — but keeping the components
explicit in the response means consumers can sort by whichever
dimension they care about.

The endpoint also returns a `history` array — the last 20 builds as
binary 0/1 (passed vs flaky). The dashboard renders these as sparklines
in a sortable table, with a ⚠ quarantine flag on anything above 20%
flake rate. Clicking column headers re-sorts client-side.

## The pattern

Both features followed the same three-layer stack: extend or add a
Worker route, add the shell function to the storage interface (turso
and none backends), add a dashboard card. The storage interface
contract means any future backend (Postgres, BigQuery, whatever)
would need to implement the same function — the dashboard doesn't
care where the data comes from.

The dashboard now has five metric panels above the fold: CI Health,
DORA Metrics, Flaky Tests, Self-Healing, and Trends. Each panel fetches
its own endpoint in the `refresh()` Promise.all — no blocking, no
waterfall. If storage is `none`, the panels hide themselves.

What's not here yet: alerting when MTTR exceeds a threshold, automatic
test quarantine that actually skips flagged tests, per-repo filtering
for multi-repo dashboards. Each is a natural extension of the data these
endpoints already compute.
