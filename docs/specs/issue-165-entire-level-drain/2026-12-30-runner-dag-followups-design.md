# Runner DAG Follow-ups: Level Drain, Behavioral Tests, Resume Semantics

**Issues:** #165 (entire-level drain), #166 (behavioral tests), #167 (resume_from semantics)
**Branch:** issue-165-entire-level-drain
**Date:** 2026-12-30
**Review:** R1-01..06 addressed (light spec-review pass)

## Problem Summary

Three follow-up issues found during code review of #164 (depends-on-runners: feature):

1. **#165** — When every stack in a level is DAG-extracted into runner slots, the level matrix is deleted. Downstream levels gate on `needs.levelN.result == 'success'`, which is `false` (the level is `skipped`). The entire downstream chain stalls silently with no error.

2. **#166** — `build_runner_dag()` has no behavioral tests. The existing `sample-pipeline.yaml` fixture has no `depends-on-runners:` declarations, leaving six distinct code paths uncovered.

3. **#167** — Runner slot `if:` conditions have no `resume_from` gate. When resuming from L3, all runner slots run unconditionally — including L2-sourced slots that already completed in the failed run. For a 20-minute slot (e.g. KIE augment), this wastes real runner minutes.

---

## #165 — Entire-Level Drain Fix

### Design

**Guard in `compute-matrices.py` after the pruning loop.** Capture the set of level keys before pruning, then check after the loop which keys were fully removed. If any were fully pruned, raise `ValueError` with a clear message guiding the user to restructure.

```python
# Before the existing pruning loop — capture keys before pruning
matrices_before_prune = set(matrices.keys())

# ... (existing pruning loop, lines 687–696, unchanged) ...

# After the pruning loop
fully_pruned = [key for key in matrices_before_prune if key not in matrices]
if runner_dag and fully_pruned:
    raise ValueError(
        f"Level(s) {', '.join(k.upper() for k in fully_pruned)} fully pruned into runner slots. "
        "Each level must have at least one non-DAG stack alongside DAG stacks — "
        "restructure the pipeline so DAG stacks share a level with real non-DAG stacks. "
        "See docs/configuration.md for the pipeline level constraint."
    )
```

The check runs before output is emitted, so the config job fails fast and clearly.

**Error message guidance:** The message does NOT suggest "add a lightweight no-op stack." That is a workaround that pads the pipeline with dummy work. The correct fix is to reorganise so DAG stacks coexist with real non-DAG stacks at the same level.

### Documentation update

Add a constraint note to `docs/configuration.md` (pipeline level format section):

> **Constraint:** Every pipeline level must retain at least one non-DAG stack (a stack not referenced in any `depends-on-runners:` list). If all stacks in a level are DAG-extracted, `compute-matrices.py` raises an error at build time. Restructure the pipeline so DAG stacks share a level with real non-DAG stacks.

### Why not dynamic signal substitution

The alternative (substituting runner-slot success checks for the pruned level's `if:` condition in reactor.yml) requires:
- A new `level_runner_slots` JSON output mapping level → slot indices
- Multi-slot success expressions in every downstream level's `if:`
- Expression count is 609/640 — this addition would exceed the threshold

The architectural constraint (every level keeps at least one non-DAG stack) is sound. The error message makes it actionable.

---

## #166 — Behavioral Tests for `build_runner_dag()`

### Design

Add test functions to `tests/test-ci-scripts.py` covering all uncovered paths. Add `tests/fixtures/sample-runner-dag.yaml` for end-to-end `--pipeline` invocation coverage.

#### New fixture: `sample-runner-dag.yaml`

A genuine 3-level pipeline with a 3-slot DAG (augment → tests → integration):

```yaml
levels:
  - id: L1
    stacks:
      - name: base
        repos: [repo-a]
      - name: augment          # DAG root — no upstreams
        repos: [repo-b]
  - id: L2
    stacks:
      - name: tests
        repos: [repo-c]
        depends-on-runners: [augment]
      - name: other            # keeps L2 non-fully-pruned
        repos: [repo-d]
  - id: L3
    stacks:
      - name: integration
        repos: [repo-e]
        depends-on-runners: [tests]
      - name: deploy           # keeps L3 non-fully-pruned
        repos: [repo-f]
```

This exercises: 3-slot chain (augment→tests→integration), DAG spanning all three levels, partial pruning at each level, and `skip_on_resume` comparisons at three distinct level indices.

#### Test cases in `test-ci-scripts.py`

**`build_runner_dag()` unit tests:**

| Test | What it covers |
|------|---------------|
| `test_runner_dag_empty_when_no_deps` | Returns `[]` when no `depends-on-runners:` present |
| `test_runner_dag_topological_order` | Upstreams always get lower slot indices than downstreams |
| `test_runner_dag_sentinel_comma_format` | `upstream_slots_str` is `,0,` / `,0,2,` / `''` for 1/multi/no upstreams |
| `test_runner_dag_prunes_level_matrix` | Extracted runners removed from level include list |
| `test_runner_dag_fully_pruned_raises` | ValueError when a level would be fully pruned |
| `test_runner_dag_cycle_raises` | ValueError on circular depends-on-runners: |
| `test_runner_dag_max_slots_raises` | ValueError when DAG exceeds MAX_RUNNER_DAG_SLOTS |

**`skip_on_resume` post-processing pass tests (in `main()`):**

| Test | What it covers |
|------|---------------|
| `test_skip_on_resume_full_build` | All slots have `skip_on_resume=false` when `resume_from=''` |
| `test_skip_on_resume_l2_skips_l1_slots` | L1 slots get `skip_on_resume=true`, L2+ get `false`, when `resume_from=L2` |
| `test_skip_on_resume_boundary_exact_level` | Slot at the exact resume level runs (`skip_on_resume=false`) |
| `test_skip_on_resume_invalid_level` | Unknown `resume_from` → all slots get `skip_on_resume=false` |

**End-to-end `--pipeline` invocation tests:**

| Test | What it covers |
|------|---------------|
| `test_runner_dag_end_to_end` | Full `--pipeline sample-runner-dag.yaml --preview` output includes correct `runner_dag` list with `skip_on_resume=false` for all slots |
| `test_runner_dag_end_to_end_resume` | `--pipeline sample-runner-dag.yaml --resume-from L2 --preview` gives `skip_on_resume=true` for L1 slot, `false` for L2+L3 slots |

The existing `test_runner_dag_list_type` (line ~484) becomes a subset of `test_runner_dag_end_to_end` and can be removed or kept as-is.

---

## #167 — resume_from Semantics for Runner Slots

### Design

**`skip_on_resume` boolean per slot, computed by `compute-matrices.py`; slot *runs* but exits early when true.**

The key design constraint: when a slot's `if:` guards it (`result='skipped'`), downstream slots that depend on it check `result == 'success'` and block — the fix propagates the wrong signal. Instead, the slot must *run* and exit early so its result is `'success'`, and all downstream checks pass unchanged.

**Step 1 — `compute-matrices.py`: emit `skip_on_resume` per slot.**

Post-processing pass in `main()`, after `build_runner_dag()` returns. `slot['level']` is already uppercase (from `level_key.upper()` at line 306). Both sides are normalized to upper so pipeline.yaml IDs written as `l2` or `L2` both work.

```python
level_ids_upper = [lvl['id'].upper() for lvl in pipeline.get('levels', [])]
resume_upper = (args.resume_from or '').upper()
resume_level_index = level_ids_upper.index(resume_upper) if resume_upper in level_ids_upper else None

for slot in runner_dag:
    slot_level_upper = slot['level']  # already upper
    slot_level_index = level_ids_upper.index(slot_level_upper) if slot_level_upper in level_ids_upper else None
    if resume_level_index is not None and slot_level_index is not None:
        slot['skip_on_resume'] = slot_level_index < resume_level_index
    else:
        slot['skip_on_resume'] = False
```

**Step 2 — `build-level.yml`: accept `skip` input; exit early when true.**

Add a boolean input `skip` to `build-level.yml`. Add an early-exit step as the first substantive step:

```yaml
inputs:
  skip:
    description: 'Skip all build work (slot already completed in prior run)'
    required: false
    default: 'false'
    type: boolean

steps:
  - name: Skip check
    if: inputs.skip
    run: echo "Slot skipped on resume — level completed in prior run." && exit 0
```

When `skip=true`, the job runs and exits with `result='success'`. Downstream upstream-check expressions (`needs.runner-slot-K.result == 'success'`) continue to pass. No changes to the upstream-check lines in reactor.yml.

**Step 3 — `reactor.yml`: pass `skip` to each runner-slot `with:` block.**

Each runner-slot's `with:` block gains one line:
```yaml
skip: ${{ fromJSON(needs.config.outputs.runner-dag)[K].skip_on_resume }}
```

No changes to `if:` conditions. Expression count: 609 + 8 (new `with:` expressions) = 617 (threshold 640).

### Semantics

| resume_from | Slot at L1 | Slot at L2 | Slot at L3 |
|-------------|-----------|-----------|-----------|
| `''` (full run) | runs | runs | runs |
| `'L2'` | runs (exits early) | runs | runs |
| `'L3'` | runs (exits early) | runs (exits early) | runs |

"Runs (exits early)" means the job executes, skips all build steps, and reports `'success'`.

### Why not a job-level `if:` guard

A job-level `if: !skip_on_resume` guard on the slot causes `result='skipped'`. Downstream slots check `needs.runner-slot-K.result == 'success'` — this fails for skipped jobs, blocking the downstream chain. That guard approach would require patching all 28 upstream-check expressions across slots 02–08, adding 36 total expressions (609+36=645 > 640 threshold). Not viable.

### build_runner_dag() signature note

`build_runner_dag()` remains pure — it does not receive `resume_from`. The `skip_on_resume` computation is a post-processing pass in `main()` where `args.resume_from` and the pipeline level list are already available. This keeps `build_runner_dag()` unit-testable without resume state.

---

## Implementation Order

1. `compute-matrices.py`: add `matrices_before_prune` capture + fully-pruned guard (#165)
2. `compute-matrices.py`: add `skip_on_resume` post-processing pass in `main()` (#167)
3. `build-level.yml`: add `skip` boolean input + early-exit step (#167)
4. `reactor.yml`: add `skip: ...skip_on_resume` to each runner-slot `with:` block (#167)
5. `docs/configuration.md`: add fully-pruned constraint note (#165)
6. `tests/fixtures/sample-runner-dag.yaml`: new 3-level fixture (#166)
7. `tests/test-ci-scripts.py`: add behavioral tests for `build_runner_dag()`, `skip_on_resume` pass, and end-to-end invocations (#166)
8. Validate: `python3 tests/test-ci-scripts.py` passes; `actionlint .github/workflows/*.yml` clean; expression count ≤ 640

---

## References

- `scripts/compute-matrices.py:290-388` — `build_runner_dag()` implementation
- `scripts/compute-matrices.py:683-704` — pruning loop and output
- `.github/workflows/reactor.yml:1054-1430` — level2-7 and runner-slot if: conditions
- `.github/workflows/build-level.yml` — reusable workflow that runner slots call
- `tests/test-ci-scripts.py:483-484` — existing runner_dag list type check
- `tests/fixtures/sample-pipeline.yaml` — existing fixture (no depends-on-runners:)
- `docs/configuration.md` — pipeline level format docs (needs constraint note)
- GitHub issue #165 — fix options (error/dynamic/document)
- GitHub issue #166 — uncovered paths list
- GitHub issue #167 — fix options (skip_on_resume/document/resume_level field)
- Design review R1-01..06 (light pass, 2026-12-30)
