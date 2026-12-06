# Cross-Level Dependency Auto-Detection

**Issue:** mdproctor/overunity#100
**Branch:** issue-100-auto-detect-dep-violations
**Date:** 2026-12-06

## Problem

Manual `extra-args` exclusions in pipeline.yaml (e.g. `-pl !ras-adapter`)
mask cross-level dependency violations. They go stale when modules are
removed and they hide architectural problems — a module in repo `engine`
at L3 that depends on repo `ras` at L4 should be auto-excluded from L3
rather than requiring manual configuration.

## Solution Overview

Two-phase detection:

1. **Prepare phase:** Generate a complete artifact→repo→level map by
   scanning all repos' POMs. Save to Actions cache for use by all level
   jobs (including resume runs).

2. **Build phase:** Each level job restores the map, scans its repos'
   module POMs for dependencies, and auto-excludes modules whose
   dependencies come from later-level repos or same-level repos in a
   different stack (parallel runners) — unless the dependency artifact
   is already available in the local Maven cache.

## Architecture

```
prepare job (runs once, skipped on resume)
  ├── git submodule init (all repos, --depth=1)
  ├── check-cycles.py --output-map /tmp/artifact-map.json
  │     repos from --pipeline YAML; scan_artifacts() per repo
  │     → {artifactId: {repo, level}}
  └── actions/cache save (key: artifact-map-{git-ls-tree-hash})

level job (runs per level, self-sufficient cache key)
  ├── actions/cache restore → artifact-map.json
  ├── download + merge prior-level artifacts into .m2
  └── build-level.sh
        ├── detect-cross-level-deps.py
        │     read artifact-map.json
        │     scan current repos' module POMs for dependencies
        │     for each dep matching artifact-group:
        │       if own module → skip (Maven reactor handles)
        │       if artifact already in .m2 cache → skip (available)
        │       if map says dep from later level → exclude module
        │       if map says dep from same level, different stack → exclude
        │     output: -pl !module1,!module2,...
        └── merge exclusions into BUILD_EXTRA (existing hook)
```

## Component Details

### 1. check-cycles.py — `--output-map <path>` argument

Add `--output-map <path>` to the existing script. When passed alongside
`--scan-poms` and `--pipeline`, it:

1. Derives the repo list from the pipeline YAML (`levels/stacks/repos`)
   rather than from CSV files, so the map generation mode has no CSV
   dependency.
2. Calls `build_artifact_map()` (line 157-175) to scan each repo's POMs.
3. Calls `find_repo_level()` (from heal_resume.py) per repo to annotate
   with level.
4. Writes JSON directly to `<path>` — existing diagnostic output
   (cycle analysis, build order) continues to stdout unaffected.

The `--group` argument (already present, default `io.casehub`) controls
groupId matching. It accepts both slash-form (`io/casehub`) and
dot-form (`io.casehub`), converting internally.

**Maven-specific:** artifact scanning (`scan_artifacts()`,
`build_artifact_map()`) and POM parsing are Maven concepts. This
implementation covers Maven providers only. Non-Maven consumers with
cross-repo module topologies would need provider-specific artifact
scanning via the SPI functions from issue-002 (`provider_discover_modules`,
`provider_module_graph`).

Output format:

```json
{
  "ras-core": {"repo": "ras", "level": "L4"},
  "ras-api": {"repo": "ras", "level": "L4"},
  "engine-core": {"repo": "engine", "level": "L3"},
  "platform-api": {"repo": "platform", "level": "L0"}
}
```

Reuses existing `scan_artifacts()` and `build_artifact_map()` — no new
POM parsing code in the orchestration layer.

**`main()` restructuring:** The existing `main()` requires CSVs
unconditionally — it loads `load_csv_graph()` and exits with code 2 if
none are found, before reaching the POM scan code. When `--output-map`
and `--pipeline` are both provided, `main()` enters a separate code
path that bypasses the CSV requirement entirely: parse pipeline YAML
for repo list → discover repos → scan artifacts → annotate with levels
→ write JSON map → exit. The existing CSV-based mode continues to work
unchanged.

**Write-before-check ordering:** In `--output-map` mode, the JSON map
is written to disk immediately after `build_artifact_map()` returns,
before any diagnostic checks (undeclared deps, cycles). This ensures
the map file is available even if the step exits with a non-zero code.

### 2. detect-cross-level-deps.py — rewrite

Rewrites the existing `scripts/detect-cross-level-deps.py` (204 lines).
Key changes: JSON artifact map replaces CSV, `--pipeline` removed
(levels come from the JSON map), `infer_repo_from_artifact()` and its
heuristic prefix-guessing logic are removed entirely. The script uses
only the JSON artifact map for repo resolution.

`load_artifact_map()` is rewritten: instead of CSV (`artifactId → repo`
via `csv.reader`), it parses the JSON format
(`artifactId → {repo, level}`), returning a dict that provides both
repo identity and level in a single lookup.

**Interface:**
```
python3 detect-cross-level-deps.py \
  --level L3 \
  --repos "engine" \
  --artifact-group "io/myorg" \
  --cache-path "~/.m2/repository" \
  [--artifact-map artifact-map.json]
```

No `--pipeline` argument — the JSON map already contains level
information per artifact, so repo level lookup is a map read, not
a YAML parse.

**Algorithm:**
1. Load the JSON artifact map from `--artifact-map`. If file not found,
   exit 0 (no exclusions — safe default per D7).
2. Parse `--level` to get the current level number.
3. Build a set of repos in the current stack from `--repos`.
4. For each repo in `--repos`:
   a. Discover modules from root `pom.xml` (`<modules>` element).
   b. For each module, parse its `pom.xml` for `<dependency>` entries
      matching `--artifact-group`'s groupId.
   c. For each matching dependency:
      - Look up in artifact map to get `dep_repo` and `dep_level`.
        Skip if not in map (external or unscanned artifact).
      - Skip if `dep_repo` is the current repo (own module — Maven
        reactor handles intra-repo deps).
      - Skip if the artifact directory exists in `--cache-path`
        (already available — cache-aware check per D6).
      - If `dep_level > current_level`: mark module for exclusion
        (dependency from a later level).
      - If `dep_level == current_level` AND `dep_repo` not in
        `--repos`: mark module for exclusion (same level but
        different stack — parallel runners, no artifact sharing).
5. Output: `-pl !module1,!module2,...` or empty string.
6. Log warnings to stderr: `engine/ras-adapter depends on ras (L4) —
   auto-excluded from L3`.

**No heuristic fallback.** `infer_repo_from_artifact()` is removed.
If the artifact map is unavailable, detection is disabled entirely.
A clear build failure (missing dependency) is better than silent wrong
exclusions from prefix guessing (D7).

### 3. reactor.yml — prepare job changes

Add after the existing check-cycles step. Three new steps: init all
submodules (the POM scan needs every repo checked out), generate the
artifact map, and cache it.

```yaml
- name: Init all submodules for POM scan
  if: hashFiles('.gitmodules') != ''
  run: git submodule update --init --depth=1

- name: Compute artifact map cache key
  if: hashFiles('.gitmodules') != ''
  id: map-key
  run: |
    echo "hash=$(git ls-tree HEAD | grep '^160000' | awk '{print $3, $4}' | sort | sha256sum | cut -d' ' -f1)" >> $GITHUB_OUTPUT

- name: Generate artifact map
  if: hashFiles('.gitmodules') != ''
  continue-on-error: true
  run: |
    python3 .overunity/scripts/check-cycles.py \
      --scan-poms . \
      --output-map /tmp/artifact-map.json \
      --pipeline "${{ needs.read-config.outputs.pipeline-path }}" \
      --group "${{ needs.read-config.outputs.artifact-group }}"

- name: Save artifact map to cache
  if: steps.map-key.outputs.hash != '' && hashFiles('/tmp/artifact-map.json') != ''
  uses: actions/cache/save@v4
  with:
    path: /tmp/artifact-map.json
    key: artifact-map-${{ steps.map-key.outputs.hash }}
```

**Cache key:** Each job computes the cache key from the git tree using
`git ls-tree HEAD | grep '^160000' | awk '{print $3, $4}' | sort |
sha256sum`. This reads submodule commit SHAs directly from the tree
object, independent of submodule initialization state. Unlike
`git submodule status` (which prefixes ` `, `-`, or `+` depending on
init state), `git ls-tree` output is stable across all jobs.

Each job is self-sufficient — no prepare-to-level output plumbing.
On resume (prepare skipped), level jobs compute the same hash from
their own checkout and restore the cache directly.

**`continue-on-error`:** The existing check-cycles step
(reactor.yml:577) has `continue-on-error: true` because cycles produce
warnings, not build failures. The map generation step must also have
`continue-on-error` — `--scan-poms` mode returns exit code 1 for
undeclared deps or cycles, and many real-world monorepos have known
undeclared deps that build correctly via transitive resolution. The
`--output-map` write-before-check ordering ensures the map file exists
even when the step exits non-zero.

**Submodule init scope:** The prepare job currently inits only base
modules by default (line 567-568). The POM scan needs all repos. The
shallow init (`--depth=1`) is lightweight (~10s) and runs only in
prepare (skipped on resume). The existing `update-submodules.sh` step
later handles depth updates as needed.

### 4. build-level.yml — restore artifact map

Add a cache restore step before the Build step. The cache key is
computed from the git tree — each level job is self-sufficient (no
dependency on prepare job outputs, so resume runs work identically).

```yaml
- name: Compute artifact map cache key
  id: map-key
  run: |
    if [ -f .gitmodules ]; then
      echo "hash=$(git ls-tree HEAD | grep '^160000' | awk '{print $3, $4}' | sort | sha256sum | cut -d' ' -f1)" >> $GITHUB_OUTPUT
    fi

- name: Restore artifact map
  if: steps.map-key.outputs.hash != ''
  uses: actions/cache/restore@v4
  with:
    path: /tmp/artifact-map.json
    key: artifact-map-${{ steps.map-key.outputs.hash }}
  continue-on-error: true
```

Delivery mechanism: set `OVERUNITY_ARTIFACT_MAP=/tmp/artifact-map.json`
as an env var on the Build step. This follows the existing pattern
where build-level.yml sets `OVERUNITY_*` env vars (`OVERUNITY_CACHE_PATH`,
`OVERUNITY_ARTIFACT_GROUP`) and build-level.sh reads them.

### 5. build-level.sh — hook update

The existing hook at lines 185-200 already calls
`detect-cross-level-deps.py`. Updates:
- Read `OVERUNITY_ARTIFACT_MAP` env var and pass as
  `--artifact-map "$OVERUNITY_ARTIFACT_MAP"` to the script.
- Remove `--pipeline` from the call (no longer needed).
- The `|| true` already handles the case where the script is missing
  or the map is unavailable (safe default).

## Resume Behavior

On resume, the prepare job is skipped (`inputs.resume_from == ''`
condition). Level jobs compute the cache key independently from the
git tree (`git ls-tree HEAD`) and restore the artifact map from cache.
No dependency on prepare job outputs — the same checkout produces the
same hash.

If POMs changed between the original run and resume, the cached map may
be stale. This is consistent with existing resume semantics — all
prepare-job outputs use original-run data. A full re-run (not resume)
is appropriate when code changes.

If the cache is evicted (unlikely within 7 days), `continue-on-error:
true` on the restore step means detection is disabled, not the build.
The build proceeds without exclusions and may fail with a clear
dependency error.

## Test Plan

All tests in `tests/test-ci-scripts.py`. TDD — tests written before
implementation.

### Artifact map generation (check-cycles.py --output-map)

- Multi-level pipeline with known repos → correct `{artifactId: {repo, level}}` map
- Repo with multiple modules → all artifacts appear in map
- Repo with nested modules → correctly discovered
- Collision handling (same artifactId in two repos) → warning, excluded from map
- Single-repo mode (no pipeline) → empty map
- Missing/malformed pom.xml → skipped with warning

### Cross-level detection (detect-cross-level-deps.py)

- Module depending on later-level artifact → excluded
- Module depending on same-level artifact, different stack → excluded
  (parallel runners, no artifact sharing)
- Module depending on same-level artifact, same stack → not excluded
  (sequential build within stack — earlier repo's artifacts in .m2)
- Module depending on prior-level artifact → not excluded
- Module depending on own-repo artifact → not excluded (Maven reactor)
- Module depending on artifact already in cache → not excluded (D6),
  regardless of level (cache-aware check takes precedence)
- Module with no internal dependencies → not excluded
- Multiple modules excluded → comma-separated output
- No artifact map file → empty output (safe default, D7)
- Empty artifact map → empty output

### Test slice interaction

Auto-exclusions are recomputed at every level, including test-slice
levels. The behavior depends on whether the dependency is available:

- Auto-excluded module at level N, test slices at level N+K where the
  dependency was built at level N+J (J < K) → module NOT excluded at
  test level (cache-aware check passes; dependency already in .m2).
- Auto-excluded module at level N, test slices at level N+1 where the
  dependency also builds at level N+1 (parallel stack) → module
  excluded at test level too (dependency not yet in .m2). Same behavior
  as manual exclusions — module has no build/test coverage at any level.

### POM mutation scenarios

- Add a dependency on a later-level artifact → module gets excluded
- Remove the dependency → module no longer excluded
- Move a repo to a different level → exclusions update
- Remove a module from a repo → map updates, no stale entries
- Add a new repo at a new level → map includes it
- Rename an artifact → old entry gone, new entry present

## Scope Boundaries

**In scope:**
- Artifact map generation via check-cycles.py extension
- Cross-level detection script
- reactor.yml / build-level.yml wiring
- TDD test coverage

**Out of scope (follow-up issues to be filed before implementation):**
- Self-healing fallback (auto-exclude on ClassNotFoundException + retry)
  — file as a separate issue; #100 remains open until all tiers are
  addressed, or retitle #100 to cover detection only
- Dashboard reporting of auto-excluded modules
- Stale `extra-args` detection beyond existing build-level.sh:167-183
- Moving check-cycles.py POM parsing behind the provider SPI

## References

- scripts/check-cycles.py:96-175 — scan_artifacts(), build_artifact_map()
- scripts/providers/maven/heal_resume.py:76-92 — find_repo_level()
- scripts/build-level.sh:185-200 — existing detect-cross-level-deps.py hook
- scripts/build-level.sh:167-183 — existing stale module exclusion stripping
- .github/workflows/reactor.yml:526-658 — prepare job
- .github/workflows/build-level.yml:148-195 — artifact download + build step
- scripts/providers/INTERFACE.md — provider_discover_modules, provider_module_graph
- docs/specs/issue-002-generics-audit/ — SPI boundary decisions
