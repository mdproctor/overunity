---
layout: post
title: "Batch or Bust: Collapsing N Worker Calls to One"
date: 2026-12-02
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [cloudflare, dashboard, free-tier, performance]
series: issue-071-client-side-phase-batching
---

# Batch or Bust: Collapsing N Worker Calls to One

The dashboard update path had been accumulating dead code since the
write coalescing work (#22) and cache-first writes (#70). Two of the
three original code paths in `update-progress.sh` were doing nothing
useful: the `phase` mode was never called in production, and the
`finish` command was reading ~36 KV keys per build that always
returned `{}`. The phase-file KV keys those reads targeted don't
exist — the Worker merges everything into `current` on write.

I wanted to clean up the dead code, but the surviving path had its own
inefficiency. When `build-level.sh` runs five repos in a level, each
repo sends its own completion PUT to the Worker — five separate
invocations, five reads of `current` from cache, five merges, and
potentially multiple KV checkpoints. The Worker was doing the right
thing on each individual request, but the caller was making too many
of them.

![Phase batching before and after](images/phase-batching-before-after.svg)

The fix has two parts: a batch endpoint on the Worker, and deferred
result collection on the client.

The Worker side was a straightforward extraction. The inline phase
merge logic — 50 lines of name matching, status comparison, event
tracking, and checkpoint arithmetic — became two functions:
`mergePhase` and `shouldCheckpoint`. The new `/phases` endpoint loops
over an array and calls `mergePhase` per item, then makes a single
checkpoint decision based on the total transition count. Ten
transitions in one batch produce at most one KV write, not two.

The client side is where the design gets interesting. Each repo's
completion result needs to reach the dashboard even if a later repo
fails. If repo B crashes after repo A succeeds, repo A's success must
not vanish. The solution is a `--defer-result` flag on
`run-with-progress.sh` that writes the phase JSON to a temp file
instead of sending it immediately, plus an EXIT trap in
`build-level.sh` that collects all deferred files and sends them as
a single batch. The trap fires on any exit — success, failure, or
crash — so deferred results are never lost. The crash trap in
`run-with-progress.sh` itself still sends directly, because if the
script crashes before writing the deferred file, there's nothing for
the EXIT trap to collect.

There's a subtlety in the event emission path. The `phase-batch`
command needs to call `events_emit` per phase in the array, not just
send the batch to the dashboard. The webhook and github-artifacts
events backends depend on client-side emission — only the
cloudflare-kv backend embeds events server-side in the Worker. Miss
this and downstream subscribers stop getting phase completion events.

The dead code cleanup was satisfying. The `phase` mode and its
read-modify-write-full-progress approach — 45 lines that existed
solely because the original design didn't have parallel-safe writes —
is gone. The 36 no-op HTTP GETs per build from `finish` are gone.
The `--parallel` flag on `run-with-progress.sh`, which was present on
every single call site and had become the only mode anyone used, is
gone. The surviving command was renamed from `phase-file` to
`phase-update` to reflect what it actually is.

This is the last piece of #69 (Cloudflare free-tier cost reduction)
alongside #74's migration of build history from KV to R2. The daily
KV write budget for a 10-build day sits at roughly 90 writes — 9% of
the 1,000/day free-tier limit. When I started #69, we were bumping
into 429 errors on busy days. That problem is structurally gone.
