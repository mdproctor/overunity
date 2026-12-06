---
layout: post
title: "Killing manual exclusions with pre-computed artifact maps"
date: 2026-12-06
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [ci, maven, dependency-detection, pipeline]
series: issue-100-auto-detect-dep-violations
---

# Killing manual exclusions with pre-computed artifact maps

casehub-all's pipeline.yaml has lines like this scattered through it:

```yaml
extra-args:
  engine: "-pl !ras-adapter,!goal-adapter"
```

Manual exclusions. `ras-adapter` is a module inside the `engine` repo that depends on `ras`, which builds two levels later at L4. At L3, `ras` artifacts don't exist yet, so `ras-adapter` can't compile. The exclusion tells Maven to skip it.

The problem is these go stale. `goal-adapter` was removed months ago but its exclusion stayed. Nobody noticed because excluding a nonexistent module is a no-op — Maven just ignores it. Worse, the exclusions hide architectural issues. If someone adds a new module in `engine` that depends on a later-level repo, the build silently fails until someone manually adds another exclusion. The failure mode is "developer forgets to update pipeline.yaml" — a maintenance tax that scales with the number of repos.

## The shape of the solution

I wanted the orchestrator to figure this out automatically. The question was how to map a Maven artifact back to its source repo and pipeline level.

The first instinct was naming conventions — `ras-core` starts with `ras`, which is a repo name, so it must come from the `ras` repo. This is what the existing `heal_resume.py` does for error classification, and it works for casehub-all's naming convention. But it's fragile. If you have repos named `work` and `workers`, does `workers-api` belong to `work` or `workers`? Longest-prefix-match helps but it's still guessing.

The idea that stuck: each level already knows what it builds. If we scan every repo's POMs once at the start of the run and write out what each repo produces, detection becomes a lookup instead of a guess.

![Cross-level detection flow](images/cross-level-detection-flow.svg)

## Pre-computed map, not runtime inference

The prepare job already checks out all repos (for cycle detection) and runs `check-cycles.py`. We extended it with `--output-map` — same POM scan, but instead of just checking for cycles, it writes a JSON map:

```json
{
  "ras-core": {"repo": "ras", "level": "L4"},
  "engine-core": {"repo": "engine", "level": "L3"},
  "platform-api": {"repo": "platform", "level": "L0"}
}
```

One entry per artifact, produced by reusing `scan_artifacts()` and `build_artifact_map()` that already existed in `check-cycles.py`. No new POM parsing code — just a new output format for existing scans.

The map is cached in GitHub Actions with a key derived from `git ls-tree HEAD | grep '^160000'` — the submodule commit SHAs. Each level job restores it from cache using the same hash computation. No dependency on the prepare job's outputs, which matters for resume: the prepare job is skipped on resume, but the cache persists.

## Cache-aware detection

The detection script runs at each level before the build. For every module, it scans dependencies, looks them up in the map, and checks whether the dependency comes from a later level or a same-level different-stack repo (parallel runners that can't share artifacts).

But there's an important wrinkle: sometimes the artifact IS available. If a previous run built `ras` and the cache restored those JARs, `ras-adapter` can compile fine even though `ras` is at a later level. Excluding it would be over-aggressive. So the detection checks the local `.m2` cache first — if the dependency artifact directory exists, skip the exclusion.

This makes the detection pragmatic rather than purely topological. A clean build with empty cache will exclude cross-level modules. A warm-cache build where prior artifacts are available will let them through. Both are correct for their context.

## The heuristic fallback question

We explicitly removed the prefix-matching heuristic (`infer_repo_from_artifact()`). If the pre-computed map isn't available — cache eviction, prepare job failure, single-repo mode — detection is disabled entirely. The build proceeds without exclusions and may fail with a clear dependency error.

The alternative was keeping the heuristic as a fallback. But two code paths means two things to test, two things that can diverge, and a silent wrong-exclusion mode that masks map-generation bugs. A clear build failure is better than a subtle wrong exclusion. If the map isn't there, the developer sees `cannot find symbol` and knows something is wrong.

## What this changes for consumers

If you're using overunity with a submodule-based monorepo, cross-level module exclusions are now automatic. Remove the manual `extra-args: "-pl !..."` lines from your pipeline.yaml. Only intentional exclusions remain — things like `-pl !npm-packages` for Mosaic, where the exclusion is about what to build, not about dependency ordering.
