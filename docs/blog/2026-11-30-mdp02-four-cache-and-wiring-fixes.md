---
layout: post
title: "Four Cache and Wiring Fixes"
date: 2026-11-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [ci, caching, providers, self-healing]
---

# Four Cache and Wiring Fixes

Four issues from the casehub-all comparison, all touching the build lifecycle's caching and artifact pipeline. The common thread: overunity had the right abstractions in place but wasn't using them at the right moments.

![Build lifecycle showing where each fix applies](images/build-lifecycle-cache-fixes.svg)

## The 429 cascade (#57)

Maven caches HTTP 429 rate-limit failures as `.lastUpdated` marker files. Once cached, it refuses to retry that dependency — not just for the module that triggered the 429, but for every subsequent module in the same run that needs the same artifact. One transient rate-limit hit cascades into dozens of failures.

casehub-all solved this by clearing `.lastUpdated` markers *before* each build step. Overunity's self-healing already cleared them *after* failure in `provider_heal()`, but by then other modules had already failed.

The fix is a new provider function, `provider_clear_resolution_cache`. Maven clears the markers proactively; other providers no-op. Called in `build-level.sh` before the build loop — the provider interface does the right thing without the orchestrator knowing anything about `.lastUpdated` files.

## Warm cache contamination (#58)

The warm-cache job runs `dependency:go-offline` to pre-populate the dependency cache. But `go-offline` also pulls in the project's own SNAPSHOT artifacts. These get baked into the warm cache, and subsequent level builds pick up the stale cached SNAPSHOTs instead of the freshly built ones from prior levels.

The provider interface already had the answer: `provider_artifact_paths()` returns exactly the directory where project artifacts live. A new step between dependency download and cache save calls it, deletes the subtree, and the cache stores only third-party dependencies. Generic across all providers.

## The lost counter (#59)

`publish-packages.sh` had two `while read` loops. The first correctly used process substitution (`done < <(python3 ...)`). The second piped into `while` — creating a subshell where `UPLOADED=$((UPLOADED + 1))` increments vanished. The upload count message always read zero for metadata files.

The first loop was the template for the fix. Process substitution, counter persists, done.

## Timing data for slice rebalancing (#60)

This one was interesting because the infrastructure was already built on both ends. `compute-matrices.py` already accepted `--timing-json` for time-based bin-packing of test slices. The dashboard already stored per-module timing via `all_module_times` in `provider_parse_stats`. Nobody had wired them together.

A new step in the config job fetches timing data from the dashboard's previous progress and passes it to compute-matrices. Slices get balanced by actual build times instead of heuristic estimation.

Claude caught something in review that would have made the feature silently inert: Maven's `provider_parse_stats` captures display names from build output — `"Engine Core"`, `"Engine API"` — but `compute-matrices.py` looks up module directory names — `engine-core`, `engine-api`. Every lookup would have fallen through to the heuristic fallback, and nobody would have noticed because the fallback is the current behaviour. The fix normalises keys during extraction.

That's the kind of bug that review exists to find. The feature works, the tests pass, the fallback is graceful — and the new code path never actually conducts. Without the normalisation step, this would have shipped as a no-op dressed up as a feature.
