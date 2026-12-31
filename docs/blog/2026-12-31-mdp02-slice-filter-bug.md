---
title: "The slicing that wasn't: how six runners spent 33 minutes doing identical work"
date: "2026-12-31"
entry_type: note
subtype: diary
projects: mdproctor/overunity
issues: ["#172"]
tags: [overunity, kie, pnpm, slicing, performance, debugging]
---

# The slicing that wasn't: how six runners spent 33 minutes doing identical work

The KIE pnpm build has been stuck at a 33-minute L2 bottleneck for days. We'd tried everything the data seemed to suggest: raising slice count from 4 to 6, analyzing the base module dependency graph, computing per-slice base closures, simulating threshold adjustments. Nothing moved the number. The analysis kept pointing at the 72-module base set — packages that run on every slice — as the structural floor. That floor looked about right for the data.

It wasn't the floor. The slicing was broken. All six runners were building all 145 packages identically. The 23–33m variance across slices was runner speed noise, not workload differences.

## Two lines, two code paths

`build-level.sh` has two paths for executing builds. When a level uses the default provider command, all flags get passed — slice filters, build extras, the works. When a level has a `build-cmd:` override (which KIE's L2 pnpm level does), the custom command runs through `bash -c "$CUSTOM_CMD"`. That invocation dropped `$BUILD_EXTRA` — the variable containing every `--filter` flag the slice system computed.

![build-level.sh: the two code paths](images/slice-bug-build-path.svg)

The custom script (`build-kie-tools.sh`) checks `$*` for `--filter` to decide whether it's in slice mode. No filters in `$*`, no slice mode detected, full-build path taken. Every slice builds everything. No error, no warning.

## Why the symptom misled

The bottleneck was 33 minutes regardless of how many slices we configured. That pattern — "adding slices doesn't help" — has a natural explanation: the base module set dominates per-slice time, so parallelism can't reduce the floor. We spent sessions analyzing whether the base threshold was too aggressive, whether per-slice base closures could reduce redundancy, whether timing data would help rebalance. All of that analysis was correct for a system where slicing actually worked. It just didn't apply here.

What finally cracked it was extracting per-package timing from the build logs. Claude pulled the `##[group]` timestamps from all six slice logs and computed per-package durations. The result: 103 packages appearing in every single slice, with zero unique-to-slice packages. That's not a threshold problem. That's the filter never arriving.

![L2 timeline: before fix vs after fix](images/slice-bug-timeline.svg)

## The fix

One `$BUILD_EXTRA` appended to the `bash -c` invocation. The custom script now receives the filter flags as positional arguments, detects slice mode, and builds only its assigned packages.

The projected impact: each slice goes from 145 packages (~25m build time) to 72 base + ~12 unique (~13m). L1 at 26m + L2 at 13m = 39 minutes total. Well under the 50m target that started this whole investigation.

The fix is in overunity core (`build-level.sh`), not kie-all — any consumer using `build-cmd:` with `slices:` had the same silent failure. A regression test verifies `$BUILD_EXTRA` appears in the custom command code path so this can't recur without the test catching it.

The analysis work wasn't wasted. The per-package timing data, the base closure computation, and the threshold simulations are all still useful — once slicing actually works, the next optimization pass starts with real data instead of heuristics. But it's a good reminder that when a system isn't responding to tuning, the first question is whether the mechanism is actually engaged.
