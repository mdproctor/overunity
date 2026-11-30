---
layout: post
title: "Six Providers, One Contract"
date: 2026-11-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [contract, providers, warm-cache, consumer-api]
---

# Six Providers, One Contract

Overunity had a Maven problem hiding in provider-agnostic clothing. The consumer config — `pipeline.yaml` and `overunity.yaml` — used `pom:` for build file overrides and `maven_extra:` for per-repo args. The warm-cache job in `reactor.yml` passed `-f $BUILD_FILE --batch-mode -ntp` directly — Maven flags hardcoded into the orchestration layer. And four of six providers silently ignored the `build_file` argument in `provider_build_cmd`, which meant overrides from `pipeline.yaml` did nothing for npm, Gradle, Rust, or .NET consumers.

None of this mattered while Maven was the only consumer. It matters now because the consumer contract — the YAML files a team writes once to adopt overunity — should survive an upgrade without reconfiguration. If I rename an internal variable, that's my business. If I rename a config key, that's the consumer's problem.

![Before and after: build file contract](images/build-file-contract-before-after.svg)

The fix separates three concerns that were tangled:

**Consumer config** says *what* to build. The keys are provider-agnostic: `build-file:` replaces `pom:`, `extra-args:` replaces `maven_extra:`. A team using npm writes `build-file:` the same way a Maven team does — the config doesn't know or care which build tool is behind it.

**Orchestration** resolves *which* file. `build-level.sh` takes the provider's default build file name, constructs the path (`$repo/$BUILD_FILE`), applies any override from `build-file:` in the pipeline, and passes the resolved path to the provider. The resolution logic is provider-agnostic — it doesn't know whether it's handing over a `pom.xml` or a `Cargo.toml`.

**Providers** know *how* to use it. `provider_build_cmd(repo, build_file)` takes the resolved path and wraps it in the right flags: Maven uses `-f`, Cargo uses `--manifest-path`, Gradle uses `-b`, npm extracts the directory with `dirname`. Each provider owns its tool-specific invocation.

The warm-cache had a subtler problem. `provider_warm_cache_cmd()` returned a multi-line string — Maven's implementation echoed five lines for dependency resolution and surefire pre-fetching. But GitHub Actions' `echo "key=value"` format captures only the first line of a multi-line value. The surefire commands were silently dropped on every build. Claude caught this during the decision review — the initial proposal was a single per-repo function, but that lost Maven's global one-time setup (surefire version detection). We landed on a two-phase interface: `provider_warm_cache_init()` for global setup, `provider_warm_cache_repo(repo, build_file)` for per-repo warming. Both return single-line commands, sidestepping the truncation problem entirely.

The compliance test is what gives the contract teeth. For each provider, it calls `provider_build_cmd("repo", "custom-dir/build-file")` and verifies the output references the custom path. If a future contributor adds a provider and skips the `build_file` argument, CI catches it. The test accounts for npm's `dirname` pattern — checking for either the full path or its directory in the output.

One thing this opens up: a consumer can now override the build file for any provider, not just Maven. A Gradle project with a non-standard `build.gradle` location, a Rust workspace with a nested `Cargo.toml`, an npm monorepo where `package.json` isn't at the repo root — all configurable the same way in `pipeline.yaml`, and the override actually works.
