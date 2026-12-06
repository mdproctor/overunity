---
layout: post
title: "13 Minutes of Nothing: Finding the Setup Tax in build-level.sh"
date: 2026-12-06
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [performance, ci, build-level, provider, casehub-all]
---

# 13 Minutes of Nothing: Finding the Setup Tax in build-level.sh

Overunity's level jobs were taking 16 minutes where mvn-all took 3. I assumed the reusable workflow architecture was the problem — composite action vs `workflow_call`, the Node.js overhead per step, the double checkout. The issue title said as much.

The step-level timing data said otherwise. The GitHub Actions steps — checkout, java setup, cache restore, artifact download — took 22 seconds total. The entire regression was inside a single step: `build-level.sh`, which GitHub reports as one "Build" block.

The script has built-in timing instrumentation. For L5 drafthouse:

```
setup=802s  build=123s  artifact=1s  total=926s
```

The build itself — 123 seconds — matches mvn-all's 103 seconds. The 802-second setup is where 13 minutes disappeared.

## What was hiding in the setup phase

Three things were running before every Maven build, at every level:

**Base module rebuild.** `provider_install_base` ran `mvn install` on parent and platform at every level job. Two JVM cold starts, a recursive platform build (without the `-N` flag mvn-all used), all to produce artifacts that the prepare job had already built and uploaded. This alone accounted for 500-600 seconds.

**Triple JAR validation.** Three separate passes walked the Maven cache checking artifact integrity: a Python CRC scan via `zipfile.testzip()`, a per-dependency magic byte check, and a full cache walk with `xxd`. Each was added at different times to diagnose infrastructure corruption. All three ran on every build, every level, unconditionally.

**Base module submodule init.** `git submodule update --init --depth=50 $BASE_MODULES $REPOS` fetched parent and platform source code at every level — source code that was never read, because the artifacts were already in the cache.

![Before and after timing breakdown](images/perf-parity-before-after.svg)

## The fix

Three changes, all to `build-level.sh` and the provider interface:

**Replace base install with a cache presence check.** Level jobs no longer rebuild parent and platform. A new provider function, `provider_check_base_cached`, scans the cache for POM presence and fails fast if anything is missing. The prepare job still runs the full install — that's its job. Level jobs just verify the artifacts arrived.

The existing `provider_check_base_installed` couldn't be reused — it reads `$mod/pom.xml` to extract GAV coordinates, which requires the base module submodule to be initialised. Since we're dropping base modules from submodule init, the new check works from cache state only: `$CACHE_PATH/$ARTIFACT_GROUP/`.

**Move CRC validation to diagnostic mode.** The Python `zipfile.testzip()` scan is now behind `OVERUNITY_DEEP_VALIDATE=true` — an opt-in flag for active infrastructure triage. The cheap magic byte checks (verify-artifacts.sh, validate-cache.sh) stay on the hot path at ~1 second each. If a corrupt JAR slips past, the self-healing path in `run-with-progress.sh` catches it at build time — that machinery was already there.

**Init only the repos being built.** Submodule init drops `$BASE_MODULES` from its argument list. For L5 drafthouse, that changes `parent platform drafthouse` to just `drafthouse`. Depth is now configurable via `build.submodule-depth` in overunity.yaml, defaulting to 50.

## What this means for the pipeline

Expected setup time drops from ~800 seconds to ~25 seconds — submodule init for the level's repos, a cache presence check, and a magic byte scan. The actual Maven build is unchanged. For casehub-all's 7-level sequential chain, that's roughly 90 minutes of setup overhead removed from the critical path.

The diagnostic validation isn't gone. It's available when needed, via an env var, for the sessions where you're actively hunting corrupt artifacts. What changed is that it no longer runs by default on every build, every level, every time.
