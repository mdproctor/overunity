---
layout: post
title: "Debounce Phase Transitions"
date: 2026-12-01
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [dashboard, cloudflare, performance, free-tier]
---

# Debounce Phase Transitions

Every phase transition in a build sends an HTTP PUT to the dashboard Worker. For casehub-all with 36 phases, that's two PUTs per phase — one for `in_progress`, one for `success` — plus a GET before each to read back the `started` timestamp. 144 HTTP calls per build. The `in_progress` write is synchronous and blocks the build start by 200–500ms. For phases that complete in under five seconds, that state is never visible to anyone. The dashboard cache TTL is 25 seconds — a phase that lasts two seconds transitions from pending to success between polls.

The question was where to put the debounce. Three layers could own it: `run-with-progress.sh` (the build lifecycle), `update-progress.sh` (the communication layer), or the Cloudflare Worker itself. Only `run-with-progress.sh` knows both the start time and the completion time in the same process. The other two would need cross-process coordination or Durable Objects. The boundary picked itself.

The pattern is a deferred background send. When a phase starts, a background process sleeps for three seconds and then sends `in_progress`. If the build finishes first, `kill` cancels the sender and only the final status goes out — with the start timestamp passed along so duration is still accurate. For slow phases, the sender fires normally and the flow is identical to before, minus one wasted GET.

![Phase write path — before vs after debounce](images/debounce-before-after.svg)

The `started_at` passthrough turned out to be the cleaner win. `update-progress.sh` previously read the existing phase file back from the Worker to get the `started` timestamp — a GET that returned `{}` for every new phase. By accepting `started_at` as an optional fifth argument, the GET is eliminated unconditionally. Even slow phases benefit: two PUTs instead of two PUTs plus two GETs. The argument is optional, so callers that don't pass it get the old behaviour.

The threshold is layered the way every other overunity setting works: a hardcoded default (`:-3` in bash), overridden by `OVERUNITY_PHASE_DEBOUNCE`, populated from `dashboard.debounce` in `overunity.yaml` via `read-config.py`. Consumers who need every `phase.started` event set it to zero.

One thing the code review caught: the deferred sender wasn't passing `started_at` to its own `in_progress` call, so slow phases were still doing a wasted GET. A one-line fix — `PHASE_START_ISO` is inherited by the subshell — but it would have silently cost 16 GETs per build without the review spotting the gap between the spec's impact table and the actual code.

The Worker is unchanged. It handles whatever arrives — one transition or two, both produce correct state. The debounce is entirely client-side, which means every backend (Cloudflare, GitHub Pages, `none`) benefits without knowing about it.

For casehub-all: 144 HTTP calls drop to 52. The synchronous latency that blocked every phase start is gone for fast phases and replaced by a background sleep for slow ones. The free-tier KV budget shrinks from ~36 transitions to ~16–20, saving another one or two checkpoint flushes.
