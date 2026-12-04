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

### 3. Short-TTL metadata caching only

`maven-metadata.xml` changes on every publish. Long-lived caching means
Maven doesn't discover new versions. The Maven mirror caches metadata
for 5 minutes (`max-age=300`) — a compromise between freshness and
rate-limit protection. CI-local caching (directory caching in
`~/.m2/repository`) does not apply special metadata handling.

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

| Rule | L1 (CI / reactor.yml) | L2 (Maven mirror / R2) | L3 (Local / build-all.sh) |
|------|---|---|---|
| Releases permanent | actions/cache with POM-hash key | Edge cache 7d, R2 permanent (if enabled) | ~/.m2 persists naturally |
| No SNAPSHOTs | warm-cache strips project artifacts | Passthrough — never cached (x-cache: PASS) | -nsu prevents network resolution |
| Short-TTL metadata | N/A (directory caching) | maven-metadata.xml cached 5 minutes | N/A |
| Verify after resolve | provider_validate_artifacts | Worker proxies upstream response code | validate-cache.sh --heal |
| Strip own artifacts | warm-cache job step | N/A — mirror caches upstream Central only | Not applicable — local uses own |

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

### Rule 3: Short-TTL metadata caching — PASS

The Maven mirror caches `maven-metadata.xml` for 5 minutes. CI
directory caching stores the entire `~/.m2/repository` including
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
