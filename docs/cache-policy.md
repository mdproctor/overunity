# Cache Policy

Five rules govern caching across all overunity execution contexts.
Each layer (CI, Worker artifact store, local) enforces them in its own way.

## Rules

### 1. Cache releases permanently

Maven releases are immutable by convention. Once published, a release
artifact never changes. Safe to cache forever at any layer.

### 2. Never cache SNAPSHOTs

SNAPSHOT artifacts are mutable — the same version can contain different
code. Caching them causes cross-repo contamination: repo A's CI-built
SNAPSHOT leaks into repo B's dependency cache, producing builds that
pass in CI but fail locally (or vice versa).

### 3. Never cache metadata

`maven-metadata.xml` changes on every publish. The Worker artifact
store rejects metadata on both GET and PUT (returns 404/422).
Google Maven Central handles metadata freshness as an upstream mirror.
CI-local caching (directory caching in `~/.m2/repository`) does not
apply special metadata handling.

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

| Rule | L1 (CI / reactor.yml) | L2 (Worker artifact store / R2) | L3 (Local / build-all.sh) |
|------|---|---|---|
| Releases permanent | actions/cache with POM-hash key | R2 permanent (pre-seeded via PUT) | ~/.m2 persists naturally |
| No SNAPSHOTs | warm-cache strips project artifacts | Rejected (PUT returns 422, GET returns 404) | -nsu prevents network resolution |
| Never cache metadata | N/A (directory caching) | Rejected (PUT returns 422, GET returns 404) | N/A |
| Verify after resolve | provider_validate_artifacts | Artifacts uploaded from verified .m2 | validate-cache.sh --heal |
| Strip own artifacts | warm-cache job step | N/A — only seeded upstream artifacts | Not applicable — local uses own |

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

### Rule 3: Never cache metadata — PASS

The Worker artifact store rejects `maven-metadata.xml` on both GET
(404) and PUT (422). Google Maven Central handles metadata freshness.
CI directory caching stores the entire `~/.m2/repository` including
metadata files, but Maven re-resolves them on each warm run via
`provider_warm_cache_repo`.

### Rule 4: Verify after resolve — PARTIAL

`provider_validate_artifacts` runs in build-level.sh (line 100) before
builds, catching corruption. Self-healing in run-with-progress.sh
detects `corrupt_jar` failures and repairs. However, warm-cache itself
does not validate after download — corrupt artifacts enter the cache
and are caught only at build time.

**Gap (resolved):** Finalize snapshot cache previously only saved when
`build_ok == 'true'`. Now `save-snapshot-cache.sh` implements
`should_save_snapshot()` allowing partial-success saves.

### Rule 5: Strip own artifacts — PASS (with gap)

Warm-cache strips project artifacts (line 303). Finalize merges
per-level artifacts into snapshot cache (line 1284-1290).

**Gap (resolved):** `save-snapshot-cache.sh` now compares artifact count
before/after and skips save on decrease (regression guard).
