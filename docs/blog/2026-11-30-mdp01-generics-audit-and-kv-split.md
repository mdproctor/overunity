---
layout: post
title: "Generics audit and KV split — restoring events within the write budget"
date: 2026-11-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [cloudflare, kv, events, generics, provider-abstraction]
---

# Generics audit and KV split — restoring events within the write budget

Two threads today. The first was mechanical: clearing Maven-specific assumptions from the orchestration layer. The second was the one that mattered — splitting the Cloudflare KV storage to bring back push-based event notifications.

## Clearing the Maven assumptions

Overunity was extracted from casehub-all, a 30+ repo Maven monorepo. The extraction gave us pluggable providers (Maven, npm, Gradle, Rust, .NET, custom) and clean interfaces, but the core scripts still had Maven leaking through in ways that would confuse anyone trying to use a different provider.

Four issues landed, each one removing a different kind of leakage:

**Fallback defaults in reactor.yml.** Every level job had `|| '~/.m2/repository'` appended to the cache path — 35 occurrences across 7 levels. `read-config.py` already guarantees `cache-path` is populated with a provider-appropriate default, so these were dead code that silently assumed Maven. Replaced with a validation step that fails fast if `cache-path` is somehow empty.

**Self-healing in the core script.** `run-with-progress.sh` contained Maven-specific repair logic mixed in with generic infrastructure healing — `.lastUpdated` marker cleanup, Jandex index corruption detection, `pom.xml` references in LOC counting. We extracted all of it into a new `provider_heal()` function in the Maven provider. The core now detects failure classes generically (network, OOM, disk, TLS, etc.) and delegates provider-specific repair to `provider_heal`. Claude caught two bugs in the first implementation during review: diagnostic `echo` statements were going to stdout and getting captured into the heal-class string, and `grep -qF ""` matches everything (breaking mode detection for providers that return empty skip-tests flags).

**Build file fallback.** `build-level.sh` had `provider_build_file 2>/dev/null || echo 'pom.xml'` — all six providers implement the function, so the fallback was dead code. Now errors out instead.

**Package names.** The Cloudflare Worker package.json files still said `casehub-packages` and `casehub-ci-dashboard-worker`. Two-line rename.

## The KV split

The real work. Overunity's live dashboard runs on a Cloudflare Worker backed by KV storage. When we stripped event emission to stay within the free-tier write budget (1,000 writes/day), we lost push-based notifications entirely — `watch-events.sh` had nothing to poll. The underlying problem was that the Worker was parsing and rewriting a single 700KB `progress` key on every phase merge.

![KV storage split — before and after](images/kv-split-before-after.svg)

The fix splits `progress` into two KV keys: `current` (~30KB, the active build with phases) and `history` (~700KB, archived builds). Phase merges now parse 30KB instead of 700KB. Events are embedded directly in `current.events[]` during phase status transitions — the same KV write that updates the phase also records the event. Zero additional writes.

The write budget is essentially unchanged: 2 writes for init (current + history), ~72 for phase merges (current only), 2 for finalize (current + history) = 76 per build. The old budget was ~74.

The GET `/progress` endpoint merges both keys before responding, so the dashboard and `init-dashboard.py` see the same response format as before. No script changes needed — the Worker handles the split transparently.

The review caught a critical bug: `update-progress.sh` finalize calls `dashboard_write_init` (which sets `X-Init: true`) for both init and finalize writes. I had the Worker checking `isInit` before checking `data.current === null`, which meant the finalize path was dead code — it would have overwritten the real build data with an empty object on every finalize. Reordering the conditions fixed it. The review also flagged that the 50-event cap was too low for a 72-phase build generating ~144 events (started + completed per phase), so we raised it to 200.

## casehub-all comparison

I also ran a comparison between overunity's scripts and their ancestors in casehub-all. Overunity is ahead in almost every file, but seven gaps surfaced — three high-priority fixes (pre-build resolution cache clearing, warm-cache SNAPSHOT contamination, a pipe-to-while subshell bug in `publish-packages.sh`), one medium improvement (timing data for test slice rebalancing), and three Maven metadata fixes. All seven are filed (#57–#63) and queued.

The next session picks up from this queue. The generics audit has more items waiting (#34 and the deferred items), but the casehub-all fixes and the remaining event work take priority.
