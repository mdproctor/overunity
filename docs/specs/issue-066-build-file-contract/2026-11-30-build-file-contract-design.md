# Build File Contract Design

**Issue:** #66 — Design build_file contract for proper consumer integration
**Date:** 2026-11-30
**Status:** Draft

## Problem

The build file mechanism has three entangled problems:

1. **Maven-specific naming** in consumer-facing config: `pom:` in
   pipeline.yaml, `maven_extra:` in pipeline.yaml, `pom:` in
   overunity.yaml overrides. These are part of the consumer contract
   that must be provider-agnostic.

2. **Silent provider non-compliance.** `provider_build_cmd(repo,
   build_file)` takes a build file argument, but 4 of 6 providers
   ignore it (npm, gradle, rust, dotnet-partially). Build-file
   overrides from pipeline.yaml or overunity.yaml silently do nothing
   for these providers.

3. **Warm-cache is broken for non-Maven providers.** Maven-specific
   flags (`-f`, `--batch-mode`, `-ntp`) are hardcoded in reactor.yml.
   Additionally, Maven's multi-line `provider_warm_cache_cmd` output
   is silently truncated to its first line by GitHub Actions'
   `echo "key=value"` format.

## Constraint

Consumers must be able to install and upgrade overunity without
reconfiguring. The consumer contract (overunity.yaml + pipeline.yaml
schemas + workflow dispatch inputs) is the stable surface. Overunity
internals can change freely on reinstall.

## Consumer Contract Changes

| Location | Old | New |
|----------|-----|-----|
| `pipeline.yaml` level key | `pom:` | `build-file:` |
| `pipeline.yaml` level key | `maven_extra:` | `extra-args:` |
| `overunity.yaml` overrides | `pom:` | `build-file:` |

Hard break — no backward compatibility shim. Pre-release with one
consumer (casehub-all), same author.

### Consumer contract surface (stable)

- `overunity.yaml` — all keys in docs/configuration.md
- `pipeline.yaml` — level structure, `build-file:`, `extra-args:`,
  `stacks`, `test_slices`, `names`, `timeout`
- Workflow dispatch inputs — `build_mode`, `build_args`, `resume_from`,
  `submodule_update`, `submodule_list`, `if_running`, `source_run_id`
- Reusable workflow path — `.github/workflows/reactor.yml`

### Not consumer contract (can change freely)

- Internal script args, env vars, matrix key names
- Provider function signatures
- Artifact naming patterns

## Provider Interface Changes

### Enforced build_file argument

`provider_build_cmd(repo, build_file)` and `provider_test_cmd(repo,
build_file)` — `build_file` is a REQUIRED argument. Every provider
MUST use it in the returned command string. This is the enforcement
mechanism for build-file overrides to work across all providers.

The orchestration layer resolves WHICH file (applying overrides from
pipeline.yaml and overunity.yaml). The provider knows HOW to pass it
to its build tool.

### Provider updates

| Provider | `provider_build_cmd` | `provider_test_cmd` |
|----------|---------------------|---------------------|
| maven | `mvn install -fae -T 1C -f $build_file` | `mvn test -fae -T 1C -f $build_file` |
| npm | `npm run build --prefix $(dirname "$build_file")` | `npm test --prefix $(dirname "$build_file")` |
| gradle | `gradle -b $build_file build` | `gradle -b $build_file test` |
| rust | `cargo build --manifest-path $build_file` | `cargo test --manifest-path $build_file` |
| dotnet | `dotnet build $build_file` | `dotnet test $build_file` |
| custom | `${cmd//\{build_file\}/$build_file}` | `${cmd//\{build_file\}/$build_file}` |

The custom provider adds a `{build_file}` placeholder to its template,
alongside the existing `{repo}` placeholder.

### Two-phase warm-cache

Replace `provider_warm_cache_cmd()` (no args, multi-line output) with:

```
provider_warm_cache_init()              → one-time global setup
provider_warm_cache_repo(repo, bf)      → per-repo warm command
```

**`provider_warm_cache_init()`** — Called once before the per-repo loop.
Returns a single command string (or empty). Maven uses this for surefire
version detection and global dependency resolution. Most providers
return empty.

**`provider_warm_cache_repo(repo, build_file)`** — Called per repo.
Returns a single command string with all tool-specific flags. The
orchestration runs it. No Maven flags leak into reactor.yml.

Both functions return single-line commands, avoiding the multi-line
truncation problem with GitHub Actions outputs.

#### Warm-cache implementations

| Provider | `warm_cache_init` | `warm_cache_repo` |
|----------|-------------------|-------------------|
| maven | `mvn dependency:go-offline ...` + surefire pre-resolve | `mvn dependency:go-offline -f $bf --batch-mode -ntp -q` |
| npm | (empty) | `npm ci --prefix $(dirname "$bf")` |
| gradle | (empty) | `gradle -b $bf dependencies --quiet` |
| rust | (empty) | `cargo fetch --manifest-path $bf` |
| dotnet | (empty) | `dotnet restore $bf` |
| custom | (empty) | `${OVERUNITY_CUSTOM_WARM_CACHE_CMD}` or empty |

### Updated INTERFACE.md

The required functions table adds `provider_warm_cache_init` and
`provider_warm_cache_repo`, removes `provider_warm_cache_cmd`. The
docs note that `build_file` is a full path (not just a filename) and
MUST appear in the returned command string.

### Dotnet wildcard edge case

dotnet's `provider_build_file()` currently returns `*.csproj` (a glob).
This works for cache keys (`hashFiles('**/*.csproj')`) but fails as a
literal path in `BF="$repo/*.csproj"`. Resolution: dotnet provider
switches to returning the conventional filename pattern. When no
specific file is passed via override, it scans for the `.csproj` file
in the repo directory at build time. The provider handles the
resolution internally — the orchestration always passes
`$repo/<provider_build_file output>` or the override path.

## Orchestration Changes

### build-level.sh

| Old | New |
|-----|-----|
| `--pom-overrides` arg | `--build-file-overrides` |
| `POM_OVERRIDES` var | `BUILD_FILE_OVERRIDES` |
| `MVN_COMMON` export | `BUILD_FLAGS` |
| `MAVEN_ARGS` export | `BUILD_ARGS` |

The build file resolution flow is unchanged:

```bash
BUILD_FILE="$(provider_build_file)"
for repo in $REPOS; do
  BF="$repo/$BUILD_FILE"
  # Apply per-repo override if present
  OVERRIDE=$(echo "$BUILD_FILE_OVERRIDES" | python3 -c "..." 2>/dev/null)
  if [ -n "$OVERRIDE" ]; then BF="$OVERRIDE"; fi
  # Provider uses resolved path
  BUILD_CMD=$(provider_build_cmd "$repo" "$BF")
done
```

### compute-matrices.py

| Old | New |
|-----|-----|
| `level.get('pom', {})` | `level.get('build-file', {})` |
| `entry['pom_overrides']` | `entry['build_file_overrides']` |
| `entry['maven_extra']` | `entry['extra_args']` |
| `repos[0] + '/pom.xml'` fallback | Use `--build-file` arg or provider default |

`compute-matrices.py` gains a `--build-file` argument (the provider's
default build file name, resolved by reactor.yml from
`provider_build_file`). This replaces the hardcoded `pom.xml` fallback
in test-slice generation.

### reactor.yml

**Warm-cache job:** Replace inline Maven-specific code (lines 264-275)
with:

```yaml
- name: Warm cache
  run: |
    source .overunity/scripts/providers/$PROVIDER/provider.sh
    INIT_CMD=$(provider_warm_cache_init)
    if [ -n "$INIT_CMD" ]; then eval "$INIT_CMD"; fi
    BUILD_FILE=$(provider_build_file)
    for repo in $REPOS; do
      BF="$repo/$BUILD_FILE"
      WARM_CMD=$(provider_warm_cache_repo "$repo" "$BF")
      if [ -n "$WARM_CMD" ]; then
        ( eval "$WARM_CMD"; echo "  ✓ $repo" ) &
      fi
    done
    wait
```

**All level build steps:** `--pom-overrides` → `--build-file-overrides`
in every build-level.sh invocation (L1-L7).

**Matrix references:** `matrix.maven_extra` → `matrix.extra_args`,
`matrix.pom_overrides` → `matrix.build_file_overrides`.

**Config job base build:** Replace `BUILD_FILE=$(provider_build_file)`
+ Maven-specific warm with the same two-phase pattern.

## Documentation Changes

| File | Changes |
|------|---------|
| `providers/INTERFACE.md` | Updated function table, enforcement note, new warm-cache functions |
| `docs/configuration.md` | `pom:` → `build-file:` in overrides section |
| `docs/pipeline-format.md` | `pom:` → `build-file:`, `maven_extra:` → `extra-args:` |
| `docs/self-healing.md` | No changes (provider-internal) |
| `docs/providers.md` | Note build_file enforcement |

## Test Changes

| File | Changes |
|------|---------|
| `tests/fixtures/sample-pipeline.yaml` | `pom:` → `build-file:`, `maven_extra:` → `extra-args:` |
| `tests/test-ci-scripts.py` | Update refs to `pom_overrides`, `maven_extra`; add provider compliance test |

**New test: provider compliance.** For each provider, call
`provider_build_cmd("repo", "repo/custom-build-file")` and verify
the output contains `custom-build-file`. This catches providers that
ignore the build_file argument.

## casehub-all Migration

One-pass update (separate commit):

| File | Changes |
|------|---------|
| `docs/pipeline.yaml` | `pom:` → `build-file:`, `maven_extra:` → `extra-args:` |
| `overunity.yaml` | Update any `pom:` override keys if present |

No other consumer changes — the workflow call, dispatch inputs, and
config structure are unchanged.

## References

- build-level.sh — build lifecycle, build file resolution (lines 140-164)
- reactor.yml — warm-cache (lines 230-275), config job (lines 460-548),
  level build steps (lines 654-1152)
- compute-matrices.py — matrix generation, pom_overrides (lines 155-193,
  248-281)
- providers/INTERFACE.md — provider function contract
- providers/maven/provider.sh — reference implementation
- providers/npm/provider.sh — build_file not used (line 4-6)
- providers/gradle/provider.sh — build_file not used (line 4-5)
- providers/rust/provider.sh — build_file not used (line 3-4)
- docs/configuration.md — consumer config reference
- casehub-all docs/pipeline.yaml — first consumer, pom override (line 88)
- #6 — Maven fallback removal (predecessor issue)
