# Pipeline Format

The pipeline topology file (`pipeline.yaml`) is the single source of
truth for your build order. It defines which repos exist, their
dependency relationships, and how they parallelize.

## Basic Structure

```yaml
levels:
  - id: L0                    # Level identifier
    stacks:
      - [shared-lib]          # Single repo at this level

  - id: L1
    resume: true              # Valid resume point on failure
    timeout: 35               # Build timeout in minutes (default: 30)
    stacks:
      - [service-a, service-b]  # These two build sequentially on one runner
      - [service-c]             # This builds in parallel on another runner

  - id: L2
    stacks:
      - [app-x]
      - [app-y]
```

Each level runs after the previous level succeeds. Within a level,
each stack runs on its own GitHub Actions runner in parallel. Within a
stack, repos build sequentially.

## Level Properties

| Property | Type | Required | Default | Description |
|----------|------|----------|---------|-------------|
| `id` | string | yes | — | Level identifier (L0, L1, etc.) |
| `stacks` | list | no | — | List of stacks (see below). Omit when using `repos` + `slices`. |
| `repos` | list | no | — | Single-repo list when using `slices`. Mutually exclusive with multi-repo `stacks`. |
| `slices` | integer | no | — | Split a single large repo's modules across N parallel runners. See [Module Slices](#module-slices). |
| `provider` | string | no | global | Override the build provider for this level only (e.g. `pnpm` when global is `maven`). Enables mixed-provider pipelines. |
| `depends-on` | list | no | previous level | Explicit level dependencies (e.g. `[L0]`). Used when levels are non-sequential or to skip intermediate levels. |
| `resume` | boolean | no | false | Allow resuming from this level |
| `timeout` | integer | no | 30 | Build timeout in minutes |
| `level-flags` | string | no | — | Build flags for this level only, **replacing** the global `build.flags` from `overunity.yaml`. Use when a level intentionally needs different flags (e.g. a compile-only level and an augmentation level). `extra-args` still appends to whichever flags are active. |
| `extra-args` | map | no | — | Per-repo extra build args, appended to `level-flags` (or global `build.flags` if `level-flags` is absent) |
| `names` | map | no | — | Display name overrides |
| `build-file` | map | no | — | Build file path overrides |
| `build-cmd` | map | no | — | Per-repo custom build command. Overrides the provider's default. Runs via `bash -c` so `&&` and shell syntax work. |
| `test-cmd` | map | no | — | Per-repo custom test command. Overrides the provider's default. Same `bash -c` execution. |
| `artifact-install` | list | no | — | Copy L0 Maven artifacts from `~/.m2/repository` to custom target paths before the build runs. Each entry has `filter` (path under `~/.m2/repository`) and `target` (destination path). |

## Stack Types

### Simple list — repos as directory names

```yaml
stacks:
  - [ledger, eidos]       # Sequential: ledger first, then eidos
  - [connectors]          # Parallel with the above
  - [worker, pages]       # Another parallel stack
```

### Object stack — with explicit config

```yaml
stacks:
  - repos: [work]
    test_slices: 2         # Auto-distributed test slicing
  - repos: [engine]
    test_slices: 3
```

Object stacks support `repos`, `name`, `extra-args`, and `test_slices`.

## Name Overrides

When a repo's display name differs from its directory name:

```yaml
- id: L1
  names:
    qhorus: qhorus-api     # Display "qhorus-api" on dashboard
  extra-args:
    qhorus: "-pl api -am"  # Only build the api module
  stacks:
    - [qhorus]
```

## Build File Overrides

When a repo's build file isn't at the standard path:

```yaml
- id: L5
  build-file:
    drafthouse: drafthouse/server/pom.xml
  stacks:
    - [drafthouse]
```

## Build Command Overrides

When a repo doesn't follow the provider's standard build script — for example,
a pnpm workspace that uses a custom bootstrap step instead of `pnpm run build`:

```yaml
- id: L1
  provider: pnpm
  build-cmd:
    my-tools: "pnpm -C my-tools install --frozen-lockfile && pnpm -C my-tools run --recursive build:prod"
  stacks:
    - [my-tools]
```

The command runs via `bash -c`, so `&&`, environment variables, and other shell
syntax are supported. `test-cmd` works the same way for the test phase.

## Artifact Install

Some tools expect Maven artifacts in locations other than `~/.m2/repository`. Use
`artifact-install` to copy L0 artifacts from the standard Maven local repo to any
path the build tool checks.

```yaml
levels:
  - id: L1
    provider: pnpm
    artifact-install:
      - filter: "org/kie"
        target: "incubator-kie-tools/packages/drools-and-kogito/dist/1st-party-m2/repository"
      - filter: "org/drools"
        target: "incubator-kie-tools/packages/drools-and-kogito/dist/1st-party-m2/repository"
```

Each entry:
- `filter` — path under `~/.m2/repository` to copy (e.g. `org/kie` copies all `org/kie/**`)
- `target` — destination directory (created if missing; merged if already exists)

The step runs after L0 artifacts are merged into `~/.m2` and before the build command.
If `filter` path is not in `~/.m2`, a warning is printed but the build continues.

## Module Slices

For large Maven or Gradle repos with many modules, `slices` splits the
module build across N parallel runners within the same level. Unlike
test slices (which run after compilation), module slices split both
compile and test across runners.

```yaml
levels:
  - id: L0
    repos: [incubator-kie]   # single-repo level
    slices: 4                # split across 4 parallel runners
```

`repos:` must contain exactly one repo when `slices:` is set.

**How modules are assigned at build time** (`generate-slices.py`):
1. Discovers all modules via the build provider
2. Builds the intra-repo dependency graph using `artifact-group` as the groupId filter
3. Modules with more than 2 direct intra-repo dependents go into "base" (built first on every runner)
4. Remaining modules are grouped into connected components and bin-packed into N balanced slices by estimated build time

**`artifact-group` is required.** Without it, all modules appear independent
(empty dependency graph): base = 0, slices are random. Set it in `overunity.yaml`:
`artifact-group: org/kie` for `org.kie`, `artifact-group: io/myorg` for `io.myorg`.

**Projected speedup** — wall-clock ≈ base time + longest slice time. For a
101-module repo with `slices: 4`: ~3 min base + ~16 min/slice ≈ 20 min total
vs ~90 min serial.

**Dry-run** (preview without CI):
```bash
python3 .overunity/scripts/generate-slices.py --dry-run \
  --pipeline docs/pipeline.yaml --config overunity.yaml
```

The setup wizard runs this automatically and lets you tune the slice count
before writing files.

## Test Slices

For large repos where tests take too long on one runner, test slices
split testing across multiple parallel jobs. The repo compiles once
at the current level, then test slices run at the next level.

### Auto-distributed (recommended)

```yaml
stacks:
  - repos: [engine]
    test_slices: 3          # Auto-split into 3 balanced slices
```

Overunity discovers modules in the repo, estimates test time for each
(Quarkus integration tests are weighted heavier than unit tests), and
bin-packs them into the requested number of balanced slices.

### Auto-distributed with pinning

```yaml
stacks:
  - repos: [engine]
    test_slices:
      count: 3
      pin:
        - slice: 0
          modules: [heavy-integration-tests]
```

Pin specific modules to specific slices when the auto-balancer doesn't
know about special requirements.

### Manual slices (backward compatible)

```yaml
stacks:
  - repos: [work]
    test_slices:
      - name: work-tests-a
        modules: "api,core,client,test-support"
      - name: work-tests-b
        modules: "progress-api,progress-core,persistence"
```

Explicitly assign modules to named slices. The names appear on the
dashboard.

## How Matrices Work

`compute-matrices.py` reads `pipeline.yaml` and produces GitHub Actions
matrix JSON for each level. Each stack becomes a matrix entry with:

- `name` — display name (from names override or comma-joined repo list)
- `repos` — space-separated repo directories
- `extra_args` — extra build args (if any)
- `build_file_overrides` — build file path overrides (if any)
- `level_provider` — per-level provider (from `provider:` field, absent if using global)
- `build_cmd_overrides` — JSON dict of per-repo build commands (from `build-cmd:`)
- `test_cmd_overrides` — JSON dict of per-repo test commands (from `test-cmd:`)
- `artifact_install` — JSON array of `{filter, target}` entries (from `artifact-install:`)
- `test_only` — true for test slice entries
- `skip_tests` — true for compile-only entries (when test slices active)

The workflow uses `strategy.matrix: ${{ fromJSON(...) }}` to fan out
jobs within each level.

## Examples

### Small project (3 levels)

```yaml
levels:
  - id: L0
    stacks:
      - [core-lib]

  - id: L1
    resume: true
    stacks:
      - [api-service]
      - [worker-service]

  - id: L2
    stacks:
      - [web-app]
```

Build order: core-lib → (api-service | worker-service) → web-app.
Two runners at L1, one at L0 and L2.

### Large project (8 levels, 30+ repos)

```yaml
levels:
  - id: L0
    stacks:
      - [platform]

  - id: L1
    resume: true
    timeout: 35
    stacks:
      - [ledger, eidos]
      - [connectors]
      - [worker, pages]
      - [qhorus]

  - id: L2
    resume: true
    stacks:
      - [neocortex]
      - [qhorus]
      - repos: [work]
        test_slices: 2

  - id: L3
    resume: true
    timeout: 45
    stacks:
      - repos: [engine]
        test_slices: 3

  - id: L4
    resume: true
    stacks:
      - [ras, desiredstate]
      - [claudony]
      - [agency]
      - [langchain4j, workers]

  - id: L5
    stacks:
      - [ops]
      - [mosaic]
      - [drafthouse]

  - id: L6
    resume: true
    stacks:
      - [life]
      - [iot]
      - [quarkmind]
      - [devtown, aml, soc]
      - [chat-app, clinical, openclaw]

  - id: L7
    stacks:
      - [scaffold, fsitrading]
```

8 levels, 32 repos, 5 parallel runners at L6. The `engine` repo's
tests auto-distribute across 3 slices at L4. Resuming from L4 skips
L0–L3 and uses cached artifacts.

## Validation

`check-pipeline-consistency.py` validates that pipeline.yaml and the
workflow agree on levels, resume points, and repo assignments.
`check-cycles.py` detects circular dependencies in the topology.

Both run automatically in the `prepare` job.
