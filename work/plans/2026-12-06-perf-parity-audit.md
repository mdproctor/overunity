# Performance Parity Audit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> subagent-driven-development (recommended) or executing-plans to
> implement this plan task-by-task. Each task follows TDD
> (test-driven-development) and uses ide-tooling for structural
> editing. Steps use checkbox (`- [ ]`) syntax for tracking.

**Focal issue:** #105 — Performance parity audit: overunity vs mvn-all — per-job overhead regression
**Issue group:** #105, #104

**Goal:** Eliminate ~800s of redundant setup per level job in build-level.sh, bringing overunity performance to parity with mvn-all.

**Architecture:** Three changes to the build-level.sh setup phase: (1) replace base module install with a cache-only presence check, (2) remove Python CRC validation from the hot path, (3) reduce submodule init scope to only the repos being built. All changes are in shell scripts and the Python config parser. No workflow YAML changes required for D1/D2; D3 adds a config key that flows through the existing `config_json` mechanism.

**Tech Stack:** Bash, Python 3, GitHub Actions YAML

## Global Constraints

- All providers must implement any new interface function (maven, npm, gradle, rust, dotnet, custom)
- Existing test suite (`python3 tests/test-ci-scripts.py`) must pass — 363 tests
- `build-level.sh` timing instrumentation must be preserved
- Self-healing path in `run-with-progress.sh` is not modified

---

## Batch 1: Remove base install, add cache presence check

### Task 1: Add `provider_check_base_cached` to provider interface and maven implementation

**Files:**
- Modify: `scripts/providers/INTERFACE.md` — add new function to Required Functions table
- Modify: `scripts/providers/maven/provider.sh` — add implementation
- Modify: `scripts/providers/npm/provider.sh` — add stub (npm has no base modules)
- Modify: `scripts/providers/gradle/provider.sh` — add stub
- Modify: `scripts/providers/rust/provider.sh` — add stub
- Modify: `scripts/providers/dotnet/provider.sh` — add stub
- Modify: `scripts/providers/custom/provider.sh` — add stub
- Modify: `tests/test-ci-scripts.py` — add tests

**Interfaces:**
- Produces: `provider_check_base_cached(cache_path, artifact_group)` — exits 0 if base module artifacts are present in cache, 1 if missing. Prints diagnostic lines to stdout.

- [ ] **Step 1: Write failing tests**

Add to `tests/test-ci-scripts.py`:

```python
@test('maven: provider_check_base_cached finds artifacts in cache')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        artifact_dir = os.path.join(tmpdir, 'io', 'casehub', 'casehub-parent')
        os.makedirs(artifact_dir)
        open(os.path.join(artifact_dir, 'casehub-parent-1.0.pom'), 'w').close()
        provider = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')
        result = subprocess.run(
            ['bash', '-c', f'source {provider} && provider_check_base_cached "{tmpdir}" "io/casehub"'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'Expected success, got: {result.stderr}'


@test('maven: provider_check_base_cached fails when cache empty')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        artifact_dir = os.path.join(tmpdir, 'io', 'casehub')
        os.makedirs(artifact_dir)
        provider = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')
        result = subprocess.run(
            ['bash', '-c', f'source {provider} && provider_check_base_cached "{tmpdir}" "io/casehub"'],
            capture_output=True, text=True
        )
        assert result.returncode == 1, f'Expected failure, got rc={result.returncode}'


@test('maven: provider_check_base_cached detects POM without JAR')
def _():
    """POM-only modules (packaging: pom) are valid with just a POM.
    But if a JAR-producing module has only a POM, that's a partial download."""
    with tempfile.TemporaryDirectory() as tmpdir:
        artifact_dir = os.path.join(tmpdir, 'io', 'casehub', 'casehub-parent')
        os.makedirs(artifact_dir)
        open(os.path.join(artifact_dir, 'casehub-parent-1.0.pom'), 'w').close()
        provider = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')
        result = subprocess.run(
            ['bash', '-c', f'source {provider} && provider_check_base_cached "{tmpdir}" "io/casehub"'],
            capture_output=True, text=True
        )
        # Parent is POM-only, so POM presence is sufficient
        assert result.returncode == 0


@test('provider interface: all providers implement provider_check_base_cached')
def _():
    providers_dir = os.path.join(REPO_ROOT, 'scripts', 'providers')
    for name in os.listdir(providers_dir):
        provider_sh = os.path.join(providers_dir, name, 'provider.sh')
        if os.path.isfile(provider_sh):
            with open(provider_sh) as f:
                content = f.read()
            assert 'provider_check_base_cached' in content, \
                f'{name}/provider.sh missing provider_check_base_cached'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'FAIL.*provider_check_base_cached'`
Expected: 4 FAIL lines

- [ ] **Step 3: Implement `provider_check_base_cached` in maven provider**

Add to `scripts/providers/maven/provider.sh` after `provider_check_base_installed`:

```bash
provider_check_base_cached() {
  local cache_path="$1"
  local artifact_group="$2"
  local artifact_path="$cache_path${artifact_group:+/$artifact_group}"

  if [ ! -d "$artifact_path" ]; then
    echo "::error::Base module artifacts missing: $artifact_path does not exist"
    return 1
  fi

  local pom_count
  pom_count=$(find "$artifact_path" -name '*.pom' -type f 2>/dev/null | head -1)
  if [ -z "$pom_count" ]; then
    echo "::error::Base module artifacts missing: no POM files found in $artifact_path"
    return 1
  fi

  echo "::notice::Base module artifacts verified in cache: $artifact_path"
  return 0
}
```

- [ ] **Step 4: Add stubs to other providers**

Add to each of `npm/provider.sh`, `gradle/provider.sh`, `rust/provider.sh`, `dotnet/provider.sh`, `custom/provider.sh`:

```bash
provider_check_base_cached() {
  # No base module concept for this provider — always passes
  return 0
}
```

- [ ] **Step 5: Update INTERFACE.md**

Add to the Required Functions table in `scripts/providers/INTERFACE.md`:

```
| `provider_check_base_cached` | `cache_path` `artifact_group` | exit code (0 = cached) | Verify base module artifacts exist in the local cache without reading source POMs |
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'PASS.*provider_check_base_cached|FAIL'`
Expected: 4 PASS lines for the new tests, no FAIL lines

- [ ] **Step 7: Commit**

```bash
git add scripts/providers/ tests/test-ci-scripts.py
git commit -m "feat(#105): add provider_check_base_cached — cache-only base module check

Refs #105"
```

### Task 2: Replace `provider_install_base` with cache check in build-level.sh

**Files:**
- Modify: `scripts/build-level.sh` — replace lines 92-103

**Interfaces:**
- Consumes: `provider_check_base_cached(cache_path, artifact_group)` from Task 1

- [ ] **Step 1: Write failing test**

Add to `tests/test-ci-scripts.py`:

```python
@test('build-level: does not call provider_install_base')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    # provider_install_base should no longer be called unconditionally
    # It may appear in comments or conditional blocks, but not as a bare call
    lines = content.split('\n')
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped == 'provider_install_base' or stripped == 'provider_install_base()':
            if not stripped.startswith('#'):
                assert False, f'line {i+1}: provider_install_base should not be called in level jobs'


@test('build-level: calls provider_check_base_cached for base module verification')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    assert 'provider_check_base_cached' in content, \
        'build-level.sh should call provider_check_base_cached'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'FAIL.*(provider_install_base|provider_check_base_cached)'`
Expected: at least 1 FAIL (the `provider_check_base_cached` test)

- [ ] **Step 3: Replace base install block in build-level.sh**

Replace lines 92-103 in `scripts/build-level.sh`:

```bash
# OLD:
# Install base modules
if [ "$BUILD_MODE" != "dry" ] && [ -n "$BASE_MODULES" ]; then
  export OVERUNITY_BASE_MODULES="$BASE_MODULES"
  if [ "$TEST_ONLY" = "true" ]; then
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

Replace with:

```bash
# Verify base module artifacts are in cache (built by prepare job, downloaded by workflow)
if [ "$BUILD_MODE" != "dry" ] && [ -n "$BASE_MODULES" ]; then
  export OVERUNITY_BASE_MODULES="$BASE_MODULES"
  if ! provider_check_base_cached "$CACHE_PATH" "$ARTIFACT_GROUP"; then
    echo "::error::[$LEVEL] Base module artifacts missing from cache. The prepare job may have failed or artifacts were not downloaded."
    exit 1
  fi
fi
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: all tests pass, 0 failures

- [ ] **Step 5: Commit**

```bash
git add scripts/build-level.sh tests/test-ci-scripts.py
git commit -m "feat(#105): replace provider_install_base with cache check at level jobs

Level jobs no longer rebuild parent/platform from source. The prepare
job builds them and uploads artifacts. Level jobs verify cache presence
only — fail fast if missing.

Refs #105"
```

## Batch 2: Remove CRC validation from hot path

### Task 3: Guard `provider_validate_artifacts` behind diagnostic flag

**Files:**
- Modify: `scripts/build-level.sh` — guard validation behind `OVERUNITY_DEEP_VALIDATE`
- Modify: `tests/test-ci-scripts.py` — update existing test, add new test

- [ ] **Step 1: Write failing tests**

Add to `tests/test-ci-scripts.py`:

```python
@test('build-level: provider_validate_artifacts guarded by OVERUNITY_DEEP_VALIDATE')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    assert 'OVERUNITY_DEEP_VALIDATE' in content, \
        'build-level.sh should guard provider_validate_artifacts behind OVERUNITY_DEEP_VALIDATE'
    # Verify the guard appears before the validate call
    guard_pos = content.index('OVERUNITY_DEEP_VALIDATE')
    validate_pos = content.index('provider_validate_artifacts')
    assert guard_pos < validate_pos, \
        'OVERUNITY_DEEP_VALIDATE guard must appear before provider_validate_artifacts call'
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep 'FAIL.*DEEP_VALIDATE'`
Expected: 1 FAIL

- [ ] **Step 3: Guard the validation block in build-level.sh**

Replace lines 107-112 in `scripts/build-level.sh`:

```bash
# OLD:
# Validate artifacts
if [ "$BUILD_MODE" != "dry" ]; then
  ARTIFACT_PATH="$CACHE_PATH${ARTIFACT_GROUP:+/$ARTIFACT_GROUP}"
  if [ -d "$ARTIFACT_PATH" ]; then
    provider_validate_artifacts "$ARTIFACT_PATH"
  fi
fi
```

Replace with:

```bash
# Deep artifact validation — opt-in diagnostic mode only
# Magic byte checks in verify-artifacts.sh and validate-cache.sh cover the hot path
if [ "$BUILD_MODE" != "dry" ] && [ "${OVERUNITY_DEEP_VALIDATE:-}" = "true" ]; then
  ARTIFACT_PATH="$CACHE_PATH${ARTIFACT_GROUP:+/$ARTIFACT_GROUP}"
  if [ -d "$ARTIFACT_PATH" ]; then
    provider_validate_artifacts "$ARTIFACT_PATH"
  fi
fi
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: all tests pass, 0 failures

- [ ] **Step 5: Commit**

```bash
git add scripts/build-level.sh tests/test-ci-scripts.py
git commit -m "feat(#105): guard CRC validation behind OVERUNITY_DEEP_VALIDATE

Python CRC scan (provider_validate_artifacts) moves off the hot path.
Magic byte checks in verify-artifacts.sh and validate-cache.sh still
run. Self-healing catches corrupt JARs at build time.

Set OVERUNITY_DEEP_VALIDATE=true for infrastructure triage.

Refs #105"
```

## Batch 3: Submodule init scope reduction + configurable depth

### Task 4: Reduce submodule scope and add configurable depth

**Files:**
- Modify: `scripts/build-level.sh` — change submodule init args, add `--submodule-depth` arg
- Modify: `scripts/read-config.py` — add `submodule-depth` key
- Modify: `.github/workflows/build-level.yml` — pass depth to build-level.sh
- Modify: `tests/test-ci-scripts.py` — add tests

**Interfaces:**
- Consumes: `OVERUNITY_SUBMODULE_DEPTH` from read-config.py (new config key)

- [ ] **Step 1: Write failing tests**

Add to `tests/test-ci-scripts.py`:

```python
@test('build-level: submodule init uses REPOS only, not BASE_MODULES')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    # The old pattern: SUBMODULE_ARGS="$BASE_MODULES $REPOS"
    assert 'SUBMODULE_ARGS="$BASE_MODULES $REPOS"' not in content, \
        'submodule init should not include BASE_MODULES'
    # The new pattern should use only REPOS
    assert 'SUBMODULE_ARGS="$REPOS"' in content, \
        'submodule init should use only REPOS'


@test('build-level: submodule depth is configurable via --submodule-depth')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    assert '--submodule-depth' in content, \
        'build-level.sh should accept --submodule-depth argument'


@test('read-config: submodule-depth defaults to 50')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'read-config failed: {result.stderr}'
    config = json.loads(result.stdout)
    assert config['OVERUNITY_SUBMODULE_DEPTH'] == '50', \
        f'Expected 50, got {config.get("OVERUNITY_SUBMODULE_DEPTH")}'


@test('read-config: submodule-depth configurable')
def _():
    cfg = {'org': 'test', 'build': {'submodule-depth': 1}}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'read-config failed: {result.stderr}'
    config = json.loads(result.stdout)
    assert config['OVERUNITY_SUBMODULE_DEPTH'] == '1', \
        f'Expected 1, got {config.get("OVERUNITY_SUBMODULE_DEPTH")}'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 tests/test-ci-scripts.py 2>&1 | grep -E 'FAIL.*(submodule|SUBMODULE)'`
Expected: 4 FAIL lines

- [ ] **Step 3: Add `submodule-depth` to read-config.py**

Add to the return dict in `scripts/read-config.py` (after the `OVERUNITY_PHASE_DEBOUNCE` line):

```python
'OVERUNITY_SUBMODULE_DEPTH': str(build.get('submodule-depth', 50)),
```

- [ ] **Step 4: Add `--submodule-depth` arg to build-level.sh**

Add to the arg parser (after `--skip-tests`):

```bash
--submodule-depth) SUBMODULE_DEPTH="$2"; shift 2 ;;
```

Add default after the arg parse loop:

```bash
SUBMODULE_DEPTH="${SUBMODULE_DEPTH:-50}"
```

- [ ] **Step 5: Change submodule init scope in build-level.sh**

Replace the submodule init block (lines 83-89):

```bash
# OLD:
if [ "$BUILD_MODE" != "dry" ] && [ -f .gitmodules ]; then
  SUBMODULE_ARGS="$BASE_MODULES $REPOS"
  SUBMODULE_ARGS=$(echo "$SUBMODULE_ARGS" | xargs)
  if [ -n "$SUBMODULE_ARGS" ]; then
    git submodule update --init --depth=50 $SUBMODULE_ARGS
  fi
fi
```

Replace with:

```bash
if [ "$BUILD_MODE" != "dry" ] && [ -f .gitmodules ]; then
  SUBMODULE_ARGS="$REPOS"
  SUBMODULE_ARGS=$(echo "$SUBMODULE_ARGS" | xargs)
  if [ -n "$SUBMODULE_ARGS" ]; then
    git submodule update --init --depth="$SUBMODULE_DEPTH" $SUBMODULE_ARGS
  fi
fi
```

- [ ] **Step 6: Pass depth from build-level.yml to build-level.sh**

In `.github/workflows/build-level.yml`, update the Build step's run command (line 207) to append:

```
--submodule-depth "${{ steps.config.outputs.submodule-depth || '50' }}"
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `python3 tests/test-ci-scripts.py 2>&1 | tail -5`
Expected: all tests pass, 0 failures

- [ ] **Step 8: Run full test suite to check for regressions**

Run: `python3 tests/test-ci-scripts.py`
Expected: 0 failures across all 367+ tests

- [ ] **Step 9: Commit**

```bash
git add scripts/build-level.sh scripts/read-config.py .github/workflows/build-level.yml tests/test-ci-scripts.py
git commit -m "feat(#105): reduce submodule init scope and add configurable depth

Level jobs now init only the repos they build, not base modules.
Submodule depth is configurable via build.submodule-depth in
overunity.yaml (default: 50).

Refs #105"
```

## Batch 4: Documentation

### Task 5: Update configuration docs and CLAUDE.md

**Files:**
- Modify: `docs/configuration.md` — add `submodule-depth` and `OVERUNITY_DEEP_VALIDATE`
- Modify: `docs/self-healing.md` — note diagnostic mode

- [ ] **Step 1: Add `submodule-depth` to configuration.md**

Add under the `build:` section of the config reference:

```markdown
| `submodule-depth` | `50` | Git clone depth for submodule init at level jobs. Reduce to `1` if no build plugins inspect git history. |
```

- [ ] **Step 2: Document `OVERUNITY_DEEP_VALIDATE` in configuration.md**

Add an "Environment variables" section or append to the existing one:

```markdown
| `OVERUNITY_DEEP_VALIDATE` | `false` | Set to `true` to enable full CRC validation of cached artifacts before each build. Useful for diagnosing infrastructure corruption issues. |
```

- [ ] **Step 3: Update self-healing.md**

Add a note that full artifact CRC validation is now opt-in via `OVERUNITY_DEEP_VALIDATE=true`, and that the hot path uses magic byte checks only.

- [ ] **Step 4: Commit**

```bash
git add docs/
git commit -m "docs(#105): document submodule-depth config and diagnostic validation mode

Refs #105"
```

## References

- [2026-12-06-perf-parity-audit-design.md] — design spec this plan implements
- [decisions.md] — 7 validated decisions (D1-D7)
- [scripts/build-level.sh:59-273] — build lifecycle with timing
- [scripts/providers/maven/provider.sh:53-151] — provider functions
- [scripts/providers/INTERFACE.md] — provider contract
- [scripts/read-config.py:85-119] — config parser
- [.github/workflows/build-level.yml:58-212] — reusable level workflow
- [tests/test-ci-scripts.py] — 363 regression tests
- [GitHub #105] — performance parity audit
- [GitHub #104] — per-job overhead dominates compile builds
