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
| `provider_install_base` | — | (side effects) | Install base/parent modules |
| `provider_code_failure_patterns` | — | Grep pattern | Patterns that indicate real code failures |
| `provider_test_failure_patterns` | — | Grep pattern | Patterns that indicate test failures |
| `provider_check_base_installed` | `module_dir` `cache_path` | exit code (0 = installed) | Check if a base module's artifacts are installed in the local cache |
| `provider_check_test_ready` | `repo_dir` `cache_path` | exit code (0 = ready) | Check if compiled artifacts exist for a repo, sufficient to run tests |
| `provider_clear_resolution_cache` | — | (side effects) | Clear cached resolution failures before build |
| `provider_warm_cache_cmd` | — | Command string | Pre-download dependencies |
| `provider_publish_artifacts` | `artifact_dir` `artifact_group` | `key\|path` lines (stdout) | List publishable files with format-appropriate keys |
| `provider_publish_metadata` | `artifact_dir` `artifact_group` | `key\|path` lines (stdout) | Generate and list format-specific metadata files |

## Optional Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `provider_heal` | `classes logfile cache_path artifact_group` | Extra heal classes (stdout only) | Provider-specific self-healing. Diagnostic messages must go to stderr; only extra class names to stdout |
| `provider_parse_stats` | `logfile` | JSON string | Parse build log for provider-specific stats |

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
  "maven_time_s": 180
}
```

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
| `rust` | Rust | Cargo.toml | ~/.cargo |
| `dotnet` | C#/F# | *.csproj / *.sln | ~/.nuget/packages |
| `custom` | Any | Configurable | Configurable |

## Environment

Providers can read these env vars set by the orchestration layer:

- `OVERUNITY_ARTIFACT_GROUP` — artifact group path (e.g. `io/myorg`)
- `OVERUNITY_BASE_MODULES` — space-separated base module directories
- `OVERUNITY_CACHE_PATH` — resolved cache path

## Direct Invocation

Providers may also support direct invocation for computing build flags:

```bash
bash scripts/providers/maven/provider.sh <build_mode> [build_args]
```

This is optional — only needed for backward compatibility with existing
workflows that call the flag computation script directly.
