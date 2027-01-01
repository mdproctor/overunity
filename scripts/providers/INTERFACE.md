# Build Provider Interface

Each provider is a folder under `providers/` containing a `provider.sh` that
exports shell functions. The orchestration layer sources the provider:

```bash
source "scripts/providers/${OVERUNITY_BUILD_PROVIDER}/provider.sh"
```

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `provider_build_cmd` | `repo [build-file]` | Command string | Build command for a repo |
| `provider_test_cmd` | `repo [build-file]` | Command string | Test command for a repo |
| `provider_skip_tests_flag` | — | Flag string | Flag to skip tests |
| `provider_build_file` | — | Filename | Default build file (pom.xml, package.json, Cargo.toml) |
| `provider_cache_paths` | — | Path string | Paths to cache between runs |
| `provider_cache_key_files` | — | File list | Files that determine cache key |
| `provider_artifact_paths` | — | Path string | Paths to upload between levels |
| `provider_artifact_extensions` | — | Extension list | File extensions to track (e.g. `.jar .pom`) |
| `provider_validate_artifacts` | `path` | (side effects) | Validate build outputs, delete corrupt ones |
| `provider_snapshot_before` | — | (side effects) | Record baseline before build for diff-based artifact collection |
| `provider_collect_artifacts` | `staging_dir repos` | (side effects) | Collect build output into staging dir for upload |
| `provider_restore_artifacts` | `artifact_dir` | (side effects) | Merge downloaded artifacts into the provider's cache |
| `provider_install_base` | — | (side effects) | Install base/parent modules |
| `provider_code_failure_patterns` | — | Grep pattern | Patterns that indicate real code failures |
| `provider_test_failure_patterns` | — | Grep pattern | Patterns that indicate test failures |
| `provider_check_base_installed` | `module_dir` `cache_path` | exit code (0 = installed) | Check if a base module's artifacts are installed in the local cache |
| `provider_check_base_cached` | `cache_path` `artifact_group` | exit code (0 = cached) | Verify base module artifacts exist in the local cache without reading source POMs |
| `provider_check_test_ready` | `repo_dir` `cache_path` | exit code (0 = ready) | Check if compiled artifacts exist for a repo, sufficient to run tests |
| `provider_clear_resolution_cache` | — | (side effects) | Clear cached resolution failures before build |
| `provider_warm_cache_init` | — | Command string | One-time global warm-cache setup (called once before per-repo loop) |
| `provider_warm_cache_repo` | `repo` `build_file` | Command string | Per-repo warm-cache command with tool-specific flags |
| `provider_publish_artifacts` | `artifact_dir` `artifact_group` | `key\|path` lines (stdout) | List publishable files with format-appropriate keys |
| `provider_publish_metadata` | `artifact_dir` `artifact_group` | `key\|path` lines (stdout) | Generate and list format-specific metadata files |

### Build file argument contract

`build_file` is a full path (e.g. `repo/pom.xml`, not just `pom.xml`).
It is resolved by the orchestration layer — the provider receives either
the default path (`$repo/<provider_build_file output>`) or an override
from the consumer's pipeline.yaml or overunity.yaml.

**Providers MUST include `build_file` in the returned command string.**
Build-file overrides depend on this. A provider that ignores the
argument breaks the override mechanism for its consumers.

## Setup Lifecycle Hooks

These hooks let the orchestration layer query provider requirements
instead of hardcoding provider names in `if:` conditions and `case`
switches.

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `provider_needs_jdk` | — | exit 0=yes, 1=no | Does this provider need a JDK? |
| `provider_needs_node` | — | exit 0=yes, 1=no | Does this provider need Node.js? |
| `provider_setup_toolchain` | — | Command string (stdout) | Toolchain setup commands (e.g. `corepack enable`). Empty = no-op. |
| `provider_configure_settings` | `[settings_path]` | (side effects) | Create/configure build tool settings (e.g. Maven settings.xml). Reads `MAVEN_MIRROR_URL`, `MAVEN_PROXY_URL` from env. |
| `provider_cache_key_pattern` | — | Glob pattern (stdout) | File pattern for cache key hash (e.g. `**/*.xml`) |
| `provider_accepts_build_flags` | — | exit 0=yes, 1=no | Should orchestration pass build-flags to this provider? |
| `provider_purge_stale` | `artifact_path repos...` | (side effects) | Remove stale artifacts for listed repos before build |
| `provider_warm_dependencies` | `repos pipeline_path` | (side effects) | Warm dependency caches for repos (e.g. npm install for Quinoa repos) |
| `provider_module_exists` | `module_dir` | exit 0=yes, 1=no | Does a module exist at this path? Checks for provider-specific build file (pom.xml, package.json, Cargo.toml, etc.) |
| `provider_test_setup` | `repo` | Command string (stdout) | Pre-test workspace setup. pnpm runs `npm ci` to install deps. Maven no-ops (deps from ~/.m2). Empty output = skip. |
| `provider_apply_slice_excludes` | `current_flags excludes` | Updated flags (stdout) | Apply exclude list to slice flags. Maven no-ops (already exclusive via -pl). pnpm appends `--filter "!"`. Excludes are pipe-separated. |

### Exit code convention

Functions that declare a capability (`provider_needs_jdk`,
`provider_needs_node`, `provider_accepts_build_flags`) use shell exit
codes: 0 = yes/true, 1 = no/false. This follows the Unix convention
where 0 is success (the capability is present).

```bash
# Usage in workflow YAML (via a Resolve provider step):
if provider_needs_jdk; then echo "needs_jdk=true"; else echo "needs_jdk=false"; fi
```

## Optional Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `provider_healing_rules` | — | Rule lines (stdout) | Provider-specific healing rules. Each line: `class<TAB>pattern<TAB>remedy<TAB>description`. Empty pattern = class-reactive (contributes remedy when class activated by universal rules). Empty remedy = detect-only. Remedy functions must be defined in the same provider.sh with signature `(logfile cache_path artifact_group)`. |
| `provider_parse_stats` | `logfile` | JSON string | Parse build log for provider-specific stats |
| `provider_discover_modules` | `repo_dir` | Module dirs (stdout, one per line) | List module directories from the repo's root build file |
| `provider_module_graph` | `repo_dir group_id` | `dir\tdep1,dep2` lines (stdout) | Intra-project dependency graph using directory names |
| `provider_generate_slice_file` | `artifact_id name modules_file repo_dir group_id` | Build file content (stdout) | Generate an aggregator build file for a test slice |
| `provider_test_slice_flags` | `modules` | Flag string | Flags to select a subset of modules for test-only execution. Differs from `provider_slice_flags`: for compile levels `-am` is needed to include ancestors; for test levels all JARs are pre-installed so `-am` is omitted to avoid re-running ancestor tests. If not implemented, `provider_slice_flags` is used as fallback. |
| `provider_verify_artifacts` | `repo cache_path artifact_group` | `VERIFIED\|MISSING\|CORRUPT name` lines | Verify prior-level artifacts. Exit 0=ok, 1=corrupt, 2=missing |
| `provider_rerun_failed_tests_cmd` | `repo build_file failed_tests_file` | Command string | Build a command to rerun only the tests listed in `failed_tests_file` (one test identifier per line). Precision requirements: Maven uses Surefire `Class#method` format, npm regex-escapes test names for `--testNamePattern`, Gradle uses per-test `--tests` flags, Rust uses `--exact`, dotnet uses `FullyQualifiedName=` exact match. |

`provider_parse_stats` returns a JSON object with any of these fields:

```json
{
  "tests_run": 150,
  "tests_failed": 2,
  "tests_skipped": 5,
  "tests_flaky": 1,
  "modules": 12,
  "compilation_warnings": 3,
  "test_errors": [{"test": "FooTest.bar", "error": "AssertionError"}],
  "slowest_tests": [{"test": "FooTest", "seconds": 12.3}],
  "slowest_modules": [{"name": "core", "seconds": 45.2}],
  "failed_modules": ["api"],
  "maven_time_s": 180,
  "test_results": [
    {"test_name": "com.example.FooTest.testBar", "test_class": "com.example.FooTest",
     "status": "passed", "duration_ms": 1234},
    {"test_name": "com.example.FooTest.testBaz", "test_class": "com.example.FooTest",
     "status": "failed", "duration_ms": 567,
     "failure_message": "AssertionError: expected 3 but was 4"}
  ]
}
```

`test_results` is optional. Each element has: `test_name` (string, required),
`test_class` (string or null), `status` (`passed`|`failed`|`skipped`|`flaky`),
`duration_ms` (integer or null), `failure_message` (string or null, max 500
chars). Capped at 500 results per invocation — keep all failures, fill with
passed tests sorted by duration descending.

If not implemented, the orchestration layer falls back to a universal log
parser that extracts `[FAILURE_CLASS]`, `[HEAL_RESULT]`, `[TIMING_BREAKDOWN]`,
and `[LOC]` markers (emitted by `run-with-progress.sh` for all providers).

## Adding a New Provider

1. Create `providers/<name>/provider.sh`
2. Implement all functions from the table above
3. Users select it with `build.provider: <name>` in `overunity.yaml`

## Available Providers

| Provider | Language | Build file | Cache path |
|----------|----------|-----------|------------|
| `maven` | Java | pom.xml | ~/.m2/repository |
| `gradle` | Java/Kotlin | build.gradle | ~/.gradle/caches |
| `npm` | TypeScript/JS | package.json | ~/.npm |
| `pnpm` | TypeScript/JS (pnpm workspaces) | package.json | ~/.local/share/pnpm/store |
| `rust` | Rust | Cargo.toml | ~/.cargo |
| `dotnet` | C#/F# | *.csproj / *.sln | ~/.nuget/packages |
| `custom` | Any | Configurable | Configurable |

## Environment

Providers can read these env vars set by the orchestration layer:

- `OVERUNITY_ARTIFACT_GROUP` — artifact group path (e.g. `io/myorg`)
- `OVERUNITY_BASE_MODULES` — space-separated base module directories
- `OVERUNITY_CACHE_PATH` — resolved cache path
- `OVERUNITY_BUILD_MODE` — `compile` for build levels, `test` for test-only levels (`mode: test`). Never `full` — that is a pipeline-level concept controlling which levels run, not what individual build scripts do. Build scripts inside compile levels always see `compile` regardless of the pipeline's `build_mode` input.

## Direct Invocation

Providers may also support direct invocation for computing build flags:

```bash
bash scripts/providers/maven/provider.sh <build_mode> [build_args]
```

This is optional — only needed for backward compatibility with existing
workflows that call the flag computation script directly.
