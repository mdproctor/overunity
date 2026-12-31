# Multi-OS and Multi-JVM Matrix per Level

**Issue:** mdproctor/overunity#142  
**Branch:** issue-142-multi-os-and-jvm-matrix  
**Date:** 2026-12-31

---

## Problem

Overunity runs all builds on `ubuntu-latest` with a single JVM version. Projects like Apache KIE and MVEL need a 9-way matrix (ubuntu/macos/windows × Java 17/21/25) to catch platform-specific test failures. Without this, overunity cannot replace their existing CI.

---

## Design

### Core approach: compile-once, test-matrix

Compiled artifacts are produced once (on the project's default OS/JVM). Only `mode: test` levels can declare `os-matrix` and `java-matrix`. Compile levels ignore these fields.

This covers the actual need: test failures (file-path handling, threading, platform APIs, JVM behavior differences) are what multi-platform coverage catches. Java compilation is binary-platform-independent — Maven sets `--release` on the POM.

---

### Configuration (pipeline.yaml)

Three new optional fields per level:

```yaml
levels:
  # Compile level — matrix fields ignored here
  - id: L1
    stacks: [[incubator-kie]]

  # Test level — full matrix on nightly, single-combo on full
  - id: L3
    mode: test
    run-when: [full, nightly]          # which build_modes include this level
    os-matrix: [ubuntu-latest, macos-latest, windows-latest]
    java-matrix: ['17', '21', '25']
    matrix-when: [nightly]             # which modes expand the matrix
    depends-on-runners: [incubator-kie-augment-assemble]
    slices: 4
```

**`run-when: [mode, ...]`** — which build_modes include this level.  
Defaults: `mode: test` levels → `[full, test]`; compile levels → all modes except `dry`.  
Example: `run-when: [full, nightly]` makes the level run on both.

**`os-matrix: [...]`** — OS values for `runs-on`. Only honoured on `mode: test` levels.  
Default when omitted: `[<project's configured runs-on or ubuntu-latest>]`.

**`java-matrix: [...]`** — Java version values. Only honoured on `mode: test` levels.  
Default when omitted: `[<project's configured java-version>]`.

**`matrix-when: [mode, ...]`** — which build_modes expand the full os × java cross-product.  
When the current build_mode is not in this list, the level runs as a single-combo job (default OS/JVM, same as today). When omitted, the matrix is always expanded whenever the level runs.

---

### MVEL example (simpler, single-repo)

```yaml
levels:
  - id: L1
    stacks: [[mvel]]

  - id: L2
    mode: test
    os-matrix: [ubuntu-latest, macos-latest, windows-latest]
    java-matrix: ['17', '21', '25']
    matrix-when: [nightly]
    # matrix-when omitted on run-when → defaults to [full, test]
    # On full: single-combo (1 runner). On nightly: 9 runners.
```

---

### compute-matrices.py changes

#### Level inclusion (`collect_test_slices` and main loop)

Replace the hard-coded `build_mode not in ('full', 'test')` gate with a per-level `run-when` check:

```python
def level_runs_in_mode(level, build_mode):
    default = ['full', 'test'] if level.get('mode') == 'test' else ['compile', 'full', 'test']
    run_when = level.get('run-when', default)
    return build_mode in run_when
```

Unknown build_modes (e.g. `nightly`) match if declared in `run-when`. No global fallback needed.

#### Matrix expansion (`build_matrix`)

New helper:

```python
def matrix_expanded(level, build_mode):
    matrix_when = level.get('matrix-when')
    if matrix_when is None:
        return True  # always expand if declared
    return build_mode in matrix_when
```

When `matrix_expanded()` is true AND `os-matrix` or `java-matrix` is declared on a `mode: test` level:

- For sliced levels: cross-product `slice_labels × os_matrix × java_matrix`
- For non-sliced levels: cross-product `stacks × os_matrix × java_matrix`
- Each matrix entry carries `os` and `java_version` fields
- Entry name: `{base_name}-{os_short}-java{java_version}` (e.g. `kie-tests-a-ubuntu-java17`)
- `os_short`: strip `-latest` suffix for readability (`ubuntu-latest` → `ubuntu`)
- **`depends_on_runners` is NOT propagated** to these entries (D4: forces regular level job)

When `matrix_expanded()` is false (or no matrix fields declared): emit entries as today, `depends_on_runners` propagates normally (runner-slot eligible).

#### Compile-level guard

`os-matrix` and `java-matrix` on non-test levels emit a warning and are silently ignored. No error — consumers may declare them speculatively and add `mode: test` later.

---

### reactor.yml changes

Each level job and runner-slot job gains two dynamic fields:

```yaml
# In the build step of each level job:
runs-on: ${{ matrix.os || needs.read-config.outputs.runs-on || 'ubuntu-latest' }}

# In the Java setup step (already has java-version):
java-version: ${{ matrix.java_version || needs.read-config.outputs.java-version }}
```

The existing `runs-on` and `java-version` inputs to `build-level.yml` become matrix-overrideable. No structural changes to the number of jobs.

---

### Interactions and edge cases

**Matrix × slices:** 3 OS × 3 JVM × 4 slices = 36 matrix entries. GitHub Actions supports up to 256 entries per matrix job. This is well within limits.

**depends-on-runners on nightly:** When matrix is expanded, `depends_on_runners` is suppressed on each entry. The level becomes a regular matrix job waiting for the previous level (not a runner-slot). The 10m early-start saving from `depends-on-runners` is forfeited on nightly builds — acceptable since nightly is not latency-sensitive. On `full` builds (matrix not expanded), runner-slots fire as today.

**Cascade gate:** Unchanged. GitHub's `needs:` on a matrix job waits for all matrix instances to pass. The cascade gate already handles this correctly.

**Artifact flow:** Unchanged. Each test runner (regardless of OS/JVM) downloads the same compiled artifact set from the compile levels. No artifact renaming needed.

**Dashboard:** Each matrix entry has a distinct `name` (e.g. `kie-tests-a-ubuntu-java17`). The dashboard already handles arbitrary job names. No dashboard changes needed.

**Timing-data slice balancing:** `generate-slices.py --timing-json` uses job names to look up historical timings. Matrix-expanded job names include the combo suffix. First nightly runs have no timing data → heuristic balancing. Subsequent runs pick up per-combo timing automatically.

**`build_mode=nightly` as a valid mode:** No system-level recognition needed. `nightly` is just a string value that users put in `run-when` and `matrix-when`. The reactor.yml input validation accepts any non-empty string for `build_mode`.

---

### Test coverage

- `compute-matrices.py`: unit tests for `level_runs_in_mode`, `matrix_expanded`, cross-product entry generation, `depends_on_runners` suppression on expanded entries
- End-to-end: fixture pipeline with `run-when`/`matrix-when` fields; verify emitted matrix JSON has correct `os`/`java_version` fields on expansion and not on non-expansion
- Regression: existing tests for compile/full/test modes unchanged
- `check-pipeline-consistency.py`: validate `run-when` and `matrix-when` are lists of non-empty strings when present; `os-matrix` and `java-matrix` only on `mode: test` levels (warning, not error)

---

## References

- `/Users/mdproctor/claude/overunity/scripts/compute-matrices.py` — `build_matrix`, `collect_test_slices`, `build_runner_dag`
- `/Users/mdproctor/claude/overunity/.github/workflows/reactor.yml:1310-1600` — runner-slot jobs, level jobs
- `/Users/mdproctor/claude/overunity/scripts/build-level.sh` — `BUILD_MODE`, artifact collection
- mdproctor/overunity#142 — issue definition
- D1–D4 in `decisions.md` — all design decisions with rationale
