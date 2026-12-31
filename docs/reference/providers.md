# Build Providers

A build provider tells overunity how to compile, test, and cache
artifacts for a specific build tool. Each provider is a folder under
`scripts/providers/` containing a `provider.sh` with shell functions.

## How It Works

The orchestration layer sources the provider at the start of each job:

```bash
source ".overunity/scripts/providers/${BUILD_PROVIDER}/provider.sh"
```

The build logic for each level job is in `scripts/build-level.sh`, which
sources the provider, calls its functions for setup/build/validate, and
delegates to `run-with-progress.sh` for self-healing wrapping.

## Provider Interface

Every provider must implement these 20 functions:

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `provider_build_cmd` | `repo` `build_file` | Command string | Build command for one repo (must use build_file) |
| `provider_test_cmd` | `repo` `build_file` | Command string | Test command for one repo (must use build_file) |
| `provider_skip_tests_flag` | — | Flag string | Flag to skip tests (e.g. `-DskipTests`) |
| `provider_build_file` | — | Filename | Default build file name |
| `provider_cache_paths` | — | Path(s) | Directories to cache between runs |
| `provider_cache_key_files` | — | File list | Files that determine cache freshness |
| `provider_artifact_paths` | — | Path(s) | Directories containing build outputs |
| `provider_artifact_extensions` | — | Extension list | File extensions to track |
| `provider_validate_artifacts` | `path` | (side effects) | Validate outputs, delete corrupt ones (opt-in at level jobs via `OVERUNITY_DEEP_VALIDATE`) |
| `provider_install_base` | — | (side effects) | Install base/parent modules (prepare job only) |
| `provider_check_base_cached` | `cache_path artifact_group` | exit code (0 = cached) | Verify base module artifacts exist in cache without reading source POMs (level jobs) |
| `provider_code_failure_patterns` | — | Grep pattern | Patterns indicating real code failures |
| `provider_test_failure_patterns` | — | Grep pattern | Patterns indicating test failures |
| `provider_check_base_installed` | `module_dir cache_path` | exit code (0 = installed) | Check if base module artifacts are in the cache |
| `provider_check_test_ready` | `repo_dir cache_path` | exit code (0 = ready) | Check if compiled artifacts exist for test phase |
| `provider_clear_resolution_cache` | — | (side effects) | Clear cached resolution failures before build |
| `provider_warm_cache_init` | — | Command string | One-time global warm-cache setup |
| `provider_warm_cache_repo` | `repo` `build_file` | Command string | Per-repo warm-cache command |
| `provider_publish_artifacts` | `artifact_dir artifact_group` | `key\|path` lines | List publishable files with format-appropriate keys |
| `provider_publish_metadata` | `artifact_dir artifact_group` | `key\|path` lines | Generate and list format-specific metadata files |

Six additional functions are optional:

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `provider_healing_rules` | -- | TSV lines (stdout) | Declarative healing rules: `class\tpattern\tremedy\tdescription` |
| `provider_parse_stats` | `logfile` | JSON string | Parse build log for provider-specific stats |
| `provider_discover_modules` | `repo_dir` | Module dirs (stdout, one per line) | List module directories from the repo's root build file |
| `provider_module_graph` | `repo_dir group_id` | `dir\tdep1,dep2` lines (stdout) | Intra-project dependency graph using directory names |
| `provider_generate_slice_file` | `artifact_id name modules_file repo_dir group_id` | Build file content (stdout) | Generate an aggregator build file for a test slice |
| `provider_verify_artifacts` | `repo cache_path artifact_group` | `VERIFIED\|MISSING\|CORRUPT name` lines | Verify prior-level artifacts. Exit 0=ok, 1=corrupt, 2=missing |

## Provider Lifecycle

Each build job runs these phases, calling provider functions at each step:

```
warm-cache:          provider_warm_cache_init → provider_warm_cache_repo (per repo)
                          │
install-base:        [prepare job] provider_install_base
                     [level jobs]  provider_check_base_cached (cache-only verify)
                          │
build (per repo):    provider_build_cmd  or  provider_test_cmd
                     provider_check_test_ready (test mode)
                          │
collect-artifacts:   provider_artifact_extensions (file patterns)
                          │
validate:            provider_validate_artifacts (opt-in at level jobs via OVERUNITY_DEEP_VALIDATE)
                          │
heal (on failure):   provider_code_failure_patterns (classify)
                     provider_test_failure_patterns (classify)
                     provider_healing_rules (declarative rules)
                          │
publish:             provider_publish_artifacts (enumerate)
                     provider_publish_metadata (generate indexes)
```

## Publish Functions

Providers enumerate their own publishable artifacts. The orchestration
layer (`publish-packages.sh`) sources the provider and calls:

1. `provider_publish_artifacts` — lists files to upload with format-
   appropriate keys (e.g., Maven paths like
   `io/myorg/engine/1.0/engine-1.0.jar`)
2. `provider_publish_metadata` — generates format-specific index files
   (e.g., `maven-metadata.xml` with SNAPSHOT version entries)

Each function outputs `key|path` lines. The orchestrator pipes each
line to `publish_upload` from the publish backend. No `PUBLISH_FORMAT`
config key — the provider already knows its format.

## Built-in Providers

### maven

**Status:** Full implementation (production-tested, 100+ builds)
**Build file:** `pom.xml`
**Cache:** `~/.m2/repository`

```yaml
build:
  provider: maven
  java-version: '22'
  base-modules: [parent, platform]
  artifact-group: io/myorg
```

Features:
- Compile: `mvn install -fae -T 2C` (2 threads/core — safe with `-Dquarkus.build.skip=true`)
- Test: `mvn test -fae -T 1C` (1 thread/core — `@QuarkusTest` augmentation is not thread-safe)
- Fail-at-end (`-fae`) for maximum error reporting
- Parent POM installation (`mvn install` — recursive for modules with submodules, `-N` for flat)
- JAR integrity validation (ZIP header + CRC check)
- Self-healing: Jandex index corruption, `.lastUpdated` markers
- Self-healing resume: `heal_resume.py` maps `ClassNotFoundException`
  to upstream source repo and resumes from that level

#### Build flags for large Maven projects

**Use `-fn` for projects with infrastructure-dependent integration tests:**

Large Maven reactors (100+ modules) often include integration test modules that require external services (PostgreSQL, Kafka, Infinispan) unavailable on standard CI runners. These modules will always fail in CI. Use `-fn` (fail-never) so Maven builds all compilable modules and exits 0 — core production artifacts still reach `~/.m2/repository` for downstream pipeline levels.

```yaml
build:
  provider: maven
  java-version: '21'
  artifact-group: org/myorg
  flags: "-Dmaven.test.skip=true -DskipITs=true -Denforcer.skip=true -fn"
```

- `-Dmaven.test.skip=true` — skips test source compilation (more aggressive than `-DskipTests` which only skips execution)
- `-DskipITs=true` — explicitly skips Maven Failsafe integration tests
- `-fn` — fail-never: continue past module failures, exit 0 so the pipeline level succeeds and artifacts upload

**Anti-pattern: `-DinstallAtEnd=true` with Quarkus projects:**

`-DinstallAtEnd=true` defers installing each module to `~/.m2/repository` until the entire reactor build completes. In Quarkus projects, downstream modules need Quarkus deployment JARs from upstream modules mid-build. Without immediate install, Maven tries to resolve them from external repos, hits stale negative cache entries (`.lastUpdated` files), and fails.

Do not use `-DinstallAtEnd=true` in overunity build flags for Quarkus-based projects. Maven's default (install immediately after each module) is correct.

### npm

**Status:** Working implementation
**Build file:** `package.json`
**Cache:** `~/.npm`

```yaml
build:
  provider: npm
  node-version: '22'
  base-modules: [shared]
```

Features:
- `npm run build` / `npm test`
- Lock file-based cache keys (`package-lock.json`, `yarn.lock`)
- Base module installation via `npm install --prefix`

### pnpm

**Status:** Working implementation
**Build file:** `package.json` (workspace root)
**Cache:** `~/.local/share/pnpm/store`

```yaml
build:
  provider: pnpm
  node-version: '24'
```

Features:
- **turbo detection** — if `turbo.json` exists at the workspace root, uses `turbo run build --cwd $dir` and `turbo run test --cwd $dir`; otherwise falls back to `pnpm -C $dir run build`
- **Workspace package discovery** — reads `pnpm-workspace.yaml` globs; falls back to `workspaces` field in `package.json`
- **Dependency graph** — builds intra-workspace dependency graph from `package.json` dependencies (including `devDependencies` and `peerDependencies`) for slice analysis
- **Recursive fallback** — when workspace root has no `build` script, uses `pnpm -C dir run --recursive build`
- **pnpm version** — installed via `npm install -g pnpm --foreground-scripts` (not corepack, which enforces strict version and blocks self-management); installed before submodules are checked out using the provider rather than relying on `packageManager` field detection
- Uses `pnpm -C dir` and `turbo --cwd dir` flags (never `cd dir && cmd`) to avoid shell word-splitting when the command is passed as a string
- **Slice flags:** `provider_slice_flags` outputs `--workspace-concurrency=1 --filter ./pkg1 --filter ./pkg2`. The `--workspace-concurrency=1` is required to enforce topological build order within a slice — without it pnpm may start packages before their dependency's `dist/` exists, causing cascading 'Cannot find module' errors.

```yaml
# Mixed-provider pipeline: Maven L0, pnpm L1
levels:
  - id: L0
    repos: [incubator-kie]
    slices: 4

  - id: L1
    provider: pnpm           # overrides global build.provider for this level
    build-cmd:
      my-tools: "bash scripts/build-my-tools.sh"
    stacks:
      - [my-tools]
```

#### pnpm slicing best practices

**Use `OVERUNITY_SLICE_MODE` in custom build scripts.** When a pnpm level
uses both `build-cmd:` and `slices:`, overunity exports three env vars in
slice mode. The build script should check these instead of parsing `$*`:

```bash
if [ "${OVERUNITY_SLICE_MODE:-}" = "true" ]; then
  pnpm $OVERUNITY_SLICE_FILTERS build:prod
else
  pnpm -r --filter './packages/**' --workspace-concurrency=1 build:prod
fi
```

`OVERUNITY_SLICE_FILTERS` already contains `--workspace-concurrency=1`
and all `--filter` flags including any `slice-excludes` negations.

**Use `slice-excludes` for packages with pnpm isolated mode issues.**
Packages that need manual pre-build (self-referential imports, broken
`${configDir}` resolution) should be excluded from slicing and built
manually before the filtered pnpm build:

```yaml
# pipeline.yaml
- id: L2
  slices: 6
  provider: pnpm
  slice-excludes:
    - "@my-scope/problem-package"
  build-cmd:
    my-tools: bash scripts/build-tools.sh
```

The build script builds the excluded package manually, then runs the
filtered pnpm build. Overunity removes excluded packages from every
slice's module list and adds `--filter '!@my-scope/problem-package'`
to the filter flags automatically.

**pnpm slices don't upload m2 artifacts.** Overunity automatically
skips the Maven artifact upload step for pnpm/npm providers. pnpm
jobs download Maven artifacts from earlier levels but don't produce
new ones — the upload would be a pure round-trip.

**`--workspace-concurrency=1` is required.** Without it, pnpm starts
packages concurrently before their dependencies' `dist/` exists,
causing cascading "Cannot find module" TypeScript errors that look like
source bugs. The `provider_slice_flags` function includes this flag
automatically in all pnpm slice configurations.

### gradle

**Status:** Working implementation
**Build file:** `build.gradle` (or `build.gradle.kts`)
**Cache:** `~/.gradle/caches`

```yaml
build:
  provider: gradle
  java-version: '21'
  base-modules: [platform]
  artifact-group: com/myorg
```

Features:
- `gradle build` / `gradle test`
- Kotlin DSL support (`build.gradle.kts`)
- Local maven publish for base modules (`publishToMavenLocal`)

### rust

**Status:** Working implementation
**Build file:** `Cargo.toml`
**Cache:** `~/.cargo/registry`, `~/.cargo/git`, `target`

```yaml
build:
  provider: rust
```

Features:
- `cargo build` / `cargo test`
- Manifest-path builds for multi-crate repos
- `Cargo.lock`-based cache keys
- `cargo fetch` for dependency warming

### dotnet

**Status:** Working implementation
**Build file:** `*.csproj` / `*.sln`
**Cache:** `~/.nuget/packages`

```yaml
build:
  provider: dotnet
  base-modules: [shared-lib]
  artifact-group: MyOrg
```

Features:
- `dotnet build` / `dotnet test`
- Solution file (`.sln`) auto-detection
- F# project support (`.fsproj`)
- Release configuration by default
- `--no-build` for test phase (avoids recompilation)

### custom

**Status:** Escape hatch for any build system
**Build file:** Configurable via env vars

```yaml
build:
  provider: custom
```

Set build commands via environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `OVERUNITY_CUSTOM_BUILD_CMD` | `make -f {build_file}` | Build command (`{repo}` and `{build_file}` are replaced) |
| `OVERUNITY_CUSTOM_TEST_CMD` | `make -f {build_file} test` | Test command |
| `OVERUNITY_CUSTOM_SKIP_TESTS_FLAG` | `""` | Skip tests flag |
| `OVERUNITY_CUSTOM_CACHE_PATHS` | `.cache` | Cache directories |
| `OVERUNITY_CUSTOM_ARTIFACT_PATHS` | `{repo}/build` | Artifact directories |

## Writing a New Provider

Create `scripts/providers/<name>/provider.sh` and implement all required
functions. Use an existing provider as a template. The 6 optional
functions (`provider_healing_rules`, `provider_parse_stats`,
`provider_discover_modules`, `provider_module_graph`,
`provider_generate_slice_file`, `provider_verify_artifacts`) add
declarative self-healing rules, build log parsing, test slicing,
and artifact verification.

**Optional: health check plugin**

Providers can contribute a `healthcheck.py` alongside `provider.sh`. It is auto-discovered by `scripts/check-reactor-impact.py` when analysing reactor.yml changes and runs alongside all other registered checks.

```python
# scripts/providers/myprovider/healthcheck.py
from hc_types import CheckResult

def check(ctx):
    # ctx.before_yml / ctx.after_yml: parsed reactor.yml snapshots
    # ctx.pipeline: parsed pipeline.yaml (if --pipeline was given)
    # ctx.timing: list of {level, duration_s, run_id} from recent runs
    if ctx.before_yml is None:
        return CheckResult(name='myprovider', status='ok', summary='new file — skipping')
    # ... your checks ...
    return CheckResult(name='myprovider', status='ok', summary='no issues')
```

See [reference/health-checks.md](health-checks.md) for the full interface.

Example — a Bazel provider:

```bash
#!/usr/bin/env bash
# Bazel build provider for overunity.

provider_build_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/BUILD}"
  echo "bazel build //$(dirname "$build_file")/..."
}

provider_test_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/BUILD}"
  echo "bazel test //$(dirname "$build_file")/..."
}

provider_skip_tests_flag() {
  echo "--build_tests_only"
}

provider_build_file() {
  echo "BUILD"
}

provider_cache_paths() {
  echo "$HOME/.cache/bazel"
}

provider_cache_key_files() {
  echo "WORKSPACE MODULE.bazel"
}

provider_artifact_paths() {
  echo "bazel-bin"
}

provider_artifact_extensions() {
  echo ".jar .so .a"
}

provider_validate_artifacts() {
  :
}

provider_install_base() {
  :
}

provider_code_failure_patterns() {
  echo "ERROR:|FAILED: Build"
}

provider_test_failure_patterns() {
  echo "FAILED|There were test failures"
}

provider_warm_cache_init() {
  echo ""
}

provider_warm_cache_repo() {
  local repo="$1"
  local build_file="${2:-$repo/BUILD}"
  echo "bazel fetch //$repo/..."
}
```

Then set `build.provider: bazel` in `overunity.yaml`. No changes to the
orchestration layer needed.
