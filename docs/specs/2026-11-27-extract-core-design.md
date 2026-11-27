# Overunity Core Extraction — Design

Extraction of the CI orchestration engine from casehub-all into a
reusable, build-tool-agnostic GitHub Marketplace action.

## Architecture

Orchestration engine with three pluggable backend dimensions:

```
┌───────────────────────────────────────────────────────┐
│  Orchestration Layer (fully agnostic)                  │
│  ─ topology engine (pipeline.yaml → matrices)          │
│  ─ level runner (parallel jobs, dependencies)          │
│  ─ self-healing framework (detect → repair → retry)    │
│  ─ resume / auto-retry                                 │
│  ─ artifact flow between levels                        │
│  ─ concurrency gate                                    │
├───────────────────────────────────────────────────────┤
│  Three pluggable backends:                             │
│                                                        │
│  BUILD PROVIDER         DASHBOARD BACKEND              │
│  ─ setup toolchain      ─ store/fetch progress JSON    │
│  ─ build/test commands  ─ store/fetch phase files       │
│  ─ cache paths          ─ event emission                │
│  ─ artifact validation  ─ run-id ownership              │
│  ─ healing rules        ─ GitHub API proxy              │
│  ─ flag computation                                    │
│                         PUBLISH BACKEND                │
│                         ─ upload artifacts              │
│                         ─ generate metadata             │
│                         ─ format (m2/npm/generic)       │
│                         ─ target (pages/r2/s3/none)     │
└───────────────────────────────────────────────────────┘
```

### Provider Interface

Each provider is a shell script (`scripts/providers/<name>.sh`) that
exports functions. The orchestration layer sources the provider and
calls these functions:

| Function | Purpose | Maven example |
|----------|---------|---------------|
| `provider_setup_steps` | YAML fragment for setup steps | `actions/setup-java@v4` with java-version |
| `provider_build_cmd` | Build command for a repo | `mvn install -fae -T 1C -f $repo/pom.xml` |
| `provider_test_cmd` | Test command for a repo | `mvn test -fae -T 1C -f $repo/pom.xml` |
| `provider_skip_tests_flag` | Flag to skip tests | `-DskipTests` |
| `provider_cache_key_files` | Files that determine cache key | `parent/pom.xml platform/pom.xml` |
| `provider_cache_paths` | Paths to cache between runs | `~/.m2/repository` |
| `provider_artifact_paths` | Paths to upload between levels | `~/.m2/repository/$artifact_group` |
| `provider_validate_artifacts` | Validate build outputs | JAR zipfile integrity check |
| `provider_healing_patterns` | Grep patterns for infrastructure failures | corrupt JAR, CDN, Jandex, locks |
| `provider_healing_repair` | Repair action per pattern | delete corrupt JAR, clear .lastUpdated |
| `provider_install_base` | Install base/parent modules | `mvn install -N -f parent/pom.xml` |
| `provider_compute_flags` | Compute build flags from config | `--batch-mode -ntp -DskipTests` |
| `provider_warm_cache_cmd` | Command to pre-download deps | `mvn dependency:go-offline` |

Providers shipped: `maven`, `npm`, `gradle`, `custom`.

The `custom` provider reads all commands from `overunity.yaml` directly —
escape hatch for any build system.

### Code-Failure Detection (Universal)

These patterns are build-tool-agnostic and stay in the orchestration layer:

- **Compilation errors**: Provider defines the grep pattern (Maven:
  `COMPILATION ERROR`, npm: `error TS`, etc.) via `provider_code_failure_patterns`
- **Test failures**: Provider defines the pattern (Maven:
  `Tests run:.*Failures: [1-9]`, npm: `FAIL`, etc.)

The orchestration rule: if code failure detected → fail immediately,
no retry. If not code failure → it's infrastructure, run provider's
healing, retry once.

### Dashboard Backend

The dashboard stores build progress (phases, timing, test counts, events)
and serves it to a frontend. Currently implemented as a Cloudflare Worker
+ KV store. The API surface is small:

| Operation | Description |
|-----------|-------------|
| `read_progress` | Fetch current build state + history |
| `write_progress` | Update full progress JSON |
| `read_phase` | Fetch a single phase file |
| `write_phase` | Update a single phase file (parallel-safe) |
| `emit_event` | Record a state transition event |

Backend implementations:

| Backend | Storage | Hosting | Events | Cost | Setup |
|---------|---------|---------|--------|------|-------|
| **cloudflare** | KV namespace | Worker (free tier) | KV event log | Free | `npx overunity dashboard deploy` |
| **github-pages** | JSON file in repo | Pages (free) | Polling JSON | Free | Auto — push to orphan branch |
| **none** | — | — | — | — | — |

Each backend is a shell script (`scripts/backends/dashboard/<name>.sh`)
exporting the five operations above. The orchestration layer's
`update-progress.sh` calls these functions instead of hardcoding curl
to a Cloudflare URL.

**Cloudflare backend** includes the Worker source (`backends/dashboard/
cloudflare/worker/`) — extracted from casehub-all's `docs/worker/`. Key
features that must be preserved:
- Run-ID ownership enforcement (prevents stale builds corrupting data)
- Phase files with 24h TTL (self-expiring, avoids free-tier delete limits)
- 15-second cache on progress reads (reduces KV read operations)
- Event emission on state transitions (build.started, phase.success, etc.)
- GitHub API proxy for dispatch/cancel from the dashboard frontend

**GitHub Pages backend** writes progress.json to an orphan branch and
pushes. Simpler but no real-time updates — the dashboard polls.

### Publish Backend

Artifact publishing uploads verified-green build outputs to a package
repository. Two dimensions: **format** (how artifacts are laid out) and
**target** (where they're stored).

Formats:

| Format | Layout | Use case |
|--------|--------|----------|
| **maven** | `maven/$group/$artifact/$version/` with maven-metadata.xml | Java/Maven repos |
| **npm** | `npm/@scope/package/-/package-version.tgz` | npm registries |
| **generic** | flat file upload | anything else |

Targets:

| Target | Method | Cost | Setup |
|--------|--------|------|-------|
| **github-pages** | Orphan push to a repo | Free | `publish.repo` in config |
| **r2** | PUT to Cloudflare R2 Worker | Free tier | `npx overunity publish setup` |
| **none** | Disabled | — | — |

Each target is a shell script (`scripts/backends/publish/<name>.sh`)
exporting:

| Function | Purpose |
|----------|---------|
| `publish_upload` | Upload a single file to the target |
| `publish_finalize` | Post-upload hook (e.g., git push for pages) |

The format logic (generating maven-metadata.xml, extracting npm tarballs
from JARs) stays in `scripts/publish-packages.sh` — it calls the target
backend for the actual upload.

**R2 backend** includes the Worker source (`backends/publish/r2/worker/`)
— extracted from casehub-all's `docs/r2/`. Key features:
- Content-type detection per file extension
- Cache headers (SNAPSHOTs: 5 min, releases: immutable)
- Auth via Bearer token
- Landing page with Maven/npm repo URLs

## User Configuration

### overunity.yaml (what the user writes)

```yaml
org: myorg

build:
  provider: maven           # maven | npm | gradle | custom
  java-version: '22'        # provider-specific
  base-modules:             # modules installed before level builds
    - parent
    - platform
  artifact-group: io/myorg  # for artifact scoping

pipeline: pipeline.yaml     # path to topology file

dashboard:
  backend: cloudflare        # cloudflare | github-pages | none
  # cloudflare-specific:
  url: https://my-dashboard.workers.dev
  token-secret: CI_DASHBOARD_TOKEN
  # github-pages-specific:
  # repo: myorg/ci-dashboard
  # branch: gh-pages

publish:
  target: github-pages       # github-pages | r2 | none
  format: maven              # maven | npm | generic
  repo: myorg/packages       # target repo (github-pages)
  # r2-specific:
  # url: https://packages.myorg.com
  # token-secret: R2_PACKAGES_TOKEN
  repos: [core, api, engine] # what to publish (default: all)

overrides:
  legacy-service:
    pom: server/pom.xml
    skip_tests: true
    timeout: 60
```

### pipeline.yaml (topology — unchanged from casehub-all)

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
```

This format is already general — no build-tool references. Kept as-is.

## File-by-File Extraction Plan

### Repo Structure

```
overunity/
  action.yml                                # Marketplace entry point
  .github/
    workflows/
      reactor.yml                           # Reusable workflow (the product)
      ci-tests.yml                          # Infrastructure regression tests
    actions/
      build-level/action.yml                # Composite action (generalised)
  scripts/
    providers/                              # Build providers
      maven.sh                              #   Maven (full)
      npm.sh                                #   npm (stub for v1)
      gradle.sh                             #   Gradle (stub for v1)
      custom.sh                             #   Custom (reads overunity.yaml)
    backends/
      dashboard/                            # Dashboard backends
        cloudflare.sh                       #   Cloudflare KV operations
        github-pages.sh                     #   GitHub Pages JSON push
        none.sh                             #   No-op
        cloudflare/                         # Cloudflare Worker source
          worker/
            src/index.js
            wrangler.toml
            package.json
      publish/                              # Publish backends
        github-pages.sh                     #   Orphan push to repo
        r2.sh                               #   Upload to R2 Worker
        none.sh                             #   No-op
        r2/                                 # R2 Worker source
          worker/
            src/index.js
            wrangler.toml
            package.json
    compute-matrices.py                     # Topology → GitHub Actions matrices
    run-with-progress.sh                    # Self-healing build wrapper
    update-progress.sh                      # Dashboard reporter (delegates to backend)
    auto-retry.sh                           # Resume on failure
    init-dashboard.py                       # Dashboard init payload
    check-cycles.py                         # Dependency cycle detection
    check-pipeline-consistency.py           # Topology validation
    validate-cache.sh                       # Cache integrity checker
    verify-artifacts.sh                     # Pre-build artifact verification
    publish-packages.sh                     # Artifact publishing (delegates to backend)
    read-config.py                          # Parse overunity.yaml, resolve backends
  tests/
    test-ci-scripts.py                      # Regression tests
    fixtures/
      sample-pipeline.yaml                  # Test fixture
      sample-overunity.yaml                 # Test fixture
  CLAUDE.md
  README.md
  LICENSE
```

### Extraction Map

| casehub-all source | overunity target | Key changes |
|---|---|---|
| `.github/workflows/mvn-all.yml` | `.github/workflows/reactor.yml` | Add `workflow_call` trigger, read overunity.yaml, delegate to provider for setup/build/cache, remove casehub-specific secrets |
| `.github/actions/build-level/action.yml` | `.github/actions/build-level/action.yml` | Replace hardcoded `mvn install` with `provider_build_cmd`, replace `io/casehub` with configurable artifact group, replace `~/.casehub` with provider cache paths |
| `docs/compute-matrices.py` | `scripts/compute-matrices.py` | Move as-is — already general |
| `docs/compute-mvn-flags.sh` | `scripts/providers/maven.sh` | Becomes `provider_compute_flags` function inside Maven provider |
| `docs/run-with-progress.sh` | `scripts/run-with-progress.sh` | Remove JBoss Nexus blocking, source provider for healing rules instead of hardcoding, keep universal self-healing framework |
| `docs/update-progress.sh` | `scripts/update-progress.sh` | Remove hardcoded dashboard URL, read from overunity.yaml or env var |
| `docs/auto-retry.sh` | `scripts/auto-retry.sh` | Move as-is — already general |
| `docs/init-dashboard-full.py` | `scripts/init-dashboard.py` | Move as-is — already general |
| `docs/check-cycles.py` | `scripts/check-cycles.py` | Remove CSV file dependency, derive graph from pipeline.yaml |
| `docs/check-pipeline-consistency.py` | `scripts/check-pipeline-consistency.py` | Remove .gitmodules/CSV cross-checks, keep pipeline↔workflow validation |
| `docs/validate-cache.sh` | `scripts/validate-cache.sh` | Remove BOM completeness check (Maven-specific), keep ZIP integrity check, make cache path configurable |
| `docs/verify-artifacts.sh` | `scripts/verify-artifacts.sh` | Remove `io/casehub` hardcoding, use provider for artifact paths and validation |
| `docs/publish-packages.sh` | `scripts/publish-packages.sh` | Remove casehub-specific repo URLs, delegate upload to publish backend |
| `docs/publish-to-r2.sh` | `scripts/backends/publish/r2.sh` | Becomes R2 publish backend |
| `docs/worker/` | `scripts/backends/dashboard/cloudflare/worker/` | Move as-is — Cloudflare Worker for dashboard KV |
| `docs/r2/` | `scripts/backends/publish/r2/worker/` | Move as-is — Cloudflare Worker for R2 artifact hosting |
| `docs/test-ci-scripts.py` | `tests/test-ci-scripts.py` | Adapt for new structure, add provider + backend tests |
| (new) | `action.yml` | Marketplace entry point with branding |
| (new) | `scripts/read-config.py` | Parse overunity.yaml, resolve providers + backends |
| (new) | `scripts/providers/npm.sh` | Stub — setup-node, npm run build, node_modules cache |
| (new) | `scripts/providers/gradle.sh` | Stub — setup-java, gradle build, .gradle cache |
| (new) | `scripts/providers/custom.sh` | Read commands from overunity.yaml |
| (new) | `scripts/backends/dashboard/cloudflare.sh` | Dashboard ops via curl to Worker URL |
| (new) | `scripts/backends/dashboard/github-pages.sh` | Dashboard ops via JSON file + git push |
| (new) | `scripts/backends/dashboard/none.sh` | No-op stubs |
| (new) | `scripts/backends/publish/github-pages.sh` | Orphan push to packages repo |
| (new) | `scripts/backends/publish/none.sh` | No-op stubs |

### Workflow as Reusable Workflow

The reactor.yml uses `workflow_call` so callers can invoke it:

```yaml
on:
  workflow_call:
    inputs:
      config-path:
        type: string
        default: 'overunity.yaml'
      test_mode:
        type: string
        default: 'skip'
      resume_from:
        type: string
        default: ''
    secrets:
      DASHBOARD_TOKEN:
        required: false
```

The caller's CI file is minimal:

```yaml
name: CI
on: [push]
jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@v1
    with:
      config-path: overunity.yaml
    secrets: inherit
```

### action.yml (Marketplace Entry)

```yaml
name: 'Overunity'
description: 'Multi-repo CI orchestrator — parallel pipelines, self-healing, resume'
branding:
  icon: 'zap'
  color: 'orange'
inputs:
  config-path:
    description: 'Path to overunity.yaml'
    default: 'overunity.yaml'
runs:
  using: 'node20'
  main: 'dist/index.js'
```

The action.yml provides the Marketplace listing. The actual work happens
via the reusable workflow. The action's JS is a thin shim that tells
users to use the reusable workflow instead (or triggers it).

## Testing Strategy

Port casehub-all's 65 regression tests, adapted for the generalised structure:

1. **Pipeline topology tests** — no change needed, pipeline.yaml is the same
2. **Matrix computation tests** — no change, compute-matrices.py is unchanged
3. **Dashboard init tests** — no change, init-dashboard.py is unchanged
4. **Workflow consistency tests** — adapt for reactor.yml structure
5. **Provider tests** — new: verify each provider exports required functions
6. **Config parsing tests** — new: verify overunity.yaml → config vars
7. **Self-healing tests** — verify provider healing rules are sourced correctly
8. **Cross-file consistency** — adapt for new file paths

## What casehub-all Becomes

After overunity ships, casehub-all becomes a consumer:

```yaml
# casehub-all/.github/workflows/ci.yml
uses: mdproctor/overunity/.github/workflows/reactor.yml@v1
with:
  config-path: overunity.yaml
secrets: inherit
```

```yaml
# casehub-all/overunity.yaml
org: casehubio
build:
  provider: maven
  java-version: '22'
  base-modules: [parent, platform]
  artifact-group: io/casehub
pipeline: docs/pipeline.yaml
dashboard:
  backend: cloudflare
  url: https://casehub-ci-dashboard.casehub.workers.dev
  token-secret: CI_DASHBOARD_TOKEN
publish:
  target: r2
  format: maven
  url: https://packages.casehub.org
  token-secret: R2_PACKAGES_TOKEN
  repos: [platform, engine, work, ...]  # from publish.yaml
```

The casehub-specific pipeline.yaml, publish.yaml, and per-repo overrides
stay in casehub-all. Only the orchestration engine moves to overunity.

## Implementation Order

1. Create repo structure (dirs, action.yml, CLAUDE.md)
2. Extract read-config.py + overunity.yaml schema
3. Extract Maven provider (from compute-mvn-flags.sh + hardcoded commands)
4. Extract composite action (build-level/action.yml) with provider calls
5. Extract reactor.yml workflow with workflow_call
6. Extract all supporting scripts (self-healing, dashboard, retry, etc.)
7. Port and adapt regression tests
8. Stub npm/gradle/custom providers
9. Write sample overunity.yaml + pipeline.yaml fixtures
10. Verify casehub-all could consume this (manual check)
