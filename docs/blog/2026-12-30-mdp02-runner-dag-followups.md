---
layout: post
title: "Runner DAG Follow-ups: Drain Guard, Resume Semantics, and Full Coverage"
date: 2026-12-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [runner-dag, pipeline, testing, resume, github-actions]
---

Code review of the runner DAG feature (#164) surfaced three follow-up issues. All three are
closed in this session, closing the feature properly.

## #165 — The silent stall

The runner DAG works by extracting stacks from their level matrix and promoting them to
pre-declared named runner-slot jobs. This is correct when the level keeps at least one
non-extracted stack. When every stack in a level is extracted — a fully pruned level — the
level matrix is deleted and the downstream level gates on `needs.levelN.result == 'success'`,
which is `'skipped'`. The chain stalls with no error, no warning, nothing.

The fix is a guard in `compute-matrices.py`. Before the pruning loop it captures the set of
level keys; after the loop it checks for deletions:

```python
matrices_before_prune = set(matrices.keys())
# ... existing pruning loop ...
fully_pruned = [key for key in matrices_before_prune if key not in matrices]
if runner_dag and fully_pruned:
    raise ValueError(
        f"Level(s) {', '.join(k.upper() for k in fully_pruned)} fully pruned into runner slots. ..."
    )
```

The error message guides users to restructure — not to add dummy stacks (which papers over
the design problem) but to ensure DAG stacks share a level with real non-DAG work.
This constraint is now documented in `docs/reference/pipeline-format.md`.

## #167 — Resuming wasted runner minutes

When a build fails mid-pipeline and you resume from level N, level jobs correctly gate on
`inputs.resume_from`. Runner slots had no such gate. Resuming from L3 would re-run the L1
and L2 slots unconditionally — even though they completed successfully in the failed run.
For the KIE augment slot (~20 minutes), every resume wasted real time.

The right fix is not obvious. A job-level `if:` guard makes `result == 'skipped'`, which
breaks the downstream `result == 'success'` check in dependent slots and blocks the chain.
The solution: let the slot run but exit early.

![Resume flow: before and after #167](images/runner-dag-resume-flow.svg)

`compute-matrices.py` computes `skip_on_resume` as a boolean per slot at config time:

```python
slot['skip_on_resume'] = slot_level_index < resume_level_index
```

Both sides are normalized to uppercase (level IDs can be `l2` or `L2` in pipeline.yaml;
`slot['level']` is always uppercase from `level_key.upper()`). The field serialises as a
JSON `bool`, not a string — `fromJSON()` in GitHub Actions expressions trusts the type.

Each runner-slot `with:` block gets one new line:
```yaml
skip: ${{ fromJSON(needs.config.outputs.runner-dag)[K].skip_on_resume }}
```

`build-level.yml` accepts a new `skip: boolean` input and gates three steps on `!inputs.skip`:
pre-build commands, the build itself, artifact upload, and performance baseline check.
The last two were caught in final review — an un-gated upload would emit noisy warnings;
an un-gated perf baseline would record artificially short elapsed times and corrupt the
distribution. Expression count goes from 609 to 617, well under the 640 threshold.

## #166 — 25 tests for what had zero

`build_runner_dag()` had no behavioral tests. The existing `sample-pipeline.yaml` fixture
declares no `depends-on-runners:`, so the entire function was untouched by the test suite.

A new fixture, `tests/fixtures/sample-runner-dag.yaml`, defines a three-level pipeline
with a full DAG chain: `augment (L1) → tests (L2) → integration (L3)`, each level keeping
a non-DAG sibling. This exercises pruning at three levels, the topological sort, and the
3-slot sentinel-comma format.

25 new test cases cover:
- `build_runner_dag()` unit tests: empty early-returns (two distinct paths), topological
  ordering, diamond topology, cycle detection, overflow, sentinel-comma format
  (root/single/multi upstream), level ID uppercase normalization, fixture happy path
- `skip_on_resume` pass: empty resume, L1 skips on L2 resume, at-boundary slot runs,
  unknown level, case normalization, bool type assertion
- End-to-end CLI: 3-slot DAG output shapes, augment/tests field contracts, no-DAG
  regression, fully-pruned guard behavior

One test-strategy case needed revision: the strategy predicted `[]` when all declared
upstream names are absent from matrices, but the implementation treats the downstream as a
root slot with no upstreams instead. This is a valid and safe behavior — the slot runs
immediately with no constraint. The test was updated to match.
