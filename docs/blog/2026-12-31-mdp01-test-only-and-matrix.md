---
title: "The test_only flag that never arrived, and a matrix for all platforms"
date: "2026-12-31"
entry_type: note
subtype: diary
projects: mdproctor/overunity
issues: ["#142"]
tags: [overunity, kie, runner-dag, matrix, build-mode]
---

The KIE build from the last session finished overnight and the first thing to check was whether the L2 pnpm slices actually ran — the main question left open. They did. All four completed at meaningful durations rather than the 1-2 minute no-ops from before. That's the slice-plan bug, the base detection fix, and the build-mode isolation all confirmed in one go.

What it also confirmed was that L3 — the Java test slices — failed on all four runners. The build log said `mode=compile+test`. Those runners are test-only: they download pre-compiled JARs and run Maven test goals against them. They shouldn't be compiling anything.

## The bug: a flag that stopped at the slot boundary

The runner-slot jobs in `reactor.yml` don't use the matrix directly. They receive their work from a DAG computation step — `build_runner_dag()` in `compute-matrices.py` — which assigns each runner to a pre-declared slot job and packages up its matrix entry. That matrix entry contains `test_only: "true"` for test levels. The problem: `reactor.yml` was passing `inputs.build_mode` (which is `full`) to every runner-slot as a fixed input. The `test_only` field was sitting inside the matrix, visible if you read the JSON, but the job call itself ignored it entirely.

The workflow saw `build_mode=full` and did exactly what `full` mode says: compile then test.

![Before and after the test_only propagation fix](images/2026-12-31-test-only-bug.svg)

The fix follows the same pattern as `skip_on_resume`, which already lives on the DAG slot entry. `build_runner_dag()` gets a two-line addition: if the matrix entry has `test_only`, hoist it to the slot level. Then each of the eight runner-slot job definitions in `reactor.yml` gets its `build_mode` changed from `inputs.build_mode` to `slot.test_only && 'test' || inputs.build_mode`. GitHub Actions expressions handle the ternary cleanly: when `test_only` is absent from the JSON it's `null`, which is falsy, and the input's build_mode falls through unchanged. When it's `true`, the expression short-circuits to `'test'`.

There's also a silent crash this revealed: `build_runner_dag()` was iterating over all matrices without checking for `None`. Levels excluded from the current build mode get `matrices[key] = None`. That was always there — the original compile-only gate did the same thing — but no existing test ever called the DAG builder with an excluded level in the matrices dict. Guarding for `None` before calling `.get('include', [])` is two lines in two places.

## Multi-OS, multi-JVM: the design

The bigger work was #142: adding `os-matrix` and `java-matrix` as pipeline-level controls so projects like KIE and MVEL can run their test suites across a 9-way platform combination (ubuntu/macos/windows × Java 17/21/25) without changing the CI infrastructure.

The first question to settle was what the matrix is *for*. Compile artifacts from a standard Java project don't change across platforms — Maven uses `--release` flags set in the POM, so the same JARs come out regardless of which JVM built them. What *does* change is test behaviour: file path handling, threading semantics, platform API differences, JVM-specific bugs. The right design is compile once, test everywhere. That eliminates the hardest part: artifact namespacing. If multiple OS/JVM combinations produced separate compiled artifacts, every upload and download in the workflow would need combo-aware names. Instead, all test runners download the same artifact set from the compile level.

The second question: when does the matrix expand? Multi-platform testing on every PR push would multiply runner costs by 9x for uncertain benefit. The more natural use is nightly or scheduled runs. I added two fields for this:

- **`run-when`** — which `build_mode` values include this level at all. Test levels default to `[full, test]`; this lets you extend that with `[full, nightly]` without rewriting the defaults.
- **`matrix-when`** — which modes trigger the full os × java cross-product. When the current mode isn't in the list, the level runs as single-combo (the existing default).

A `matrix-when: [nightly]` with a 3×3 os/java combination and 4 test slices produces 36 matrix entries on nightly runs and 4 runner-slots on full builds. But there's a tension with `depends-on-runners`.

The KIE L3 Java test slices use `depends-on-runners` to start before the pnpm build finishes — a ~10-minute saving by latching onto the augment+assemble runner rather than waiting for the full L2 completion. This works by routing the slices through pre-declared runner-slot jobs (there are 8 of them in `reactor.yml`). With a 9x matrix expansion, 4 slices × 9 combos = 36 runner-slots — well past the 8-slot limit.

The resolution: when the matrix is expanded, suppress `depends_on_runners` on the generated entries. The expanded entries become a regular level matrix job and wait for the previous level normally. On nightly runs, the latency savings don't matter. On full builds, the matrix doesn't expand, the 4-slot DAG fires, and the 10 minutes come back.

![Matrix expansion: single-combo on full, 36 runners on nightly](images/2026-12-31-matrix-expansion.svg)

## Implementation

`_apply_os_java_matrix()` is the new helper that does the cross-product. It takes the existing list of matrix includes (sliced or non-sliced), and when the level is `mode: test` and the current build_mode is in `matrix-when`, fans each include out across the os/java combinations. Entry names follow `{base}-{os_short}-java{version}` — `kie-tests-a-ubuntu-java17` — with `-latest` stripped for readability. `depends_on_runners` is popped off each expanded entry.

Both `build_matrix()` paths (sliced and non-sliced) call `_apply_os_java_matrix()` at the end, after building the base includes list. The function is a no-op if there's no os or java matrix declared.

The `build_matrix()` function also gains a `build_mode` parameter — previously it was stateless — so the expansion logic can check `matrix-when` correctly. All three call sites in `main()` pass `args.build_mode` through.

`build-level.yml` gets two one-line changes: `runs-on` reads `matrix.os` before falling back to `inputs.runs_on`, and the Java setup step reads `matrix.java_version` before the global config. When those matrix fields are absent (non-expanded runs), the existing defaults apply and nothing changes.

MVEL will be the first consumer. Its pipeline is flat enough that `mode: test` with `os-matrix`, `java-matrix`, and `matrix-when: [nightly]` is the entire config change needed to replace its current CI.

The dashboard visualisation for this kind of hybrid topology — regular level jobs alongside DAG runner-slots, expanded entries alongside single-combo entries — is filed as #171. That's a later problem.

---

*Next: land this branch, trigger a KIE full build to verify L3 now runs correctly, then assess whether L4 pnpm test coverage is meaningful enough to keep or whether it needs test scripts added upstream in kie-tools first.*
