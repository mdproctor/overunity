---
layout: post
title: "One Number for CI Health"
date: 2026-12-03
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [dashboard, analytics, health-score]
---

# One Number for CI Health

The overunity dashboard already had pass rate, heal rate, flaky test count,
build duration — five charts, each telling part of the story. The question
that kept nagging: is CI healthy *right now*? Not "what's the pass rate" or
"how many flaky tests this week" — just: is it good, is it okay, or is
something going wrong?

The answer is a composite health score. A single number, 0–100, computed
over a rolling window.

## The formula

Four components, weighted:

| Component | Weight | What it measures |
|-----------|--------|-----------------|
| Pass rate | 0.40 | Test failures across all builds in the window |
| Heal effectiveness | 0.25 | How often self-healing repairs actually work |
| Time stability | 0.20 | Build duration consistency (coefficient of variation) |
| Flaky rate | 0.15 | Proportion of flaky tests to total tests |

The composite: `score = 100 × (w1×pass_rate + w2×heal_eff + w3×time_stab + w4×(1 - flaky_rate))`.

Time stability is the one that might surprise people. A CI system where builds
take 20 minutes one day and 60 minutes the next has a problem even if
everything passes. The coefficient of variation captures that instability —
high variance relative to the mean pushes the score down.

All weights are configurable in `overunity.yaml`. The defaults are opinionated
but defensible: test pass rate matters most, healing effectiveness matters if
you have self-healing turned on, and flaky tests are a tax on developer
attention even when builds are green.

## Graceful degradation

The interesting design question was what to do when a component has no data.
A project with no self-healing enabled shouldn't be penalised for having no
heal data. The solution: when a component has no data in the window, its
weight redistributes proportionally to the remaining components. No healing
data? Pass rate's weight goes from 0.40 to 0.53, and the score reflects
what *can* be measured.

A single build can't have time instability, so `time_stability` defaults
to 1.0. Zero builds returns `null` — the gauge hides entirely.

![Health score data flow](images/health-score-architecture.svg)

## The trend problem

A score by itself is a snapshot. "82" means nothing without direction — is
it climbing from 60 or falling from 95? The endpoint returns daily scores
for twice the window (default: 14 days). The dashboard adapts to data
density: a sparkline when there are 5+ data points, an arrow with delta
when there are 2–4, and just the number when there's only one day of
history.

This matters for new overunity adopters. Day one: just a number. Week two:
an arrow. Week three: a sparkline. The gauge gets more useful as history
accumulates, without demanding data it doesn't have yet.

## Where it's computed

Server-side, in the Turso Worker. The alternative was computing it client-side
from the existing `/storage/builds` data the dashboard already fetches. I went
server-side for two reasons: the SQL aggregation is fast and keeps formula
logic out of the dashboard HTML, and the endpoint can return the daily series
without the client needing to fetch and group raw builds itself.

The endpoint joins `builds` and `heal_events` for the double-window period,
groups by date for the daily series, and computes the coefficient of variation
in JavaScript (SQLite has no STDEV). One query, one response, one render.

## What this opens up

The health score is the first derived metric in overunity — everything
else has been raw data. The same pattern (query Turso, aggregate, return
structured JSON) could serve other composite views: a reliability score
per repo, a "which phase is the bottleneck" ranking, or a flaky test
impact score weighted by how often each flaky test blocks a green build.

The configurable weights also open the door for per-team tuning. A team
that doesn't use self-healing can zero out that weight entirely. A team
with a known flaky test problem can bump `flaky_rate` to 0.3 and watch
whether their cleanup efforts actually move the number.
