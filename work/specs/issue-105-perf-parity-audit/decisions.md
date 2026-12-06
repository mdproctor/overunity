## D1: Replace base module install with cache-only presence check at level jobs

**Choice:** Replace `provider_install_base` with a cache-only presence check at level jobs — verify base module artifacts are present in the cache without reading source POMs, fail fast with a clear error if missing. Never rebuild from source at level jobs.
**Alternatives:**
- Remove `provider_install_base` entirely with no check — saves time but gives opaque resolution errors on the resume path when snapshot cache is cold
- Reuse existing `provider_check_base_installed` (source-POM-based) — incompatible with D3 because the function reads `$mod/pom.xml` which doesn't exist when base module submodules aren't initialized
- Skip-if-installed guard — safer but leaves dead code and submodule init cost on the hot path
- Add `-N` flag to base install — half-measure, still two JVM cold starts per level
- Keep current behaviour (rebuild from source) — redundant on the prepare path, safety net on the resume path
**Rationale:** The prepare job builds base modules and uploads artifacts. Level jobs download them via `actions/download-artifact`. On the resume path (prepare skipped), base module artifacts come from the snapshot cache (`actions/cache/restore`). In either case, rebuilding from source is wrong — it masks upstream failures. The check mechanism must verify CACHE state directly using config-available information (`$OVERUNITY_ARTIFACT_GROUP`, `$CACHE_PATH`) — not parse source POMs. The existing `provider_check_base_installed` (`provider.sh:107-121`) reads `$mod/pom.xml` to extract GAV coordinates, creating a dependency on source code that conflicts with D3's submodule scope reduction. The new check scans `$CACHE_PATH/$ARTIFACT_GROUP/` for artifact presence without needing the source POM.
**Implementation note:** The new check should verify both POM and JAR existence for JAR-producing base modules (not just POM as the current function does). POM-only modules (`packaging: pom`) need only POM presence. This catches partial downloads where the POM survives but the JAR is truncated (R2-02).
**Trade-offs:** If the snapshot cache is stale on a resume build (eviction, key mismatch, first run after base module version bump), the build fails instead of silently rebuilding. This is the correct behaviour — it surfaces the problem instead of hiding it. The cache-only check loses per-module diagnostic precision compared to source-POM-based lookup — it can verify that SOME artifacts exist under the artifact group but cannot map them back to specific base module directory names without a naming convention or manifest.
**Sources:** build-level.sh:92-103, providers/maven/provider.sh:73-80, providers/maven/provider.sh:107-121, reactor.yml prepare job (line 530), build-level.yml snapshot cache restore (line 118-123)
**Exploration:** quick
**Status:** revised — R1: changed from "remove entirely" to "check-then-fail" (R1-01). R2: changed from source-POM-based check to cache-only check to resolve incompatibility with D3 (R2-01)

## D2: Tiered validation — remove CRC, keep magic byte checks

**Choice:** Remove `provider_validate_artifacts` (Python CRC) from the hot path. Keep `verify-artifacts.sh` (per-dependency magic byte check) and `validate-cache.sh` (manifest-aware magic byte scan). Move the Python CRC to an opt-in `--diagnostic` flag for infrastructure triage.
**Alternatives:**
- Remove all three validation passes — maximum speed but weakens Cache Policy Rule 4 and relies entirely on self-healing
- Keep all three — no regression but redundant deep validation on every build
- Keep only `validate-cache.sh` — loses per-dependency verification but simplifies to one check
**Rationale:** The three mechanisms have different cost profiles. `provider_validate_artifacts` reads every byte of every JAR via Python `zipfile.testzip()` — this is expensive and O(n) over the entire artifact path. `verify-artifacts.sh` calls `provider_verify_artifacts` which parses each repo's POM, checks declared dependencies against the cache, and validates JARs with a 4-byte magic check — moderate cost but fast. `validate-cache.sh` does a manifest-aware magic byte scan — cheap after the first run because it skips already-validated JARs. The cheap checks catch the most common failure mode (truncated downloads where ZIP header is wrong) for ~1 second of wall time, preventing a full build-fail-heal-retry cycle that wastes the entire first build attempt. Cache Policy Rule 4 ("Verify after resolve") is enforced by magic byte checks on the hot path; full CRC is available on demand.
**Trade-offs:** Deep CRC validation (catching internal CRC mismatches in otherwise valid ZIPs) moves off the hot path. These are caught by self-healing at build time. The penalty when self-healing fires is the wasted first build attempt (variable, depends on when Maven hits the corrupt JAR during resolution — could be seconds to minutes of build time) plus healing time plus retry.
**Sources:** build-level.sh:107-112, run-with-progress.sh:499-505, validate-cache.sh, verify-artifacts.sh, providers/maven/provider.sh:503-570, docs/cache-policy.md Rule 4
**Exploration:** quick
**Status:** revised — differentiated three validation mechanisms by cost profile (R1-02). CRC removed from hot path; magic byte checks retained to enforce Cache Policy Rule 4

## D3: Submodule init scope — repos only, with configurable depth

**Choice:** Init only `$REPOS` at level jobs, drop `$BASE_MODULES` from submodule init. Add `submodule-depth` as a configurable option in `overunity.yaml` (default: 50, consumers can opt into lower values).
**Alternatives:**
- Binary `--depth=1` for all — saves more but risks breaking git-history-dependent build plugins in consumer repos overunity can't control
- Keep current scope (`$BASE_MODULES $REPOS`) — redundant submodule init for modules whose source isn't needed
**Rationale:** With D1 replacing base install with a cache-only presence check (R2 revision), base module source code is not needed at level jobs — the check verifies cache state directly without reading source POMs. D3 is compatible with D1 specifically BECAUSE D1's check no longer reads `$mod/pom.xml`. (The R1 version of D1, which reused `provider_check_base_installed`, was incompatible with D3 — see R2-01.) For depth: overunity is a framework consumed by many repos. The safe default (`--depth=50`) matters, but consumers who know their repos don't use git-history-dependent plugins should be able to opt into `--depth=1` for the speedup.
**Trade-offs:** Consumers must explicitly opt into `--depth=1`; default is safe. If a consumer's repo uses `git-commit-id-plugin` or similar with `--depth=1`, it breaks — but that's their explicit choice.
**Sources:** build-level.sh:83-89
**Exploration:** quick
**Depends on:** D1 (base install replaced with cache-only check — no source POM dependency)
**Status:** revised — R1: added configurable depth option (R1-03). R2: updated dependency claim after D1↔D3 incompatibility fix (R2-01)

## D4: Keep run-with-progress.sh provider sourcing

**Choice:** Leave the provider re-source in `run-with-progress.sh` — accept the double-source.
**Alternatives:**
- Export functions from build-level.sh — creates hidden coupling for ~1ms savings
**Rationale:** `run-with-progress.sh` is designed to be callable independently. Sourcing a shell file is ~1ms. The independence is worth keeping.
**Trade-offs:** None meaningful.
**Sources:** run-with-progress.sh:140-143, build-level.sh:80
**Exploration:** quick
**Status:** captured

## D5: Keep artifact transfer mechanism (upload/download/merge) for now

**Choice:** Retain the current `actions/upload-artifact` → `actions/download-artifact` → merge cycle between level jobs. Do not replace with snapshot cache-based incremental transfer in this audit.
**Alternatives:**
- Incremental snapshot cache: each level saves to snapshot cache; subsequent levels restore instead of downloading artifacts — eliminates the upload/download/merge cycle for cache-hit cases
- Composite action consolidation: collapse build-level.yml steps into a composite action to reduce per-step Node.js overhead
**Rationale:** The artifact transfer mechanism is the largest source of per-job overhead (1-3 min per level job for download + merge + upload). However, replacing it requires rethinking the entire artifact flow — the current design provides run-scoped artifact isolation (each run's artifacts are independent, not polluted by prior runs' snapshot cache). The snapshot cache alternative trades isolation for speed and introduces a new failure mode (stale cross-run artifacts). This is a larger architectural change that belongs in the broader issue #105 audit, not in the quick-win decisions here.
**Trade-offs:** Per-job overhead remains. The four quick-win decisions (D1-D4) address intra-job redundancy but don't touch inter-job transfer. If the root cause of the 3-5x regression is primarily per-step Node.js action overhead (issue #105's hypothesis), these optimizations are necessary but not sufficient.
**Sources:** build-level.yml:149-165 (download/merge/upload), reactor.yml level jobs
**Exploration:** quick (deliberately scoped out)
**Status:** captured — surfaced as implicit decision by reviewer (R1-06)

## D6: Keep dual checkout in level jobs

**Choice:** Retain two `actions/checkout@v4` steps per level job (caller repo + overunity scripts).
**Alternatives:**
- Cache overunity checkout across jobs — eliminates one Node.js action start but adds cache management complexity
- Embed overunity scripts in consumer repo — eliminates checkout entirely but defeats the purpose of a reusable build framework
- Git sparse-checkout for overunity (scripts only) — marginally faster but same Node.js action overhead
**Rationale:** The overunity checkout is a small repo (~100 files). Git clone + checkout is <5 seconds. The dual checkout is a GitHub Actions constraint — reusable workflows need their own scripts, and those scripts live in the overunity repo. Eliminating this requires either embedding scripts (breaks reusability) or caching (adds complexity for <5s savings).
**Trade-offs:** Two Node.js action starts per level job (~2-3s each). Not material for the performance audit targeting minutes of overhead.
**Sources:** build-level.yml:92-96
**Exploration:** quick (deliberately scoped out)
**Status:** captured — surfaced as implicit decision by reviewer (R1-08)

## D7: Validation responsibility — defense-in-depth with assigned ownership

**Choice:** Artifact integrity follows defense-in-depth: producer validates before upload, consumer validates via magic byte checks after download, self-healing catches what gets through at build time.
**Alternatives:**
- Producer-only: validate before upload, trust downstream — single point of enforcement but no protection against download corruption
- Consumer-only: validate after download — no protection against corrupt uploads
- Self-healing only: catch at build time — no pre-flight validation, wastes first build attempt
**Rationale:** Each layer catches a different failure mode. Producer validation (prepare job, `provider_validate_artifacts` + explicit validation step in reactor.yml:678-692) catches build-time corruption before upload. Consumer magic byte checks (`verify-artifacts.sh`, `validate-cache.sh`) catch download truncation. Self-healing catches internal corruption that passes magic byte checks. With D2's revision, the hot path retains the cheap checks; expensive CRC moves to diagnostic mode.
**Trade-offs:** Defense-in-depth adds ~1-2 seconds of pre-flight validation per level job (magic byte checks). This is negligible compared to build time.
**Sources:** docs/cache-policy.md Rule 4, reactor.yml prepare validation, verify-artifacts.sh, validate-cache.sh, run-with-progress.sh self-healing
**Exploration:** quick
**Status:** captured — surfaced as implicit decision by reviewer (R1-07)
