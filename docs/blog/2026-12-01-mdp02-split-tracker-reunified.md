---
layout: post
title: "Split Tracker Reunified — Two Repos, Diverging Code, One Cleanup Session"
date: 2026-12-01
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [repo-hygiene, migration, build-fixes, website]
---

# Split Tracker Reunified — Two Repos, Diverging Code, One Cleanup Session

I went to start work on issue #73 and noticed something wrong. A casehub-all session had just filed overunity#9 — but we were already at #73. The issue counter didn't match because the issues were going to two different repos: `mdproctor/overunity` (74 issues, all the real development) and `casehubio/overunity` (9 issues, filed by casehub-all sessions that were pointing at the wrong org).

Neither was a fork. Two independent repos with the same name, diverging histories, and separate issue trackers. The kind of thing that starts small and compounds.

![Before and after the migration](images/casehubio-split-migration.svg)

Worse than the split tracker: casehubio had two commits with real fixes that never made it to mdproctor. These weren't duplicates — the casehubio repo had genuinely better code in three places.

## The Fixes That Were Stranded

**Submodule depth.** `--depth=1` fails when a submodule is pinned to a SHA that's not at branch tip. casehubio had already bumped this to `--depth=50`. Simple, but the kind of thing that causes intermittent CI failures that are miserable to debug.

**`-DinstallAtEnd=true`.** Maven's `-T 1C` lets threads read partially-written JARs from `.m2` during install — MNG-6843. The symptom is an intermittent `cannot access` javac error at `[1,1]` that disappears on retry. casehubio had the fix; mdproctor was still hitting this in production.

**Repo-name artifact collection.** The old approach used timestamp diff — snapshot before build, snapshot after, `comm -13` the difference. This was lossy. If a JAR's mtime didn't change (same content rebuilt), it wouldn't appear in the diff and wouldn't get uploaded for the next level. casehubio replaced this with a repo-name pattern match: collect everything under `${ARTIFACT_GROUP}-${repo}*/` and `${repo}*/`. Deterministic, no timing dependency.

**POM cycle scanner.** The original `check-cycles.py` was 90 lines of basic Kahn's algorithm. casehubio rewrote it to 270+ lines with POM scanning mode (`--scan-poms`), undeclared dependency detection, and build-order-aware cycle breaking — where cycles exist in the actual dependency graph but are broken by the CSV-declared build order, they're reported as backward edges rather than failures.

The merge wasn't a straight cherry-pick — the histories had diverged. mdproctor had added test-only mode support, timing breakdown, and build-file overrides to `build-level.sh` that casehubio didn't have. I ported the casehubio improvements into mdproctor's version, keeping both sides' additions.

## The POM Scanner's Own Bug

The ported cycle scanner had a known issue (#75): scanning a real casehub checkout produced 333 false positives. Two causes — worktree directories containing checked-out copies of other repos escaped the skip filter, and artifactId collisions between repos (the same name in two places) got attributed to whichever repo was scanned first.

The fix was two-part: expand the skip patterns (`worktrees`, `.worktrees`, `build`, `dist`, `.overunity`) and limit scanning to modules declared in each repo's root `pom.xml`. A new `_get_declared_modules()` function reads the `<modules>` section and `_is_module_pom()` now rejects any POM whose top-level directory isn't in that set.

## Hero Card

The website's hero section was leading with features — "parallel pipelines, self-healing builds, live dashboard." The issue (#78) argued it should lead with the pain instead. Every developer who's debugged a Maven Central outage knows the feeling.

The new headline: **"Build 30 repos reliably on unreliable infrastructure."** Four bullets underneath: warm cache, self-healing, fail fast, works on a plane. The subtitle names the specific failures: "Maven Central 429s. CDN 503s. Corrupt JARs. Cache evictions."

## Build Reliability Trio

Three of the migrated issues form a coherent set — same problem (Maven Central dependency) at different layers:

- **#80** Org Maven proxy — Cloudflare Worker + R2 caching Maven Central for all repos
- **#76** Cache management extraction — partial-save on failure, regression guard
- **#77** Local backend — aggregator POM, offline mode, zero-network local builds

I queued them in that order and cross-referenced each with how the layers interact. They're worth designing as a whole rather than implementing piecemeal — the proxy feeds the cache that the management script protects, and the local backend should use the same provider flags.

## What This Opens Up

The casehubio repo is now a dead end — all issues closed with migration comments, all code ported. The next casehub-all session needs its config updated to point at mdproctor/overunity. Once that's done, the split is fully resolved.

The build reliability trio is the more interesting follow-up. Right now, every CI cold start across 30 repos downloads ~1.5GB from Maven Central independently. The R2 proxy (#80) would make that a ~50ms R2 hit instead of a ~500ms Maven Central fetch with 429 risk. That's the kind of infrastructure improvement that compounds across every build, every repo, every day.
