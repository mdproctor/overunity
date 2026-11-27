# Architecture

Overunity is a build-tool-agnostic CI orchestration engine for multi-repo
projects. It runs on GitHub Actions and is consumed as a reusable workflow.

## Layers

```
┌──────────────────────────────────────────────────────────┐
│  Orchestration Layer                                      │
│  ─ topology engine (pipeline.yaml → GitHub Actions jobs)  │
│  ─ level runner (parallel jobs with dependencies)         │
│  ─ self-healing (detect → repair → retry)                 │
│  ─ resume from failure / auto-retry                       │
│  ─ artifact flow between levels                           │
│  ─ concurrency gate                                       │
├──────────────┬──────────────┬────────────┬───────────────┤
│ Build        │ Dashboard    │ Publish    │ Events        │
│ Provider     │ Backend      │ Backend    │ Backend       │
├──────────────┼──────────────┼────────────┼───────────────┤
│ maven        │ cloudflare   │ github-pgs │ cloudflare-kv │
│ npm          │ github-pages │ r2         │ webhook       │
│ gradle       │ none         │ none       │ github-arts   │
│ rust         │              │            │ none          │
│ dotnet       │              │            │               │
│ custom       │              │            │               │
└──────────────┴──────────────┴────────────┴───────────────┘
```

Each extension point is a folder with a documented interface. Adding a
new provider or backend: create a folder, implement shell functions, set
it in `overunity.yaml`.

## Build Flow

A build proceeds through these jobs, each running on its own GitHub
Actions runner:

```
read-config ──→ gate ──→ warm-cache ──→ config ──→ prepare
                                                      │
                              ┌────────────────────────┘
                              ▼
                         level1 (parallel matrix jobs)
                              │
                         level2 (waits for level1)
                              │
                         level3
                              │
                           ...
                              │
                         level7
                              │
                         finalize
```

### Job Descriptions

| Job | Purpose |
|-----|---------|
| `read-config` | Parse `overunity.yaml`, export config values to all jobs |
| `gate` | Concurrency control — abort or cancel existing runs |
| `warm-cache` | Download third-party dependencies once, cache for levels |
| `config` | Compute build matrices from `pipeline.yaml` |
| `prepare` | Checkout, cycle check, install base modules, build L0 |
| `level1`..`level7` | Build repos at each dependency level (parallel matrix) |
| `finalize` | Archive dashboard, publish artifacts, auto-retry on failure |

### Artifact Flow Between Levels

Each level uploads its build outputs as GitHub Actions artifacts. The
next level downloads all prior artifacts before building. This creates
a dependency chain without requiring a shared filesystem:

```
L0 (prepare) ──upload──→ m2-L0-platform
                              │
L1 ──download all──→ build ──upload──→ m2-L1-connectors
                                       m2-L1-ledger-eidos
                                       ...
L2 ──download all──→ build ──upload──→ m2-L2-engine
```

A snapshot cache (`$project-key-$os-latest`) persists the last green
build's artifacts across runs, so resumed builds can skip earlier levels.

## Self-Bootstrapping

The reusable workflow checks out its own repo (overunity) alongside the
caller's code. Each job runs:

```yaml
- name: Checkout overunity scripts
  uses: actions/checkout@v4
  with:
    repository: mdproctor/overunity
    path: .overunity
    sparse-checkout: scripts
```

All script references use `.overunity/scripts/...`. The composite action
receives `scripts-path: .overunity/scripts` as an input. This means the
caller needs zero overunity files locally — only `overunity.yaml` and
the one-liner workflow file.

## How Consumers Use It

A consumer adds two files to their repo:

```yaml
# .github/workflows/ci.yml
name: CI
on: [push, workflow_dispatch]
jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@v1
    with:
      config_path: overunity.yaml
    secrets: inherit
```

```yaml
# overunity.yaml
org: myorg
build:
  provider: maven
  base-modules: [parent, platform]
  artifact-group: io/myorg
pipeline: pipeline.yaml
```

The pipeline.yaml file defines the build topology — which repos exist,
their dependencies, and how to parallelize them.

## Extension Points

All four extension points follow the same pattern:

1. Each implementation lives in its own folder
2. The folder contains a `backend.sh` (or `provider.sh`) exporting
   shell functions
3. An `INTERFACE.md` documents the required functions
4. Infrastructure (Workers, configs) is co-located in the same folder
5. The orchestration layer sources the right implementation based on
   `overunity.yaml`

```
scripts/providers/<name>/provider.sh      # source'd by composite action
scripts/backends/dashboard/<name>/backend.sh  # source'd by update-progress.sh
scripts/backends/publish/<name>/backend.sh    # source'd by publish-packages.sh
scripts/backends/events/<name>/backend.sh     # source'd by watch-events.sh
```

See [providers.md](providers.md) and [backends.md](backends.md) for the
full interface specifications.

## File Map

```
overunity/
  action.yml                                  Marketplace entry point
  .github/
    workflows/
      reactor.yml                             The reusable workflow (the product)
      ci-tests.yml                            Infrastructure regression tests
    actions/
      build-level/action.yml                  Composite action for level jobs
      build-sliced-level/action.yml           Composite action for sliced levels
  scripts/
    read-config.py                            Parse overunity.yaml
    run-with-progress.sh                      Self-healing build wrapper
    update-progress.sh                        Dashboard + event reporter
    auto-retry.sh                             Resume on failure
    init-dashboard.py                         Dashboard init payload builder
    init-dashboard.sh                         Simple init wrapper
    compute-matrices.py                       pipeline.yaml → GitHub Actions matrices
    generate-slices.py                        Auto test slice generation
    check-cycles.py                           Dependency cycle detection
    check-pipeline-consistency.py             Topology validation
    validate-cache.sh                         Cache integrity checker
    verify-artifacts.sh                       Pre-build artifact verification
    publish-packages.sh                       Artifact publishing orchestrator
    update-submodules.sh                      Submodule management
    watch-events.sh                           Event watcher (blocks until match)
    providers/                                Build providers (see providers.md)
    backends/                                 Backends (see backends.md)
  tests/
    test-ci-scripts.py                        Regression tests
    test-auto-retry.py                        Self-healing resume tests
    fixtures/                                 Test config fixtures
  docs/                                       Documentation
```
