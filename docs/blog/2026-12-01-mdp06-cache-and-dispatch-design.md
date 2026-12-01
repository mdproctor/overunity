---
layout: post
title: "One Build Infrastructure"
date: 2026-12-01
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [cache, dispatch, architecture, cloudflare, design]
series: issue-76-extract-cache-mgmt
---

# One Build Infrastructure

I started this session looking at #76 — "extract cache management into a reusable script." Two patterns from casehub-all's finalize step (partial-save on failure, regression guard on JAR count) needed extracting into an overunity script. Small issue. Low complexity.

Then I looked at the queue. #79 (repo-level warm cache), #80 (org Maven proxy), #77 (local backend) — all caching concerns, all queued independently. And the overlap was obvious: designing #76 in isolation would produce a script that #79 would immediately subsume. I'd be building something to tear down.

So I pulled the thread.

## The abstraction that isn't code

The first question was what the shared abstraction looks like. Five rules govern caching across every execution context — CI runners, an org-wide proxy, and developer laptops:

1. Cache releases permanently (Maven releases are immutable by convention)
2. Never cache SNAPSHOTs (mutable — caching them causes cross-repo contamination)
3. Never cache metadata files (they change on every publish)
4. Verify after resolve (corrupt downloads are the #1 CDN failure)
5. Strip own artifacts from the dependency cache

The temptation was to build a shared code abstraction that all three layers call. But the layers enforce these rules at completely different granularities. L1 (CI) does batch directory caching via `actions/cache`. L2 (org proxy) makes binary per-HTTP-request decisions. L3 (local) doesn't actively manage the cache at all — `~/.m2` just persists.

A code-level abstraction here would be a leaky fit. What's shared is the *policy*, not the implementation. So the abstraction is a reference document — `docs/cache-policy.md` — that each layer references while implementing the rules in its own natural way.

## Overunity for single repos

The bigger realisation was that overunity has matured enough to be the CI for individual repos, not just the multi-repo orchestrator. Each casehub repo currently has its own `publish.yml` — 30 independent workflows, each reinventing dependency caching, build flags, and downstream triggering. A single-repo build is just a degenerate case of reactor.yml's topology: one level, one repo, one-entry matrix. Everything else — warm cache, self-healing, provider flags — comes free.

This reframed the entire cache design. L1 isn't a new deliverable — it's reactor.yml working correctly for the single-repo case. The work is an audit against the cache policy and implementing the two #76 patterns (partial-save and regression guard) that are still missing.

## The cascade problem

This is where the session got interesting. I asked Claude to explore how casehub's individual repos do their CI chaining. What came back was a `repository_dispatch` cascade — each repo's `publish.yml` hardcodes its downstream repos and fires `upstream-published` events at all of them:

```bash
for repo in scaffold openclaw claudony workers aml devtown ...; do
  gh api repos/casehubio/$repo/dispatches \
    -f event_type=upstream-published
done
```

Engine triggers 14 repos. Platform triggers 13. Each triggered repo builds, publishes, and triggers *its* downstreams. No deduplication — if `ledger` and `eidos` both complete simultaneously and both have `neocortex` as a downstream, `neocortex` builds twice. No topology awareness. Fire-and-forget.

Overunity already knows the topology. The fix writes itself: replace the crude cascade with a coordinator that consults the dependency graph, deduplicates, and dispatches only the repos that actually need rebuilding.

![Cache layers and topology-aware dispatch architecture](images/cache-and-dispatch-layers.svg)

## Cascade intelligence

Not every push needs to cascade. A README change in engine shouldn't trigger 14 downstream builds. So cascade is opt-in by default, with path-based intelligence:

- `.md`, `docs/`, `src/test/` — never cascade (can't affect downstream builds)
- `pom.xml` — auto-cascade (dependency changes propagate)
- `src/main/java` — suggest ("Java source changed — add `[cascade]` if API-affecting")
- `[cascade]` / `[no-cascade]` in the commit message — developer override

The safety net: casehub-all's regular full builds catch anything a missed annotation would have triggered. No change is permanently invisible.

## Where the design review pushed back

We ran the decisions through a review pass, and it caught real gaps. The biggest was the coordinator architecture — I'd put it in a GitHub Actions workflow in casehub-all, thinking "zero new infra." The reviewer pointed out this was dependency inversion: putting platform capability back in a consumer repo. Worse, the deduplication mechanism I'd hand-waved requires persistent state that GitHub Actions can't provide.

The fix was obvious once stated: a Cloudflare Worker coordinator with a Durable Object for state. Overunity already uses this pattern for the dashboard and R2 Workers. KV gives you eventual consistency; Durable Objects give you strong consistency — which matters when two repos complete simultaneously and you need to deduplicate before dispatching.

The reviewer also caught that deriving the dependency graph from pipeline.yaml levels (all L1 depends on all L0) over-approximates to the point of uselessness — it triggers the same repos as the crude cascade, just in waves. The fix: parse actual Maven dependency edges from POM files. Marginal infrastructure cost given we're building a coordinator anyway.

## What's next

The design produced a 751-line spec covering five deliverables: cache policy, L1 audit, L2 Maven proxy, L3 local backend, and topology-aware dispatch. The implementation plan breaks it into 10 tasks across 6 batches, each a safe wrap point.

Phase 1 is the cache foundation — policy doc, reactor.yml audit, partial-save and regression guard. It lands value immediately and validates that reactor.yml handles the single-repo case. The dispatch architecture (Phase 3) is the most ambitious piece — a Cloudflare Worker coordinator with time-windowed deduplication, cycle detection, and HMAC-authenticated webhooks. It replaces 30 repos' hardcoded cascade logic with one topology-aware system.

The thing that made this session productive wasn't any single issue — it was the decision to design them together. #76 alone would have produced a script that #79 immediately subsumed. #79 alone would have missed the dispatch opportunity. The queue had the pieces; the design connected them.
