---
layout: post
title: "Completing the Build Mode Matrix"
date: 2026-11-29
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [design, ci, dashboard, backlog]
series: issue-44-test-only-mode
---

# Completing the Build Mode Matrix

Overunity's `test_mode` parameter was always a lie. It controlled both compilation and testing, but the name pretended it only controlled tests. The enum — `dry`, `skip`, `compile`, `run` — had two synonyms for the same thing (`skip` and `compile` both meant "compile without tests") and a vague value (`run` — run what?). I'd been carrying this forward from casehub-all without questioning it.

Today I questioned it.

The trigger was issue #44 — test-only mode, the ability to run tests against compiled artifacts from a prior build without recompiling. The standard gate workflow: compile first (~25 min), then test against those artifacts (~40 min), saving the 15–20 minutes you'd waste recompiling. The issue had a detailed spec already. I started implementing it and immediately hit tension: the existing `test_only` per-matrix-entry flag (used by test slicing) would collide with a global `test_mode=test-only` value. The flag names were overloaded, the enum was inconsistent, and bolting on a new mode would make it worse.

So I stopped and redesigned from first principles. The build lifecycle has two independent binary dimensions: compile or not, test or not. That's a 2×2 matrix, and each cell should have exactly one name:

![Build mode 2×2 matrix](images/build-mode-2x2.svg)

Renaming `test_mode` to `build_mode` and cleaning the enum to `dry|compile|test|full` was the kind of change that's only possible pre-release. No external consumers means no backward compatibility tax. The rename touches every file — reactor.yml, build-level.sh, compute-matrices.py, init-dashboard.py, the dashboard frontend, auto-retry, the test suite — but it's mechanical, and the result is a parameter that says what it does.

The more interesting design problem was artifact sourcing. When `build_mode=test`, where do the compiled artifacts come from? We settled on a hybrid: commit-pinned snapshot cache as the primary path (the compile build saves its cache under a commit-specific key, and a test build on the same commit matches automatically), with cross-run artifact download as fallback when `source_run_id` is provided. The cache key change from `project-key-os-latest` to `project-key-os-{commit_sha}` benefits every build mode — resume builds and auto-retries on the same commit get deterministic cache hits, and concurrent builds on different commits stop overwriting each other's caches.

Claude's review caught something I'd missed in the build lifecycle. The prepare job compiles base modules and uploads them — in test mode, that's 10–20 minutes of compilation that violates the entire contract. Same for the warm-cache job. Both needed guards. The review also caught that `provider_install_base` would silently recompile missing base modules if the cache was incomplete — the fix was replacing it with a validate-only check that fails fast instead of secretly doing the thing the user explicitly asked to skip.

The dashboard overlay was the user experience I wanted to get right. A test-only build shows blue-background phase boxes (compiled baseline) with progressive green/red test results overlaying as each level completes. The phase status `testing` pulses between blue and amber while tests run. History entries link back to their compile source: "compiled from: Run #12345". When the dashboard backend isn't available or `source_run_id` is omitted, it degrades gracefully to an independent build display — no broken states.

## The backlog

Before starting #44, I prioritised the full open issue list. Twenty issues, ordered by what matters at pre-release: bug fixes and core CI first (#53 port divergent fixes — turned out everything was already ported, closed it), then provider maturity and PR-triggered builds, then dashboard depth (health scores, DORA metrics, build comparison, flaky test tracking), then ecosystem and DX (CLI tooling, notifications, PR annotations), and the setup wizard dead last. The wizard is a 7-issue epic for a visual pipeline builder with Electron packaging and IndexedDB persistence — exactly the kind of adoption-accelerator that makes no sense until the product it's accelerating is solid.

The implementation plan breaks into five batches: rename foundation, workflow plumbing, build lifecycle with provider interface additions, matrix generation with self-healing awareness, and dashboard overlay. Thirteen tasks, each with a safe wrap point where a session can end without leaving the codebase broken.

The spec is at `docs/specs/issue-44-test-only-mode/2026-11-29-test-only-mode-design.md`. It survived two review rounds that caught twelve real issues — things like concurrency groups that would let compile and test builds cancel each other, test slicing creating duplicate test execution in test mode, and the auto-retry not propagating `source_run_id` to retried builds. All addressed before the plan was written.

What I keep coming back to is how much cleaner the parameter model is now. Four values, one per cell, no synonyms. The `test_only` per-matrix-entry flag means the same thing whether it's set by test slicing (some entries test, some compile) or by the global test mode (all entries test). No overloading, no special cases. The kind of thing that's obvious once you see the 2×2, but I'd been carrying the ad-hoc enum for months without drawing the grid.
