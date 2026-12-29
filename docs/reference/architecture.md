# Architecture

Overunity is a build-tool-agnostic CI orchestration engine for multi-repo
projects. It runs on GitHub Actions and is consumed as a reusable workflow.

## Layers

```
┌──────────────────────────────────────────────────────────────────────────┐
│  Orchestration Layer                                                      │
│  ─ topology engine (pipeline.yaml → GitHub Actions jobs)                  │
│  ─ level runner (parallel jobs with dependencies)                         │
│  ─ self-healing (detect → repair → retry)                                 │
│  ─ resume from failure / auto-retry                                       │
│  ─ artifact flow between levels                                           │
│  ─ concurrency gate                                                       │
│  ─ PR annotations                                                         │
├──────────────┬──────────────┬────────────┬───────────────┬───────────────┤
│ Build        │ Dashboard    │ Publish    │ Events        │ Storage       │
│ Provider     │ Backend      │ Backend    │ Backend       │ Backend       │
├──────────────┼──────────────┼────────────┼───────────────┼───────────────┤
│ maven        │ cloudflare   │ github-pgs │ cloudflare-kv │ turso         │
│ npm          │ github-pages │ r2         │ webhook       │ none          │
│ gradle       │ none         │ none       │ github-arts   │               │
│ rust         │              │            │ otel-json     │               │
│ dotnet       │              │            │               │               │
│ custom       │              │            │               │               │
├──────────────┴──────────────┴────────────┴───────────────┴───────────────┤
│ Counter: upstash | none    Cache: r2-mirror | none                       │
└──────────────────────────────────────────────────────────────────────────┘
```

Each extension point is a folder with a documented interface. Adding a
new provider or backend: create a folder, implement shell functions, set
it in `overunity.yaml`. Health check plugins (`healthcheck.py`) are
auto-discovered — no config needed.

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
                    ┌─────────┴─────────┐
                    ▼                   ▼
              level3              level4-concurrent   ← run in parallel when pipeline
              (default)           (opt-in)              declares L4 depends-on: [L2]
                    │                   │
              level4-sequential         │             ← sequential fallback (default)
              (waits for level3)        │
                    └─────────┬─────────┘
                              ▼
                         level5 (waits for whichever level4 slot ran)
                              │
                           ...
                              │
                         level7
                              │
                         finalize
```

**level4 slot routing:** `pipeline.yaml`'s `depends-on` field for L4 controls which slot fires. `depends-on: [L3]` (default) uses `level4-sequential`; `depends-on: [L2]` uses `level4-concurrent`. Exactly one slot runs per build — the other is skipped immediately. This design makes the concurrent/sequential choice a consumer config rather than a reactor.yml concern.

### Job Descriptions

| Job | Purpose |
|-----|---------|
| `read-config` | Parse `overunity.yaml`, export config values to all jobs |
| `gate` | Concurrency control — abort or cancel existing runs |
| `warm-cache` | Download dependencies once via two-phase provider interface (init + per-repo), cache for levels |
| `config` | Compute build matrices from `pipeline.yaml` |
| `prepare` | Checkout, cycle check, install base modules, build L0 |
| `level1`..`level7` | Build repos at each dependency level (parallel matrix) |
| `finalize` | Finalize dashboard, flush storage + counters, save snapshot cache, classify cascade, publish artifacts, annotate PR, auto-retry on failure |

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

## Cross-Repo Cache Sharing (`cache-source`)

GitHub Actions caches are scoped per-repository. A pipeline's warm cache
(containing all third-party deps + base module POMs) can't be shared
directly with individual repos via `actions/cache`.

**`cache-source`** bridges this: individual repos download the pipeline's
warm cache as a GitHub Actions artifact on cache miss.

```
Pipeline repo (casehub-all)              Individual repo (ledger)
┌──────────────────────┐                 ┌──────────────────────┐
│ warm-cache job:       │                 │ build-level.yml:     │
│  resolve all deps    │                 │  actions/cache miss? │
│  install base modules│    artifact     │  ┌─────────────────┐ │
│  actions/cache save  │───download───→  │  │ download warm-  │ │
│  upload artifact     │                 │  │ cache artifact   │ │
└──────────────────────┘                 │  │ from pipeline    │ │
                                         │  └─────────────────┘ │
                                         │  ~/.m2 now has deps  │
                                         │  mvn install works   │
                                         └──────────────────────┘
```

**What the warm cache contains:**
- All third-party dependencies (Maven Central, etc.)
- Base module installs (parent POMs, platform libraries)
- `_remote.repositories` and `.lastUpdated` markers stripped (prevents
  context-mismatch rejections across different settings.xml contexts)

**What it does NOT contain:**
- Project SNAPSHOT artifacts (stripped before saving — prevents stale
  SNAPSHOTs from masking dependency propagation failures)

**Configure in `overunity.yaml`:**
```yaml
build:
  cache-source: myorg/my-pipeline-repo
```

Without `cache-source`, individual repos on a cold cache can only
resolve from public registries. If your repos depend on SNAPSHOT
artifacts (parent POMs, platform libraries) that aren't published
to a registry, `cache-source` is required.

## Self-Bootstrapping

The reusable workflow checks out its own repo (overunity) alongside the
caller's code. Each job runs two checkouts:

```yaml
# 1. Caller's repo — has the code, overunity.yaml, pipeline.yaml
- uses: actions/checkout@v4

# 2. Overunity scripts — into a subdirectory
- uses: actions/checkout@v4
  with:
    repository: mdproctor/overunity
    path: .overunity
```

All script references use `.overunity/scripts/...`. Build logic lives in
`scripts/build-level.sh`, called directly from each level job. The caller
needs zero overunity files locally — only `overunity.yaml` and the
workflow file.

**Important:** The overunity checkout must NOT use `sparse-checkout` —
GitHub Actions runs `git sparse-checkout set` on the workspace root,
not on the checkout's `path:` subdirectory, which clobbers the caller's
files. Full checkout is used instead (overunity is a small repo).

## How Consumers Use It

A consumer adds two files to their repo:

```yaml
# .github/workflows/ci.yml
name: CI
on: [push, workflow_dispatch]
jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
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

All seven extension points follow the same pattern:

1. Each implementation lives in its own folder
2. The folder contains a `backend.sh` (or `provider.sh`) exporting
   shell functions
3. An `INTERFACE.md` documents the required functions
4. Infrastructure (Workers, configs) is co-located in the same folder
5. The orchestration layer sources the right implementation based on
   `overunity.yaml`

```
scripts/providers/<name>/provider.sh          # source'd by build-level.sh
scripts/backends/dashboard/<name>/backend.sh  # source'd by update-progress.sh
scripts/backends/publish/<name>/backend.sh    # source'd by publish-packages.sh
scripts/backends/events/<name>/backend.sh     # source'd by watch-events.sh + update-progress.sh
scripts/backends/storage/<name>/backend.sh    # source'd by finalize (reactor.yml)
scripts/backends/counter/<name>/backend.sh    # source'd by finalize (reactor.yml)
scripts/backends/cache/<name>/backend.sh      # source'd by configure-maven-settings.py

# Optional: health check plugins (Python, auto-discovered)
scripts/checks/<name>/healthcheck.py          # standalone checks
scripts/providers/<name>/healthcheck.py       # provider-specific checks
scripts/backends/<category>/<name>/healthcheck.py  # backend-specific checks
```

Health check plugins are discovered and run by `scripts/check-reactor-impact.py` when analysing reactor.yml changes. Drop a `healthcheck.py` in any of the above locations and it runs automatically — no registration required.

See [providers.md](providers.md), [backends.md](backends.md), and [health-checks.md](health-checks.md) for the full interface specifications.

## Cloudflare KV Architecture

The Cloudflare dashboard backend uses two KV keys:

- **`current`** — the active build: phases, timing, test counts, and
  an embedded `events[]` array
- **`history`** — stored in R2 (not KV). An array of past builds with summary data

**Write-time merge:** phase updates do not use separate KV keys. Each
phase PUT reads `current`, merges the phase data, appends any state-
transition event to `current.events[]`, and writes back — a single KV
operation per phase transition.

**Run-ID ownership:** Init writes (`X-Init: true`) establish a new owner.
All subsequent writes must include the matching `X-Run-Id` header or get
rejected with 409. This prevents cancelled builds from corrupting the
current build's data.

**Budget:** ~9 KV writes per build (1 init + ~7 phase checkpoints +
1 finalize). Phase updates write to the Cache API on every transition
(dashboard stays responsive) and flush to KV only every 5th transition.
With 10 builds/day, this uses ~90 of the 1,000 free-tier write limit.
See [backends.md](backends.md#daily-budget) for the full budget table.

## Cross-Org Reusable Workflow Limitations

GitHub Actions has specific limitations when a reusable workflow is called
from a different org/repo. These were discovered during casehub-all
integration and are baked into the architecture:

**1. No cross-repo composite action references.** A reusable workflow
cannot `uses: ./.github/actions/build-level` — the `./ ` path resolves
relative to the CALLER's repo, not the workflow's repo. And
`uses: owner/repo/.github/actions/name@ref` is blocked entirely for
composite actions in reusable workflows. All build logic is inlined into
`scripts/build-level.sh` instead.

**2. No sparse-checkout on path checkouts.** When `actions/checkout@v4`
has both `repository:` + `path:` and `sparse-checkout:`, the
`git sparse-checkout set` command runs on the workspace root, not the
target path. This restricts the CALLER's working tree, destroying its
files. Use full checkout for the overunity repo.

**3. Pipe-to-while loses GITHUB_OUTPUT writes.** `cmd | while read` runs
the while loop in a subshell. Writes to `$GITHUB_OUTPUT` inside the
subshell don't persist. Write script output directly: `cmd >> "$GITHUB_OUTPUT"`.

**4. Concurrency groups are shared.** The concurrency group must include
`github.repository` to prevent different callers from cancelling each
other's runs.

**5. Workflow name context.** `github.workflow` returns the caller's
workflow name, not "Overunity Reactor". The concurrency gate and auto-detect
use `github.workflow` for consistency.

## File Map

```
overunity/
  action.yml                                  Marketplace entry point
  .github/
    workflows/
      reactor.yml                             The reusable workflow (the product)
      ci-tests.yml                            Infrastructure regression tests
      deploy-pages.yml                        Deploys website to GitHub Pages
    actions/
      build-level/action.yml                  Composite action (local testing only)
      build-sliced-level/                     Composite action (local testing only)
  scripts/
    build-level.sh                            Build steps for each level job
    read-config.py                            Parse overunity.yaml
    run-with-progress.sh                      Self-healing build wrapper (declarative rule engine)
    update-progress.sh                        Dashboard + event reporter (OTel attributes)
    auto-retry.sh                             Resume on failure
    annotate-pr.sh                            PR annotation with build results
    assemble-storage-payload.py               Storage/counter flush payload builder
    configure-maven-settings.py               Maven settings.xml with mirror/proxy config
    init-dashboard.py                         Dashboard init payload builder
    init-dashboard.sh                         Simple init wrapper
    compute-matrices.py                       pipeline.yaml → GitHub Actions matrices
    generate-slices.py                        Auto test slice generation
    check-cycles.py                           Dependency cycle detection (CSV + POM scan)
    check-pipeline-consistency.py             Topology validation
    classify-cascade.sh                       Cascade classification for downstream dispatch
    save-snapshot-cache.sh                    Partial-save and regression guard for snapshot cache
    validate-cache.sh                         Cache integrity checker
    verify-artifacts.sh                       Pre-build artifact verification
    publish-packages.sh                       Artifact publishing orchestrator
    update-submodules.sh                      Submodule management
    watch-events.sh                           Event watcher (blocks until match)
    providers/                                Build providers (see providers.md)
    backends/
      dashboard/                              Dashboard backends (see backends.md)
      publish/                                Publish backends
      events/                                 Events backends
      storage/                                Storage backends (Turso)
      counter/                                Counter backends (Upstash)
      cache/                                  Cache backends (Maven mirror)
      turso/worker/                           Shared Turso Worker (storage routes)
  tests/
    test-ci-scripts.py                        Regression tests
    test-auto-retry.py                        Self-healing resume tests
    fixtures/                                 Test config fixtures
  docs/                                       Documentation
  website/                                    GitHub Pages site
```
