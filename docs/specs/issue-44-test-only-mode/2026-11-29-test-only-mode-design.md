# Test-Only Mode — Design Spec

**Issue:** #44
**Date:** 2026-11-29
**Branch:** issue-44-test-only-mode

## 1. Overview

Add a `test` build mode that runs tests against compiled artifacts from a
prior build without recompiling. This completes the build mode 2×2:

| | Test: no | Test: yes |
|---|---|---|
| **Compile: no** | `dry` | `test` (new) |
| **Compile: yes** | `compile` | `full` |

As part of this change, rename the workflow parameter from `test_mode` to
`build_mode` and clean the enum: drop `skip` (synonym of `compile`) and
`run` (vague — replaced by `full`). The project is pre-release with no
external consumers — no backward compatibility concern.

### Why

A full `build_mode=full` build compiles AND tests (~60-90 min). The
standard gate workflow is:

1. `build_mode=compile` — validate everything compiles (~25 min)
2. If green, `build_mode=test` — run tests without recompiling (~40-60 min)

This saves 15-20 minutes per cycle and separates compile failures from
test failures.

### Artifact source — hybrid cache + artifacts

Test mode uses a hybrid strategy for compiled artifacts:

1. **Primary: commit-pinned snapshot cache** — the compile build saves its
   snapshot cache under a commit-specific key. A test build on the same
   commit automatically restores it. No explicit input needed.
2. **Fallback: cross-run artifact download** — if `source_run_id` is
   provided, download per-level artifacts from that run via
   `actions/download-artifact` with the `run-id` parameter.
3. **Fail fast** — if both cache miss and artifact fallback fail (or no
   `source_run_id`), fail with a clear message directing the user to run
   a compile build.

**Constraint:** per-level artifacts have `retention-days: 1`. The artifact
fallback has a ~24-hour window. Beyond that, only the cache path is
available. This is acceptable — the typical compile→test flow happens
within minutes to hours.

## 2. Parameter Changes

### 2.1 Rename `test_mode` → `build_mode`

Every reference to `test_mode` across the codebase changes to `build_mode`:

| File | What changes |
|------|-------------|
| `reactor.yml:10-13` | `workflow_call` input name and description |
| `reactor.yml:54-62` | `workflow_dispatch` input name, description, options |
| `reactor.yml:118` | `DRY_RUN` env derivation |
| `reactor.yml:328` | init-dashboard.py invocation: `--test-mode` → `--build-mode`, add `--source-run-id "${{ inputs.source_run_id }}"` |
| `reactor.yml:354` | compute-matrices.py invocation: `--test-mode` → `--build-mode` |
| `reactor.yml:361-366` | Build flags computation: `TEST_MODE` → `BUILD_MODE`, update enum comparisons to `"compile"` only (drop `"skip"`) |
| `reactor.yml:383` | Prepare job `DRY_RUN` env: `inputs.test_mode` → `inputs.build_mode` |
| `reactor.yml:572+` | All `--test-mode` args in build-level.sh calls |
| `reactor.yml:1155` | Finalize auto-retry invocation: `test_mode` → `build_mode`, add `source_run_id` arg |
| `build-level.sh:24,45` | `--test-mode` arg → `--build-mode`, `TEST_MODE` var → `BUILD_MODE` |
| `build-level.sh:73,82,88,107-108` | All `TEST_MODE` comparisons |
| `compute-matrices.py:295-296` | `--test-mode` arg → `--build-mode` |
| `compute-matrices.py:316,331` | `args.test_mode` → `args.build_mode` |
| `init-dashboard.py:225` | `test_mode` field → `build_mode` |
| `auto-retry.sh:10,17,94` | `TEST_MODE` var → `BUILD_MODE`, `-f test_mode` → `-f build_mode` |
| `index.html` | `test_mode` references in dashboard rendering |
| `run-with-progress.sh:340-346` | Build mode detection |
| `read-config.py` | Any `test_mode` references |

### 2.2 New enum values

```yaml
# reactor.yml — workflow_call
build_mode:
  description: "dry = validate only, compile = compile (no tests), test = test only (from cache), full = compile + test"
  type: string
  default: 'compile'

# reactor.yml — workflow_dispatch
build_mode:
  description: "dry = validate only, compile = compile (no tests), test = test only (from cache), full = compile + test"
  type: choice
  options:
    - dry
    - compile
    - test
    - full
  default: compile
```

**Mapping from old → new:**
- `skip` → `compile` (default changes from `skip` to `compile`)
- `compile` → `compile` (unchanged)
- `run` → `full`
- `dry` → `dry` (unchanged)

### 2.3 New input: `source_run_id`

```yaml
# reactor.yml — both workflow_call and workflow_dispatch
source_run_id:
  description: "Run ID of a compile build to test against (optional, for build_mode=test artifact fallback and dashboard linking)"
  type: string
  default: ''
```

Optional. When provided with `build_mode=test`:
- Enables artifact fallback (download per-level artifacts from that run)
- Enables dashboard overlay (link test build to compile build's phase data)

When omitted: cache-only, dashboard renders test build independently.

### 2.4 build-level.sh flag changes

```
Before: --test-mode "skip" --test-only "false" --skip-tests "false"
After:  --build-mode "compile" --test-only "false" --skip-tests "false"
```

The `--test-only` and `--skip-tests` flags remain — they're per-matrix-entry
overrides set by compute-matrices.py, orthogonal to the global `--build-mode`.

## 3. Workflow Changes (reactor.yml)

### 3.1 Concurrency group — build_mode-aware

```yaml
# Before (reactor.yml:107-109)
concurrency:
  group: overunity-${{ github.repository }}
  cancel-in-progress: ${{ inputs.if_running == 'cancel_existing' }}

# After
concurrency:
  group: overunity-${{ github.repository }}-${{ inputs.build_mode }}
  cancel-in-progress: ${{ inputs.if_running == 'cancel_existing' }}
```

A compile build and a test build run concurrently without cancelling each
other. Two compile builds still respect the concurrency policy.

### 3.2 Cache key — commit-pinned

```yaml
# Before (reactor.yml:564, 1089, 1118)
key: ${{ needs.read-config.outputs.project-key }}-${{ runner.os }}-latest

# After — restore uses commit-specific key with latest fallback
key: ${{ needs.read-config.outputs.project-key }}-${{ runner.os }}-${{ github.sha }}
restore-keys: |
  ${{ needs.read-config.outputs.project-key }}-${{ runner.os }}-${{ github.sha }}
  ${{ needs.read-config.outputs.project-key }}-${{ runner.os }}-

# After — save uses commit-specific key (finalize:1113-1118)
key: ${{ needs.read-config.outputs.project-key }}-${{ runner.os }}-${{ github.sha }}
```

Each level's restore step tries the commit-specific key first, falls back
to the most recent cache via prefix matching. The finalize job saves under
the commit-specific key.

**Cache eviction:** sha-pinned caches are managed by GitHub's automatic
LRU eviction — caches not accessed within 7 days are evicted, and GitHub
enforces a 10 GB per-repository limit beyond which oldest entries are
removed. With typical snapshot caches of 500 MB–1 GB, the 10 GB limit
accommodates 10–20 concurrent sha-pinned entries. For the transition from
`latest` to sha-pinned keys, the finalize delete step should clean up the
old `latest` key once and then be removed:

```yaml
# Transition: delete legacy latest key (remove this step after first deploy)
- name: Delete legacy snapshot cache
  if: steps.result.outputs.build_ok == 'true'
  env:
    GH_TOKEN: ${{ secrets.GH_PAT }}
  run: gh cache delete "${{ needs.read-config.outputs.project-key }}-${{ runner.os }}-latest" --repo ${{ github.repository }} 2>/dev/null || true
```

**Benefits beyond test mode:** resume builds and auto-retries on the same
commit get deterministic cache hits. Concurrent builds on different commits
don't overwrite each other's caches.

### 3.3 Artifact fallback for test mode

Each level job gets a conditional artifact download step when
`build_mode=test` and `source_run_id` is provided:

```yaml
- name: Download source build artifacts
  if: inputs.build_mode == 'test' && inputs.source_run_id != ''
  uses: actions/download-artifact@v4
  continue-on-error: true
  with:
    pattern: "m2-*"
    path: ${{ needs.read-config.outputs.cache-path || '~/.m2/repository' }}/${{ needs.read-config.outputs.artifact-group }}
    merge-multiple: true
    run-id: ${{ inputs.source_run_id }}
    github-token: ${{ secrets.GH_PAT || secrets.GITHUB_TOKEN }}
```

This step runs BEFORE the existing "Download build artifacts" step. The
existing step must be guarded to skip in test mode, since the current run
has no uploads and the step would emit misleading "no matching artifacts"
warnings:

```yaml
# Existing step — add test mode guard
- name: Download build artifacts
  if: inputs.build_mode != 'dry' && inputs.build_mode != 'test'
  uses: actions/download-artifact@v4
  continue-on-error: ${{ inputs.resume_from != '' }}
  with: { pattern: "m2-*", ... }
```

### 3.4 Level job guards

Each level's `if:` condition needs `build_mode != 'dry'` logic. Currently
uses `inputs.test_mode != 'dry'` — rename to `inputs.build_mode != 'dry'`.
No behavioral change for test mode — test mode runs all levels.

### 3.5 Artifact upload — skip in test mode

```yaml
# Before (reactor.yml:573-576)
- name: Upload artifacts
  if: inputs.test_mode != 'dry'
  uses: actions/upload-artifact@v4
  with: { name: "m2-L1-${{ matrix.name }}", ... }

# After
- name: Upload artifacts
  if: inputs.build_mode != 'dry' && inputs.build_mode != 'test'
  uses: actions/upload-artifact@v4
  with: { name: "m2-L1-${{ matrix.name }}", ... }
```

Test mode produces no new compiled artifacts — skip upload to avoid empty
artifact warnings and wasted time.

### 3.6 Finalize — test-mode-aware

In the finalize job:
- **Snapshot cache save**: skip when `build_mode=test` (nothing new to cache)
- **Publish**: skip when `build_mode=test` (nothing new to publish)
- **Auto-retry**: pass `build_mode` instead of `test_mode` to auto-retry.sh
- **Submodule update**: skip when `build_mode=test` (not compiling)

```yaml
# Snapshot cache save — skip for test mode
- name: Save project snapshot cache
  if: steps.result.outputs.build_ok == 'true' && inputs.build_mode != 'test'
  uses: actions/cache/save@v4
  ...

# Publish — skip for test mode
- name: Publish artifacts
  if: steps.result.outputs.build_ok == 'true' && inputs.build_mode != 'test' && ...
  ...
```

### 3.7 Prepare job — skip in test mode

The prepare job (reactor.yml:370–500) compiles base modules and uploads
them as `m2-L0-base`. Its `if:` condition currently only skips on resume:

```yaml
# Before (reactor.yml:372)
if: ${{ always() && !cancelled() && needs.gate.result == 'success' && inputs.resume_from == '' }}

# After
if: ${{ always() && !cancelled() && needs.gate.result == 'success' && inputs.resume_from == '' && inputs.build_mode != 'test' }}
```

In test mode, the prepare job's compilation steps (`provider_install_base`,
`provider_build_cmd` on base modules, `upload-artifact` for `m2-L0-base`)
all violate the test-only contract — they recompile from source for
~10–20 min. The snapshot cache already contains base module artifacts, so
level jobs don't need the prepare job's output.

Level jobs have `always() && !cancelled()` in their `if:` conditions, so
they still run when prepare is skipped (same as resume builds today).

The prepare job's non-compilation steps (checkout, submodule init, cycle
check, pipeline consistency check) are either redundant with level jobs
(checkout, submodule) or are pre-flight validations that apply only when
compiling. Skipping the entire job is correct.

Also update the `DRY_RUN` env in the prepare job:
```yaml
# Before (reactor.yml:383)
DRY_RUN: ${{ inputs.test_mode == 'dry' }}
# After
DRY_RUN: ${{ inputs.build_mode == 'dry' }}
```

### 3.8 Warm-cache job — skip in test mode

The warm-cache job (reactor.yml:194–297) downloads third-party
dependencies and calls `provider_install_base`. In test mode this wastes
5–20 minutes: compiled artifacts from the snapshot cache already contain
everything needed, and the dependency cache will be warm from the prior
compile build.

```yaml
# Before (reactor.yml:197)
if: ${{ !failure() && !cancelled() && inputs.resume_from == '' && inputs.test_mode != 'dry' }}

# After
if: ${{ !failure() && !cancelled() && inputs.resume_from == '' && inputs.build_mode != 'dry' && inputs.build_mode != 'test' }}
```

If a test build runs without a prior compile (edge case), the dependency
cache will be cold, but the test build would fail anyway due to missing
compiled artifacts — the fail-fast validation in §4.2 catches this before
time is wasted on dependency resolution.

## 4. Build Lifecycle (build-level.sh)

### 4.1 Test mode flow

The existing `TEST_ONLY` flag handling (build-level.sh:131-134) is correct
and unchanged. When `build_mode=test`, compute-matrices.py sets
`test_only=true` on all matrix entries, which triggers:

```bash
# build-level.sh:131-134 — already correct
if [ "$TEST_ONLY" = "true" ]; then
    BUILD_CMD=$(provider_test_cmd "$repo" "$BF")
    SKIP_FLAG=""
else
    BUILD_CMD=$(provider_build_cmd "$repo" "$BF")
fi
```

### 4.2 Validate-only install_base

In test mode, `provider_install_base` must NOT run — it can silently
recompile missing base modules, violating the test-only contract. Replace
with a validate-only check using a new provider function:

```bash
# Before (build-level.sh:81-85)
if [ "$BUILD_MODE" != "dry" ] && [ -n "$BASE_MODULES" ]; then
  export OVERUNITY_BASE_MODULES="$BASE_MODULES"
  provider_install_base
fi

# After
if [ "$BUILD_MODE" != "dry" ] && [ -n "$BASE_MODULES" ]; then
  export OVERUNITY_BASE_MODULES="$BASE_MODULES"
  if [ "$TEST_ONLY" = "true" ]; then
    # Validate base modules are installed in cache — fail fast if missing
    for mod in $BASE_MODULES; do
      if ! provider_check_base_installed "$mod" "$CACHE_PATH"; then
        echo "::error::[$LEVEL] Base module '$mod' not found in cache. Run a compile build first."
        exit 1
      fi
    done
  else
    provider_install_base
  fi
fi
```

**New provider function: `provider_check_base_installed`**

Add to `providers/INTERFACE.md`:

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `provider_check_base_installed` | `module_dir` `cache_path` | exit code (0 = installed) | Check if a base module's artifacts are installed in the local cache |

This replaces the buggy use of `provider_validate_artifacts` for existence
checking. `provider_validate_artifacts` is a corruption scanner (walks and
deletes corrupt files, always exits 0) — it cannot detect missing
artifacts. The new function performs a proper existence check using
provider-specific artifact layout knowledge.

Maven implementation:
```bash
provider_check_base_installed() {
  local mod="$1"
  local cache_path="$2"
  if [ ! -f "$mod/pom.xml" ]; then return 1; fi
  python3 -c "
import xml.etree.ElementTree as ET, os, sys
ns = '{http://maven.apache.org/POM/4.0.0}'
t = ET.parse('$mod/pom.xml')
g = (t.find(f'{ns}groupId') or t.find(f'{ns}parent/{ns}groupId')).text
a = t.find(f'{ns}artifactId').text
v = (t.find(f'{ns}version') or t.find(f'{ns}parent/{ns}version')).text
pom = os.path.join('$cache_path', g.replace('.', '/'), a, v, f'{a}-{v}.pom')
sys.exit(0 if os.path.isfile(pom) else 1)
"
}
```

Each provider must implement this function. For non-Maven providers
(npm, Gradle, Rust, .NET, custom), the implementation checks for the
equivalent installed artifact marker in the provider's cache layout.

### 4.3 Skip artifact collection

```bash
# After build loop (build-level.sh:143-152), guard with test_only check
if [ "$TEST_ONLY" != "true" ]; then
  # Existing artifact collection logic
  eval "find \"$ARTIFACT_PATH\" -type f \( $FIND_ARGS \)" > /tmp/m2-after.txt ...
  ...
  echo "::notice::Uploading $NEW new artifacts ..."
else
  echo "::notice::[$LEVEL] Test-only mode — skipping artifact collection"
  mkdir -p /tmp/m2-upload  # Empty upload dir for the upload step
fi
```

### 4.4 BUILD_MODE rename in skip-flag logic

```bash
# Before (build-level.sh:107-112)
if [ "$TEST_MODE" = "skip" ] || [ "$TEST_MODE" = "compile" ]; then
  SKIP_FLAG="$(provider_skip_tests_flag)"
fi

# After
if [ "$BUILD_MODE" = "compile" ]; then
  SKIP_FLAG="$(provider_skip_tests_flag)"
fi
```

The `skip` synonym is gone. `compile` is the only value that sets the
skip-tests flag at the global level.

### 4.5 Pre-test artifact validation at level jobs

In test mode, if the snapshot cache misses and no source artifacts are
available, `mvn test` fails with `ClassNotFoundException` after minutes of
setup. Add a fail-fast check before entering the build loop:

```bash
# After base module validation, before build loop (build-level.sh)
if [ "$TEST_ONLY" = "true" ]; then
  for repo in $REPOS; do
    # Check that compiled classes exist for this repo
    if ! provider_check_test_ready "$repo" "$CACHE_PATH"; then
      echo "::error::[$LEVEL] No compiled artifacts found for '$repo'. Run a compile build first."
      exit 1
    fi
  done
fi
```

**New provider function: `provider_check_test_ready`**

Add to `providers/INTERFACE.md`:

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `provider_check_test_ready` | `repo_dir` `cache_path` | exit code (0 = ready) | Check if compiled artifacts exist for a repo, sufficient to run tests |

Maven implementation — checks that the module's installed JAR or POM
exists in the local repository:
```bash
provider_check_test_ready() {
  local repo="$1"
  local cache_path="$2"
  local artifact_group="${OVERUNITY_ARTIFACT_GROUP:-}"
  local artifact_path="$cache_path${artifact_group:+/$artifact_group}"
  if [ ! -d "$artifact_path" ]; then return 1; fi
  local jar_count
  jar_count=$(find "$artifact_path" -name "*.jar" -type f 2>/dev/null | head -1)
  [ -n "$jar_count" ]
}
```

This catches missing artifacts early (seconds) rather than late
(minutes of setup followed by `ClassNotFoundException`).

## 5. Matrix Generation (compute-matrices.py)

### 5.1 Rename --test-mode → --build-mode

```python
# Before (compute-matrices.py:295-296)
parser.add_argument('--test-mode', default='skip', help='Test mode (skip/run/dry)')

# After
parser.add_argument('--build-mode', default='compile', help='Build mode (dry/compile/test/full)')
```

### 5.2 Global test mode

When `build_mode=test`, set `test_only=true` on matrix entries, but
**exclude entries for stacks that have `test_slices`** — those stacks'
testing is handled entirely by the slice entries injected at the next
level. Including the original entry would cause duplicate test execution
(the original runs all tests, then slices also run subset tests).

```python
# After matrix construction and test slice injection (compute-matrices.py)
if args.build_mode == 'test':
    # Identify which repos are covered by test slices
    sliced_repos = set()
    for level in pipeline.get('levels', []):
        for stack in level.get('stacks', []):
            if isinstance(stack, dict) and 'test_slices' in stack:
                sliced_repos.add(' '.join(stack['repos']))

    for key, matrix in matrices.items():
        if sliced_repos:
            # Remove original entries for sliced stacks — slices handle all testing
            matrix['include'] = [e for e in matrix.get('include', [])
                                 if e.get('repos') not in sliced_repos]
        # Set test_only on remaining entries
        for entry in matrix.get('include', []):
            entry['test_only'] = 'true'
```

**Why exclusion, not `skip_tests`:** In `full` mode, the existing code
sets `skip_tests=true` on original entries for sliced stacks (they compile
but don't test). But when `test_only=true` is applied globally (§5.2),
build-level.sh:131–134 clears `SKIP_FLAG` — the `test_only` override
takes precedence over `skip_tests`. The result would be: original entry
runs ALL tests (via `provider_test_cmd` with no skip flag), then slices
also run subset tests at the next level. Excluding the original entry
eliminates the duplicate entirely.

### 5.3 Test slicing compatibility

Test slicing (`collect_test_slices`) currently activates when
`test_mode=run`. Update to activate for both `full` and `test`:

```python
# Before (compute-matrices.py:316)
test_slices = collect_test_slices(pipeline, args.test_mode, ...)

# collect_test_slices internal check:
# Before
if test_mode != 'run':
    return {}

# After
if test_mode not in ('full', 'test'):
    return {}
```

In `full` mode, test slicing creates compile entries (`test_only=false`,
`skip_tests=true`) and test entries (`test_only=true`). In `test` mode,
the original entries for sliced stacks are excluded from the matrix
(§5.2), leaving only the slice entries with `test_only=true` — slicing
distributes which tests each entry runs without duplication.

## 6. Self-Healing and Retry

### 6.1 run-with-progress.sh — build mode detection

```bash
# Before (run-with-progress.sh:340-346)
if [ "${DRY_RUN:-}" = "true" ]; then
  BUILD_MODE="dry-run"
elif echo "${MVN_COMMON:-} $*" | grep -q "DskipTests"; then
  BUILD_MODE="compile-only"
else
  BUILD_MODE="compile+test"
fi

# After — use the actual BUILD_MODE from env
DISPLAY_MODE="${BUILD_MODE:-compile}"
if [ "$DISPLAY_MODE" = "dry" ]; then
  DISPLAY_MODE="dry-run"
elif [ "${TEST_ONLY:-}" = "true" ]; then
  DISPLAY_MODE="test-only"
elif echo "${MVN_COMMON:-} $*" | grep -q "DskipTests"; then
  DISPLAY_MODE="compile-only"
else
  DISPLAY_MODE="compile+test"
fi
echo "::notice::[$PHASE] mode=$DISPLAY_MODE"
```

Note: `BUILD_MODE` is now used by the actual workflow parameter. The local
variable in run-with-progress.sh that was also named `BUILD_MODE` (for
display only) must be renamed to `DISPLAY_MODE` to avoid collision.

The timing breakdown section (run-with-progress.sh:390–397) also
references the old `BUILD_MODE` local variable and must be updated:

```bash
# Before (run-with-progress.sh:392-397)
if [ "$BUILD_MODE" = "compile+test" ]; then
  echo "[TIMING_BREAKDOWN] build_time=$PHASE_ELAPSED test_time=0" >> "$LOGFILE"
elif [ "$BUILD_MODE" = "compile-only" ]; then
  echo "[TIMING_BREAKDOWN] build_time=$PHASE_ELAPSED test_time=0" >> "$LOGFILE"
fi

# After — use DISPLAY_MODE, add test-only case
if [ "$DISPLAY_MODE" = "compile+test" ]; then
  echo "[TIMING_BREAKDOWN] build_time=$PHASE_ELAPSED test_time=0" >> "$LOGFILE"
elif [ "$DISPLAY_MODE" = "compile-only" ]; then
  echo "[TIMING_BREAKDOWN] build_time=$PHASE_ELAPSED test_time=0" >> "$LOGFILE"
elif [ "$DISPLAY_MODE" = "test-only" ]; then
  echo "[TIMING_BREAKDOWN] build_time=0 test_time=$PHASE_ELAPSED" >> "$LOGFILE"
fi
```

### 6.2 Self-healing — test-mode-aware repair classes

In test mode, compilation repair classes are irrelevant:

```bash
# In run_with_healing() (run-with-progress.sh:175-335)
# After the code/test failure classification:

# Skip compilation-specific infrastructure repairs in test-only mode
if [ "${TEST_ONLY:-}" = "true" ]; then
  # Corrupt JAR in test mode = missing/stale cache, not repairable
  if grep -qE "ZipException|zip END header not found" "$LOGFILE" 2>/dev/null; then
    echo "::error::[$PHASE] Corrupt JAR in test-only mode — cache may be stale. Run a compile build."
    echo "[FAILURE_CLASS] stale_cache" >> "$LOGFILE"
    return $EXIT_CODE
  fi
fi
```

Repair classes that DO apply in test mode:
- `network` — test infrastructure might need network
- `oom` — tests can OOM
- `disk_full` — tests can fill disk
- `lock_contention` — concurrent test processes

Repair classes that DON'T apply:
- `corrupt_jar` — can't re-download/recompile in test mode
- `cdn_resolution` — no dependency resolution in test mode
- `corrupt_jandex` — compilation artifact issue

### 6.3 auto-retry.sh — distinguish failure types

auto-retry.sh gains a 5th parameter for source_run_id:

```bash
# Usage: bash scripts/auto-retry.sh <retry_count> <build_mode> <submodule_update> <submodule_list> <source_run_id>
SOURCE_RUN_ID="${5:-}"
```

```bash
# auto-retry.sh — after determining FAILED_LEVEL

# In test mode, distinguish flaky-test from missing-artifact
if [ "$BUILD_MODE" = "test" ]; then
  # Check if the failure was a missing artifact / stale cache
  if echo "$ERROR_TEXT" | grep -qE "ClassNotFoundException|NoClassDefFoundError|ZipException|could not resolve"; then
    echo "::error::Build failed in test mode due to missing artifacts. A compile build is needed."
    echo "::error::Auto-retry skipped — rerunning test mode would fail the same way."
    exit 0  # Don't retry — the user needs to compile first
  fi
  # Flaky test failures: retry in test mode
fi

# Retry dispatch — propagate all parameters including source_run_id
gh workflow run reactor.yml \
  -f build_mode="$BUILD_MODE" \
  -f submodule_update="$SUBMODULE_UPDATE" \
  -f submodule_list="$SUBMODULE_LIST" \
  -f retry_count="$RETRY" \
  -f resume_from="$RESUME" \
  -f source_run_id="$SOURCE_RUN_ID"
```

The finalize invocation must pass `source_run_id`:
```yaml
# Before (reactor.yml:1155)
run: bash .overunity/scripts/auto-retry.sh "${{ inputs.retry_count }}" "${{ inputs.test_mode }}" "${{ inputs.submodule_update }}" "${{ inputs.submodule_list }}"

# After
run: bash .overunity/scripts/auto-retry.sh "${{ inputs.retry_count }}" "${{ inputs.build_mode }}" "${{ inputs.submodule_update }}" "${{ inputs.submodule_list }}" "${{ inputs.source_run_id }}"
```

Without `source_run_id` propagation, retried test builds lose artifact
fallback capability and dashboard linking.

## 7. Dashboard — Data Model (init-dashboard.py)

### 7.1 Rename test_mode → build_mode

```python
# Before (init-dashboard.py:225)
'test_mode': args.test_mode,

# After
'build_mode': args.build_mode,
```

Update the `--test-mode` CLI arg to `--build-mode` as well.

**History normalization:** The archival code (init-dashboard.py:116–153)
copies fields from `prev` (the previous `current` entry). After the
rename, `prev` entries written before the change still use `test_mode`.
Normalize during archival:

```python
# Before (init-dashboard.py:124)
'test_mode': prev.get('test_mode'),

# After — normalize across the rename boundary
'build_mode': prev.get('build_mode') or prev.get('test_mode'),
```

And in the dashboard frontend (index.html), normalize when reading
history entries:

```javascript
// In renderHistory() and badge rendering
const mode = entry.build_mode || entry.test_mode || 'unknown';
```

This ensures old history entries (with `test_mode`) render correctly
alongside new entries (with `build_mode`).

### 7.2 New fields for test mode

```python
# When build_mode=test, add source build reference
data['current']['source_run_id'] = args.source_run_id or None
```

### 7.3 Carry-forward compile phase data

When `build_mode=test` and a dashboard backend is available, query it for
the source build's progress data and carry forward phase metadata:

```python
# New function in init-dashboard.py
def carry_forward_compile_data(dashboard_url, source_run_id, phase_list):
    """Fetch compile build's phase data and merge into test build phases."""
    if not dashboard_url or not source_run_id:
        return [{'name': p, 'status': 'pending'} for p in phase_list]

    try:
        import urllib.request
        resp = urllib.request.urlopen(f"{dashboard_url}/progress", timeout=10)
        data = json.loads(resp.read())
    except Exception:
        # Graceful degradation — render as independent build
        return [{'name': p, 'status': 'pending'} for p in phase_list]

    # Find source build in current or history
    source = None
    current = data.get('current', {})
    if str(current.get('run_id')) == str(source_run_id):
        source = current
    else:
        for h in data.get('history', []):
            if str(h.get('run_id')) == str(source_run_id):
                source = h
                break

    if not source:
        return [{'name': p, 'status': 'pending'} for p in phase_list]

    # Build phase map from source
    source_phases = {p['name']: p for p in source.get('phases', [])}

    phases = []
    for p_name in phase_list:
        if p_name in source_phases:
            sp = dict(source_phases[p_name])
            sp['status'] = 'testing'
            sp['compiled_at'] = source.get('started')
            sp['compiled_duration_s'] = sp.pop('duration_s', None)
            sp['compiled_status'] = source_phases[p_name].get('status')
            # Clear test-specific fields — they'll be populated as tests run
            sp['tests_run'] = 0
            sp['tests_failed'] = 0
            sp['tests_flaky'] = 0
            sp['test_duration_s'] = None
            phases.append(sp)
        else:
            phases.append({'name': p_name, 'status': 'pending'})

    return phases
```

Usage in `main()`:

```python
if args.build_mode == 'test':
    phase_objects = carry_forward_compile_data(
        dashboard_url, args.source_run_id, phase_list)
else:
    # existing phase construction logic
    ...
```

### 7.4 Updated data model

A test build's current entry includes:

```json
{
  "run_id": "46200000000",
  "build_mode": "test",
  "source_run_id": "46177796637",
  "commit": "9e2d5c8",
  "started": "2026-11-28T18:43:00Z",
  "phases": [
    {
      "name": "platform",
      "status": "testing",
      "compiled_at": "2026-11-28T16:42:20Z",
      "compiled_duration_s": 66,
      "compiled_status": "success",
      "modules": 118,
      "loc": { "java": 85000, "xml": 12000 },
      "tests_run": 0,
      "tests_failed": 0,
      "tests_flaky": 0,
      "test_duration_s": null
    }
  ]
}
```

As tests complete, `update-progress.sh` populates `tests_run`,
`tests_failed`, `tests_flaky`, and `test_duration_s`. The status
transitions from `testing` to `success` or `failure`.

## 8. Dashboard — Frontend (index.html)

### 8.1 New CSS status: `.phase.testing`

```css
/* After .phase.verified (index.html:~70) */
.phase.testing {
  background: #2563eb22;
  border: 2px solid #2563eb;
  animation: testing-pulse 2s ease-in-out infinite;
}
.phase.testing.has-results {
  border-color: #f59e0b;
}
@keyframes testing-pulse {
  0%, 100% { border-color: #2563eb; }
  50% { border-color: #f59e0b; }
}
```

Blue background (compiled) with pulsing amber border (tests running).
When test results start arriving (`.has-results`), the border stays amber.

### 8.2 phaseBox() — overlay rendering

```javascript
// In phaseBox() (index.html:618-650)
// Add test overlay rendering after the existing status rendering

if (phase.status === 'testing') {
  // Show compile stats as baseline
  if (phase.compiled_duration_s != null) {
    el.querySelector('.duration').textContent =
      `compiled: ${fmt(phase.compiled_duration_s)}`;
  }
  // Show test progress overlay
  if (phase.tests_run > 0) {
    el.classList.add('has-results');
    const pct = phase.tests_failed > 0
      ? Math.round((1 - phase.tests_failed / phase.tests_run) * 100)
      : 100;
    // Add progress bar
    const bar = document.createElement('div');
    bar.className = 'test-progress';
    bar.style.width = pct + '%';
    bar.style.background = phase.tests_failed > 0 ? '#ef4444' : '#22c55e';
    el.appendChild(bar);
    el.querySelector('.tests').textContent =
      `${phase.tests_run} tests · ${phase.tests_failed} failed`;
  }
  if (phase.test_duration_s != null) {
    el.querySelector('.duration').textContent +=
      ` · testing: ${fmt(phase.test_duration_s)}`;
  }
}
```

### 8.3 Graceful degradation

When `source_run_id` is missing or the backend couldn't fetch compile data,
phases have `status: 'pending'` (no compile overlay). The dashboard renders
the test build as an independent build — same as any other build_mode.

The only visual differences for a degraded test build:
- `build_mode` badge shows "test" instead of "compile" or "full"
- Phase boxes transition `pending → in_progress → success/failure` normally

### 8.4 renderHistory() — linked test builds

```javascript
// In renderHistory() (index.html:815-846)
// After rendering the main history entry line

if (entry.build_mode === 'test' && entry.source_run_id) {
  // Add "compiled from" sub-line
  const sourceLink = document.createElement('div');
  sourceLink.className = 'history-source';
  sourceLink.textContent = `compiled from: Run #${entry.source_run_id}`;
  sourceLink.style.cssText = 'font-size:0.8em; color:#6b7280; margin-left:1.5em;';
  sourceLink.onclick = () => expandBuild(entry.source_run_id);
  el.appendChild(sourceLink);
}
```

### 8.5 Build trigger modal

Add `test` to the `build_mode` dropdown in the manual trigger modal
(index.html:217-218). When `test` is selected, show the optional
`source_run_id` input field.

### 8.6 build_mode rename in frontend

Replace all `test_mode` references in JavaScript with `build_mode`:
- Badge rendering
- Filter/sort logic
- Modal trigger form
- Chart annotations

## 9. Consumer Guide

### 9.1 Manual trigger

```bash
# Trigger a test build against the last compile's cached artifacts
gh workflow run ci.yml -f build_mode=test

# Trigger with explicit source for artifact fallback + dashboard linking
gh workflow run ci.yml -f build_mode=test -f source_run_id=46177796637
```

### 9.2 Automated compile→test pipeline (workflow_run)

Consumers can wire automatic test builds using GitHub's `workflow_run`
trigger. No changes to reactor.yml needed:

```yaml
# .github/workflows/ci-test.yml — consumer adds this file
name: CI Tests
on:
  workflow_run:
    workflows: ["CI"]  # name of the consumer's compile workflow
    types: [completed]

jobs:
  test:
    if: >
      github.event.workflow_run.conclusion == 'success' &&
      github.event.workflow_run.head_branch == github.event.repository.default_branch
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      build_mode: test
      source_run_id: ${{ github.event.workflow_run.id }}
    secrets: inherit
```

The `source_run_id` is automatically available from the trigger context —
no manual input needed. The `workflow_run` trigger is consumer-side, so
reactor.yml stays simple.

**Commit pinning:** The `workflow_run` event fires asynchronously — by the
time the test workflow starts, new commits may have been pushed to the
branch. Without pinning, the test build checks out the latest branch HEAD
(commit B) but tests compiled code from the compile build's commit (A).
Consumers **must** pin the checkout to the compile build's commit:

```yaml
steps:
  - uses: actions/checkout@v4
    with:
      ref: ${{ github.event.workflow_run.head_sha }}
```

The snapshot cache restore uses `restore-keys` prefix matching, so even
if `github.sha` differs from the compile build's SHA, the prefix fallback
(`project-key-os-`) picks up the most recent cache (typically the compile
build's). The `source_run_id` artifact fallback provides a second safety
net if the cache misses.

### 9.3 overunity.yaml — no changes needed

Test mode is controlled entirely by workflow inputs. The `overunity.yaml`
config file doesn't need a `build_mode` setting — it describes the
pipeline topology and build configuration, not the trigger mode.

## 10. Acceptance Criteria

- [ ] `build_mode` replaces `test_mode` throughout the codebase (including reactor.yml invocation sites for compute-matrices.py and init-dashboard.py)
- [ ] `build_mode=test` runs `provider_test_cmd` at all levels via snapshot cache
- [ ] Commit-pinned cache keys (`project-key-os-{sha}`) for all build modes, with legacy `latest` key cleanup
- [ ] `source_run_id` optional input — enables artifact fallback and dashboard linking
- [ ] Dashboard shows `testing` status with blue baseline + test progress overlay
- [ ] Dashboard history links test builds to their compile source
- [ ] Dashboard history normalizes `build_mode`/`test_mode` across the rename boundary
- [ ] Dashboard degrades gracefully without backend or `source_run_id`
- [ ] Concurrency group includes `build_mode` — compile and test don't cancel each other
- [ ] Artifact upload skipped in test mode
- [ ] Existing download-artifact step guarded with `build_mode != 'test'`
- [ ] Prepare job skipped in test mode (no base module compilation)
- [ ] Warm-cache job skipped in test mode
- [ ] `provider_install_base` replaced with `provider_check_base_installed` in test mode
- [ ] `provider_check_test_ready` validates artifacts exist before running tests
- [ ] Self-healing skips compilation repair classes in test mode
- [ ] Auto-retry distinguishes flaky-test (retry as test) from missing-artifact (don't retry)
- [ ] Auto-retry propagates `source_run_id` to retried builds
- [ ] Test slicing in test mode excludes original entries for sliced stacks (no duplicate execution)
- [ ] `run-with-progress.sh` timing breakdown uses `DISPLAY_MODE`, includes `test-only` case
- [ ] All providers implement `provider_check_base_installed` and `provider_check_test_ready`
- [ ] `workflow_run` consumer guide includes commit pinning recommendation
- [ ] Tests updated for new build_mode parameter

## 11. References

- `reactor.yml:10-13,54-62` — current test_mode input definitions
- `reactor.yml:107-109` — concurrency group
- `reactor.yml:559-564` — snapshot cache restore (current key: `project-key-os-latest`)
- `reactor.yml:1084-1118` — finalize cache save/restore
- `build-level.sh:28-29,45-50` — test-mode/test-only flag parsing
- `build-level.sh:81-85` — install_base call
- `build-level.sh:107-112` — skip-flag logic
- `build-level.sh:131-134` — TEST_ONLY → provider_test_cmd
- `build-level.sh:143-152` — artifact collection
- `compute-matrices.py:277` — per-entry test_only flag
- `compute-matrices.py:295-296` — test-mode arg
- `compute-matrices.py:316,331` — test slicing activation
- `run-with-progress.sh:175-335` — self-healing repair logic
- `run-with-progress.sh:340-346` — build mode detection (display)
- `auto-retry.sh:10,17,93-98` — retry dispatch with test_mode
- `init-dashboard.py:217-232` — dashboard init payload
- `index.html:64-72` — phase status CSS
- `index.html:618-650` — phaseBox rendering
- `index.html:815-846` — renderHistory
- `providers/INTERFACE.md` — provider_test_cmd, provider_cache_paths, provider_validate_artifacts, provider_check_base_installed (new), provider_check_test_ready (new)
- Decision review: R1-02 (skip/compile confusion), R1-03 (source_run_id friction), R1-04 (artifact retention), R1-06 (concurrency group), R1-09 (install_base recompiles), R1-11 (lifecycle gaps)
- Adversarial review R1: prepare job guard, test slicing dedup, validate-only fix, auto-retry source_run_id, warm-cache guard, cache eviction, workflow_run commit pinning, history normalization, timing breakdown, config invocations, pre-test validation, download-artifact guard
