# Performance parity audit: build-level.sh setup overhead

**Issue:** #105
**Branch:** issue-105-perf-parity-audit
**Date:** 2026-12-06

## Problem

Overunity level jobs have a 3-5x per-job overhead regression compared to
mvn-all. L5 drafthouse: mvn-all = 3 min total, overunity = 16 min total.

Step-level timing from run 47665633290 proved the overhead is NOT in
GitHub Actions workflow steps (22s total) — it is inside `build-level.sh`,
which appears as a single "Build" step to GitHub.

```
L5 drafthouse: setup=802s build=123s artifact=1s total=926s
```

The build itself (123s) matches mvn-all (103s). The entire regression is
802 seconds of setup — 10-13 min consistently across every level job.

## Root cause

`build-level.sh` rebuilds base modules from source at every level job.
For casehub-all, this means two JVM cold starts running
`mvn install -f parent/pom.xml` and `mvn install -f platform/pom.xml`
(without `-N`) at every level, even though the prepare job already built
them and uploaded their artifacts.

Additionally, three separate JAR validation passes run before every build:
1. `provider_validate_artifacts` — Python `zipfile.testzip()` CRC on every JAR
2. `verify-artifacts.sh` → `provider_verify_artifacts` — per-dependency check
3. `validate-cache.sh --heal` — walks entire `.m2/repository` with `xxd`

The base module install is the dominant cost (~500-600s). Validation adds
~100-200s. Submodule init for base modules adds ~30-60s.

## Changes

### 1. Replace base module install with cache-only presence check (D1)

**Current:** `provider_install_base` runs `mvn install` for each base module
at every level job.

**New:** Replace with a cache-only presence check. Level jobs verify that
base module artifacts exist in `$CACHE_PATH/$ARTIFACT_GROUP/` without
reading source POMs or running Maven. Fail fast with a clear error if
missing.

The check mechanism must NOT parse source POMs — it uses only
config-available information (`$OVERUNITY_ARTIFACT_GROUP`, `$CACHE_PATH`).
The existing `provider_check_base_installed` reads `$mod/pom.xml` to
extract GAV coordinates, which requires the base module submodule to be
initialized. This conflicts with change 3 (submodule scope reduction).

The prepare job retains `provider_install_base` — that is where base
modules are built and uploaded. Only level jobs change.

The new check:
- Scans `$CACHE_PATH/$ARTIFACT_GROUP/` for artifact directory presence
- Verifies both POM and JAR existence for JAR-producing base modules
- POM-only modules (`packaging: pom`) need only POM presence
- Catches partial downloads where the POM survives but the JAR is truncated

**Files:**
- `scripts/build-level.sh` — replace `provider_install_base` call with
  cache presence check
- `scripts/providers/maven/provider.sh` — add new
  `provider_check_base_cached` function (cache-only, no source POM dependency)
- `scripts/providers/INTERFACE.md` — document the new function contract

### 2. Remove Python CRC validation from hot path (D2)

**Current:** Three validation passes before every build.

**New:** Remove `provider_validate_artifacts` (Python CRC) from the hot
path. Keep `verify-artifacts.sh` (per-dependency magic byte check) and
`validate-cache.sh` (manifest-aware magic byte scan) — these are cheap
(~1s) and catch the most common failure mode (truncated downloads).

Move the Python CRC to an opt-in `OVERUNITY_DEEP_VALIDATE=true` env var
for active infrastructure triage.

Defense-in-depth layers:
1. Producer validates before upload (prepare job)
2. Consumer validates via magic byte checks after download (level jobs)
3. Self-healing catches what gets through at build time

**Files:**
- `scripts/build-level.sh` — guard `provider_validate_artifacts` behind
  `OVERUNITY_DEEP_VALIDATE`
- No changes to `verify-artifacts.sh` or `validate-cache.sh` — they stay

### 3. Submodule init scope: repos only (D3)

**Current:** `git submodule update --init --depth=50 $BASE_MODULES $REPOS`

**New:** `git submodule update --init --depth=$DEPTH $REPOS`

Drop `$BASE_MODULES` from the submodule init at level jobs. With change 1
using a cache-only presence check, base module source code is not needed.

Add `submodule-depth` as a configurable option in `overunity.yaml`
(default: 50). Consumers who know their repos don't use
git-history-dependent plugins can opt into `--depth=1`.

**Files:**
- `scripts/build-level.sh` — change `SUBMODULE_ARGS` to `$REPOS` only
- `scripts/read-config.py` — add `submodule-depth` config key
- `scripts/build-level.sh` — read depth from config, default 50

### 4. Scoped-out items (D5, D6)

The following are explicitly NOT in scope for this change:

- **Artifact transfer mechanism** (upload/download/merge cycle between
  level jobs) — larger architectural change. The current mechanism works
  and adds 1-3 min per level, but replacing it requires rethinking
  artifact isolation between runs.
- **Dual checkout** (caller repo + overunity scripts) — <5s, not material.

## Expected impact

Setup drops from ~800s to:
- Submodule init for level repos only: ~10-30s
- Cache presence check: ~1-2s
- Magic byte validation: ~1s
- Resolution cache clear: ~1s
- Snapshot purge: ~1s

**Estimated setup: ~15-35s** (down from ~800s)

**Estimated L5 drafthouse total: ~125-160s** (down from 926s, matching
mvn-all's ~180s)

**Estimated end-to-end pipeline improvement:** Each level in the sequential
chain (L1→...→L7) saves ~12 min of setup. Critical path improvement is
proportional to the number of sequential levels.

## Testing

1. Run existing test suite: `python3 tests/test-ci-scripts.py`
2. Trigger a compile build on casehub-all via overunity-ci workflow
3. Compare timing output: `::notice::[$LEVEL] timing: setup=Xs build=Ys`
4. Verify setup < 60s across all level jobs
5. Verify build times match baseline (~20-233s depending on level)
6. Test resume path: trigger a build with `resume_from=L3`, verify base
   module presence check catches missing artifacts correctly

## References

- build-level.sh:59-273 — build lifecycle with timing instrumentation
- providers/maven/provider.sh:53-151 — provider functions
- run-with-progress.sh:391-469 — self-healing infrastructure
- verify-artifacts.sh — per-dependency artifact verification
- validate-cache.sh — manifest-aware cache integrity scan
- reactor.yml:527-693 — prepare job, level job definitions
- build-level.yml:58-212 — reusable workflow for level jobs
- casehub-all .github/actions/build-level/action.yml — mvn-all composite action (baseline)
- GitHub issue #104 — per-job overhead dominates compile builds
- GitHub issue #105 — performance parity audit
