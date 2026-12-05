# Reactor Expression Consolidation Design

**Issue:** #96 — reactor.yml startup_failure when called via workflow_call
**Date:** 2026-12-05
**Branch:** issue-096-reactor-startup-failure

## Problem

reactor.yml produces `startup_failure` when called via `workflow_call`.
No error message — just "workflow file issue."

### Root Cause

GitHub has an undocumented expression limit for reusable workflows,
approximately 500 `${{ }}` expressions per workflow file. reactor.yml
exceeded this limit:

| State | Expressions | Result |
|-------|------------|--------|
| Nov 28 (last working) | 495 | Works |
| Nov 29 (first break) | 524 | Fails |
| Current | 627 | Fails |

The growth comes from 7 identical level jobs (`level1`→`level7`), each
with ~55 expressions. Every new feature multiplies by 7.

### Why It Matters

The 7× multiplier means every per-level feature costs 7 expressions.
Adding 2 expressions per level (a common feature size) costs 14
expressions. At 495 expressions, the budget for new features was 0-1
per level before hitting the limit. This isn't a one-time fix — the
architecture itself is unsustainable.

## Design

### Architecture: Two-Workflow Split

Extract the level execution template into a reusable inner workflow.
reactor.yml becomes the orchestrator.

```
reactor.yml (orchestrator)
├── read-config → parse overunity.yaml
├── gate → concurrency check
├── warm-cache → dependency warm
├── config → compute matrices, flags
├── prepare → submodule init, base modules
├── level1 → uses: build-level.yml with level=L1
├── level2 → uses: build-level.yml with level=L2
├── ...
├── level7 → uses: build-level.yml with level=L7
├── finalize → results, dashboard, storage
└── publish → artifact publishing

build-level.yml (execution template)
└── Single job:
    checkout → setup-java/node → cache restore →
    artifact download → maven settings → build →
    artifact upload → snapshot cache save
```

### Expression Budget

| Component | Before | After |
|-----------|--------|-------|
| reactor.yml setup jobs | ~240 | ~240 (unchanged) |
| reactor.yml 7 level calls | ~385 (55×7) | ~77 (11×7) |
| build-level.yml | 0 (didn't exist) | ~55 (own expression budget) |
| **reactor.yml total** | **627** | **~317** |

317 expressions gives a budget of ~180 more before the limit — room for
many future features.

### Level Call Interface

Each level call passes exactly 10 inputs (the `workflow_call` limit):

```yaml
level1:
  needs: [read-config, config, prepare]
  if: always() && !cancelled() && (inputs.resume_from == '' || inputs.resume_from == 'L1')
  uses: mdproctor/overunity/.github/workflows/build-level.yml@main
  with:
    level: L1
    matrix_json: ${{ toJSON(fromJSON(needs.config.outputs.matrices).l1) }}
    timeout: ${{ fromJSON(needs.config.outputs.timeouts).l1 }}
    config_json: ${{ toJSON(needs.read-config.outputs) }}
    build_mode: ${{ inputs.build_mode }}
    build_args: ${{ inputs.build_args }}
    resume_from: ${{ inputs.resume_from }}
    source_run_id: ${{ inputs.source_run_id }}
    build_flags: ${{ needs.config.outputs.build-flags }}
    single_repo: ${{ needs.config.outputs.single-repo }}
  secrets: inherit
```

Level2+ adds the predecessor dependency:

```yaml
level2:
  needs: [read-config, config, prepare, level1]
  if: always() && !cancelled() && (needs.level1.result == 'success' || inputs.resume_from == 'L2')
  uses: mdproctor/overunity/.github/workflows/build-level.yml@main
  with:
    # ... same 10 inputs, with L2/l2 instead of L1/l1
  secrets: inherit
```

### build-level.yml Structure

```yaml
name: Build Level
on:
  workflow_call:
    inputs:
      level:
        type: string
        required: true
      matrix_json:
        type: string
        required: true
      timeout:
        type: number
        default: 30
      config_json:
        type: string
        required: true
      build_mode:
        type: string
        default: 'compile'
      build_args:
        type: string
        default: ''
      resume_from:
        type: string
        default: ''
      source_run_id:
        type: string
        default: ''
      build_flags:
        type: string
        default: ''
      single_repo:
        type: string
        default: 'false'

jobs:
  build:
    name: "${{ inputs.level }}: ${{ matrix.name }}"
    runs-on: ubuntu-latest
    timeout-minutes: ${{ inputs.timeout }}
    strategy:
      fail-fast: false
      matrix: ${{ fromJSON(inputs.matrix_json) }}
    steps:
      - id: config
        run: |
          CONFIG='${{ inputs.config_json }}'
          python3 -c "
          import json, os
          c = json.loads('${{ inputs.config_json }}')
          with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
              for k, v in c.items():
                  f.write(f'{k}={v}\n')
          "
      # ... remaining steps reference steps.config.outputs.*
```

### Config Unpacking

The resolve step parses `config_json` and writes each key-value pair as
a step output. Downstream steps reference `steps.config.outputs.build-provider`
instead of `needs.read-config.outputs.build-provider`.

This is the ONLY place that knows the config structure. When read-config
adds a new output, the inner workflow automatically has it (since it
unpacks the full JSON).

### Artifact Flow

Artifacts are workflow-run-scoped. All jobs in the same run (including
those in called reusable workflows) share the artifact namespace.
Upload in level1's build-level.yml → download in level2's build-level.yml
works unchanged.

### Sequential Execution

The `needs:` chain on the OUTER level jobs enforces sequential execution.
Level2 waits for level1 to complete before starting. The inner workflow
runs within the outer job's lifecycle.

### What Changes

| Component | Change |
|-----------|--------|
| reactor.yml | Level jobs become 7 workflow calls instead of 7 inline job blocks. Setup/finalize/publish unchanged. |
| build-level.yml | New file — extracts the common level template |
| compute-matrices.py | No change — same matrix output format |
| build-level.sh | No change — called the same way by build-level.yml |
| read-config.py | No change — same output format |
| Test suite | Add expression count regression test; verify matrix flow |

### What Doesn't Change

- Consumer workflow (the one-liner calling reactor.yml)
- overunity.yaml format
- pipeline.yaml format
- Build commands and flags
- Self-healing behavior
- Dashboard/storage/events integration
- Artifact publishing
- Resume behavior

## Testing Strategy

This is a behavior-preserving refactor. Tests must verify no regressions.

1. **Expression count regression test**: Assert reactor.yml expression
   count stays under 450 (450, not 500 — 50 expression buffer).

2. **Matrix output equivalence**: Given the same pipeline.yaml, verify
   compute-matrices produces identical output before and after.

3. **Config unpacking test**: Verify the config_json parsing step
   produces all expected outputs from a known input.

4. **Workflow YAML validation**: actionlint on both reactor.yml and
   build-level.yml.

5. **End-to-end (manual)**: Trigger a dry run from a consumer repo to
   verify startup_failure is resolved.

## Edge Cases

| Scenario | Behavior |
|----------|----------|
| Pipeline with < 7 levels | Unused level calls get empty matrix → job skips (fromJSON returns empty include) |
| Pipeline with only 1 level | Only level1 runs. Level2-7 skip. Same as before. |
| Single-repo mode (no pipeline) | Synthetic L1 pipeline → level1 runs with repo `.` and display name |
| Resume from L3 | level1-2 skip (if condition), level3 runs. Sequential chain preserved via needs. |
| secrets: inherit propagation | Consumer → reactor.yml → build-level.yml. Each level passes via secrets: inherit. |
| Matrix with test slices | Injected into the matrix JSON by compute-matrices. Passed through matrix_json input. |

## References

- reactor.yml expression count analysis (this session)
- GitHub Actions docs: reusable workflow nesting (depth limit: 10)
- GitHub Actions docs: workflow_call input limit (max 10)
- scripts/compute-matrices.py — matrix generation
- scripts/build-level.sh — build execution
- tests/test-ci-scripts.py — existing test suite
- issue #96 — tracking issue
- issue #94 — single-repo mode (dependent on this fix for startup_failure)
