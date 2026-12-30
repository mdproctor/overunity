---
layout: post
title: "Closing the loop on artifact-install"
date: 2026-12-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [artifact-install, installer, testing, bash, pipeline]
series: issue-139-installer-artifact-install-prompt
---

# Closing the loop on artifact-install

The artifact-install feature — which lets a pipeline level copy Maven JARs from the standard `~/.m2/repository` to wherever the next level's tools actually expect them — was implemented in a cluster of commits back in December. But three issues were still open: test coverage gaps, undocumented flags, and a missing interactive prompt in the installer. This session closed all three.

## What artifact-install is for

The motivation comes directly from the KIE pipeline. When Maven builds KIE artifacts in L1 and pnpm builds `incubator-kie-tools` in L2, there's a complication: `drools-and-kogito` is an npm package that wraps Maven JARs, and it looks for those JARs at `packages/drools-and-kogito/dist/1st-party-m2/repository` — not at `~/.m2/repository`. Without some way to route the artifacts, L2 starts and immediately can't find its dependencies.

The solution is `artifact-install` in `pipeline.yaml`:

```yaml
levels:
  - id: L2
    provider: pnpm
    artifact-install:
      - filter: "org/kie"
        target: "incubator-kie-tools/packages/drools-and-kogito/dist/1st-party-m2/repository"
```

Before the L2 build runs, overunity copies `~/.m2/repository/org/kie/**` into the target path. The filter is a directory path under `~/.m2`, the target is wherever the pnpm package checks. No consumer-specific logic needed in overunity core.

![artifact-install wiring chain](images/artifact-install-pipeline.svg)

The wiring runs through three layers: `compute-matrices.py` reads the YAML and serialises the config into a matrix variable, `build-level.yml` writes it to `/tmp/overunity-artifact-install.json` before the build step, and `build-level.sh` reads that file and does the actual copy. Each layer has a distinct job and the chain is simple to follow.

## Test coverage audit

The existing test for `artifact_install` only covered sliced levels — the case where a level has `repos:` and a `slices:` count. That's one of four code paths in `compute-matrices.py` that propagate `artifact_install` into the matrix.

The three missing paths:

**Plain stacks** (non-sliced, list of repos) — these go through the `else` branch at line 278. If the level declares `artifact-install`, every stack entry should carry it; if not, the key should be absent entirely.

**Object-stack inherit/override** — when stacks are declared as dicts (`{repos: [...], name: ...}`), the stack can either inherit the level's config or override it with its own. Line 244 handles this with `stack.get('artifact-install', artifact_install)`. Both the inheritance case and the override case needed tests.

**Extra-stacks** — a separate list of stacks outside the main slices, each with their own optional `artifact-install`. These need to carry their own config, not the level's.

We added five tests covering all three paths. They all passed immediately against the existing production code, which was the right outcome — the code was correct, just untested.

## The installer prompt

The more interesting piece was the installer. When `setup.sh` detects that L1 is maven and L2 is pnpm, it already knew something interesting was happening. What it did with that knowledge was underwhelming: it added a commented stub to `pipeline.yaml` and printed a warning to the terminal. Both were passive. Users would see the comment in a generated file and the warning in the terminal scroll and think "I'll come back to that" — and then not.

There was also a bug: the stub showed `filter: "org.kie"` (dots), when the filter is a filesystem path that uses slashes (`org/kie`). Small but wrong.

I ran the first-principles analysis on what the installer should actually do. The key observation: at setup time, the installer already knows two things — the provider pairing (maven → pnpm is the trigger) and the `artifact_group` (which is exactly the filter value you need). The only thing it doesn't know is the target path, and that's something only the user can answer. So the right design is a single interactive question:

```
Cross-provider dependency detected: maven L1 → pnpm L2
Does your pnpm workspace wrap Maven artifacts from org/kie? (y/n):
```

If yes, ask for the target path. Generate a filled `artifact-install:` block, not a commented one. If no, still generate a slim comment stub so the user has the structure for later.

![installer prompt: before and after](images/installer-prompt-before-after.svg)

The bash implementation is about 15 lines — the same `read -r` pattern used throughout the rest of the installer. The only wrinkle was that `${var,,}` (lowercase conversion) is bash 4+ syntax, and macOS ships bash 3.2. The fix is `echo "$var" | tr '[:upper:]' '[:lower:]'` — slightly noisier but portable.

There was a second bash gotcha in the test harness: `set -e` combined with `((PASS++))` exits the script when `PASS` starts at zero, because `((0))` evaluates to false. The fix is `PASS=$((PASS + 1))` — arithmetic expansion that always exits zero. It's the kind of thing that only surfaces when you're using `set -e` and your counter starts at zero.

## What's left

The KIE pipeline itself doesn't use `artifact-install` yet. The comment in `kie-all/docs/pipeline.yaml` explains why: `drools-and-kogito` has a "non-local version guard" that exits early before it would even try to read from the custom m2 path. That guard needs to be removed or handled before the full end-to-end flow works. It's filed as a separate KIE-side issue.

Everything on the overunity side is now in place: the wiring exists, the tests cover the propagation paths, and the installer guides new consumers through the configuration.
