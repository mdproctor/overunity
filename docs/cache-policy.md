# Cache Policy

Five rules govern caching across all overunity execution contexts.
Each layer (CI, org proxy, local) enforces them in its own way.

## Rules

### 1. Cache releases permanently

Maven releases are immutable by convention. Once published, a release
artifact never changes. Safe to cache forever at any layer.

### 2. Never cache SNAPSHOTs

SNAPSHOT artifacts are mutable — the same version can contain different
code. Caching them causes cross-repo contamination: repo A's CI-built
SNAPSHOT leaks into repo B's dependency cache, producing builds that
pass in CI but fail locally (or vice versa).

### 3. Never cache metadata files

`maven-metadata.xml` changes on every publish. Caching it means Maven
doesn't discover new versions. Always resolve metadata from upstream.

### 4. Verify after resolve

Corrupt downloads are the #1 CDN failure mode. After resolving
artifacts, verify integrity (ZIP header check for JARs). Corrupt
artifacts must be removed and re-downloaded.

### 5. Strip own artifacts from dependency cache

Project-built SNAPSHOT JARs must not be stored in the third-party
dependency cache. The dependency cache should contain only upstream
releases. Project artifacts belong in the snapshot cache (a separate
cache with its own lifecycle).

## Enforcement per layer

| Rule | L1 (CI / reactor.yml) | L2 (Org proxy / R2) | L3 (Local / build-all.sh) |
|------|---|---|---|
| Releases permanent | actions/cache with POM-hash key | R2 stores permanently | ~/.m2 persists naturally |
| No SNAPSHOTs | warm-cache strips project artifacts | Passthrough — no R2 store | -nsu prevents network resolution |
| No metadata | N/A (directory caching) | Passthrough — no R2 store | N/A |
| Verify after resolve | provider_validate_artifacts | Worker validates upstream response | validate-cache.sh --heal |
| Strip own artifacts | warm-cache job step | Cache rules prevent entry | Not applicable — local uses own |

## L1 Audit Findings

Audit of reactor.yml (warm-cache job lines 213-329, finalize lines
1276-1314) against the five rules. Two gaps identified — both addressed
by Task 2 (save-snapshot-cache.sh).

### Rule 1: Cache releases permanently — PASS

Dependency cache key `deps-{os}-{project-key}-{pom-hash}` persists
across runs. Releases in `~/.m2/repository` are restored on cache hit,
never evicted until POMs change.

### Rule 2: Never cache SNAPSHOTs — PASS

"Strip project artifacts from cache" step (line 303) removes the
project's artifact group from the dependency cache before saving.
Third-party SNAPSHOTs are not expected (all dependencies are releases).

### Rule 3: Never cache metadata files — N/A

Directory caching stores entire `~/.m2/repository`. Metadata files are
cached but Maven re-resolves them on each warm run. Not a problem in
practice because the warm-cache job runs `provider_warm_cache_repo`
which forces fresh resolution.

### Rule 4: Verify after resolve — PARTIAL

`provider_validate_artifacts` runs in build-level.sh (line 100) before
builds, catching corruption. Self-healing in run-with-progress.sh
detects `corrupt_jar` failures and repairs. However, warm-cache itself
does not validate after download — corrupt artifacts enter the cache
and are caught only at build time.

**Gap: Partial-save.** Finalize snapshot cache (line 1309) only saves
when `build_ok == 'true'`. If 7/8 levels succeed, their artifacts are
lost. Fix: save-snapshot-cache.sh with `should_save_snapshot()` allowing
partial-success saves. (Task 2)

### Rule 5: Strip own artifacts — PASS (with gap)

Warm-cache strips project artifacts (line 303). Finalize merges
per-level artifacts into snapshot cache (line 1284-1290).

**Gap: Regression guard.** Artifact count is computed (line 1292) but
never compared against a baseline. A save could overwrite a richer
cache with fewer artifacts. Fix: save-snapshot-cache.sh compares
before/after counts and skips save on decrease. (Task 2)
