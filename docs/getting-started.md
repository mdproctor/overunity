# Getting Started

Overunity gives any GitHub Actions project self-healing builds, live
dashboards, health scoring, and PR annotations. It works for a single
repo or scales to orchestrate hundreds with dependency-aware parallelism.
Runs on free GitHub Actions runners. Zero infrastructure cost.

## Prerequisites

- A GitHub repo with a build tool (Maven, npm, Gradle, Rust/Cargo, .NET, or custom)
- GitHub Actions enabled

## Quick Start — Single Repo

Two files. Push. Done.

### 1. The workflow file

```yaml
# .github/workflows/ci.yml
name: CI
on: [push, pull_request, workflow_dispatch]

permissions:
  contents: write
  packages: read
  actions: write
  pull-requests: write
  checks: write

jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
    secrets: inherit
```

The `permissions` block is required — the reactor needs write access
for artifact management and `pull-requests: write` / `checks: write`
for PR annotations. If your dashboard/publish secrets have different
names than `DASHBOARD_TOKEN` and `GH_PAT`, map them explicitly instead
of using `secrets: inherit`
(see [configuration.md](configuration.md#secrets)).

**Troubleshooting:** If your workflow fails with `startup_failure` (zero
jobs, no error message), run the consumer validation check:

```bash
python3 scripts/check-consumer.py --consumer .github/workflows/ci.yml
```

This catches permissions mismatches, unknown inputs, and other issues
that GitHub reports as opaque startup failures.

### 2. The config file

```yaml
# overunity.yaml
build:
  provider: maven
  java-version: '22'
```

That's it. Push these two files and you get self-healing builds,
auto-repair of infrastructure failures, and resume from failure.
Add optional features as you need them — dashboard, health scoring,
caching mirror — each is one line in the config.

## Cascade — Trigger Downstream Repos

When repo A depends on repo B, a successful build of B should trigger A.
Overunity handles this with cascade propagation — no registry publish needed.

### 1. Add cascade targets to the upstream repo

```yaml
# overunity.yaml (in repo B — the upstream)
build:
  provider: maven
  java-version: '22'

propagation: eager

cascade:
  - myorg/repo-a
  - myorg/repo-c
```

### 2. Add cascade trigger to downstream workflows

```yaml
# .github/workflows/ci.yml (in repo A — the downstream)
name: CI
on:
  push:
    branches: [main]
  pull_request:
  repository_dispatch:
    types: [cascade]
  workflow_dispatch:
    inputs:
      build_mode:
        type: choice
        options: [full, compile]
        default: full

permissions:
  contents: write
  packages: read
  actions: write
  pull-requests: write
  checks: write

jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      build_mode: ${{ github.event.client_payload.build_mode || inputs.build_mode || 'full' }}
      source_run_id: ${{ github.event.client_payload.source_run_id || '' }}
      source_repository: ${{ github.event.client_payload.source_repository || '' }}
    secrets:
      GH_PAT: ${{ secrets.GH_PAT }}
```

### 3. Configure the GH_PAT secret

Cascade dispatch requires a Personal Access Token with `repo` scope
(classic PAT) to trigger workflows on other repos. Set it on **every
repo in the cascade chain**:

```bash
# Get your CLI token (or use any PAT with repo scope)
TOKEN=$(gh auth token)

# Set on all repos in the cascade
for repo in myorg/repo-a myorg/repo-b myorg/repo-c; do
  gh secret set GH_PAT --repo $repo --body "$TOKEN"
done
```

**Important:** `secrets: inherit` does NOT reliably forward secrets
through `workflow_call`. Always pass `GH_PAT` explicitly:

```yaml
secrets:
  GH_PAT: ${{ secrets.GH_PAT }}
```

### How it works

1. Repo B builds successfully
2. Finalize dispatches `repository_dispatch` to repo A with the run ID
3. Repo A downloads B's build artifacts directly (seconds, not minutes)
4. Repo A builds against B's fresh artifacts — no registry needed

The cascade chains naturally: B → A → downstream of A → ...

### Propagation modes

| Mode | Behavior |
|------|----------|
| `single` (default) | Build this repo only, no cascade |
| `eager` | Trigger downstream repos immediately on success |

## Shared Dependencies — Individual Repos in a Pipeline Ecosystem

When individual repos depend on SNAPSHOT artifacts from a pipeline build
(e.g. a shared parent POM or platform library), `mvn install` on a cold
CI runner fails because the dependency isn't on Maven Central — it's only
built from source in the pipeline.

**`cache-source`** solves this: individual repos download the pipeline's
warm cache artifact on cache miss, getting all dependencies in ~30 seconds
instead of failing.

```yaml
# overunity.yaml (in any repo that depends on the pipeline's artifacts)
build:
  provider: maven
  java-version: '22'
  cache-source: myorg/my-pipeline-repo
```

### How it works

1. **Pipeline build** (e.g. `myorg/my-pipeline-repo`): builds all repos
   from source. The warm cache job saves all resolved dependencies —
   including parent POMs and platform libraries — as a build artifact.

2. **Individual repo build**: on `actions/cache` miss, downloads the
   warm cache artifact from the pipeline repo's latest successful run.
   All deps are pre-resolved — the build starts immediately.

3. **On cache hit**: skips the download — `actions/cache` already has
   everything from a previous run.

### When you need it

- Your repos inherit from a parent POM that isn't published to a registry
- Your repos depend on SNAPSHOT artifacts that only exist in the pipeline
- Your individual repo CI fails with "Could not find artifact" on a cold cache

### Without `cache-source`

Individual repos resolve dependencies from:
1. `actions/cache` (repo-scoped, expires after 7 days of inactivity)
2. Maven Central / npm registry (only has published releases)
3. GitHub Packages (if configured — requires explicit publishing)

If the cache is cold and the dep isn't on a public registry, the build fails.


## Scaling Up — Multiple Repos

When your project spans multiple repos, add a `pipeline.yaml` to
define dependency levels:

```yaml
# pipeline.yaml
levels:
  - id: L0
    stacks:
      - [shared-lib]

  - id: L1
    resume: true
    stacks:
      - [service-a, service-b]
      - [service-c]

  - id: L2
    stacks:
      - [app-x, app-y]
```

Point your config at it:

```yaml
# overunity.yaml
org: myorg
build:
  provider: maven
  java-version: '22'
  base-modules: [parent, platform]
  artifact-group: io/myorg
pipeline: pipeline.yaml
```

Overunity runs the build: L0 first, then L1 (service-a+b and service-c
in parallel), then L2 after L1 succeeds.

## Examples by Language

### Maven/Java

```yaml
# overunity.yaml
org: myorg
build:
  provider: maven
  java-version: '22'
  base-modules: [parent, platform]
  artifact-group: io/myorg
pipeline: pipeline.yaml
```

### TypeScript/npm

```yaml
# overunity.yaml
org: myorg
build:
  provider: npm
  node-version: '22'
  base-modules: [shared]
pipeline: pipeline.yaml
```

### Rust

```yaml
# overunity.yaml
org: myorg
build:
  provider: rust
pipeline: pipeline.yaml
```

### .NET/C#

```yaml
# overunity.yaml
org: myorg
build:
  provider: dotnet
  base-modules: [shared-lib]
  artifact-group: MyOrg
pipeline: pipeline.yaml
```

### Gradle

```yaml
# overunity.yaml
org: myorg
build:
  provider: gradle
  java-version: '21'
  base-modules: [platform]
  artifact-group: com/myorg
pipeline: pipeline.yaml
```

## Complete Quickstart: Node.js/TypeScript

A multi-repo TypeScript project with shared libraries and dependent services.

### Project structure

```
my-org/                      ← parent repo with submodules
├── .github/workflows/ci.yml ← one-liner workflow
├── overunity.yaml           ← config
├── pipeline.yaml            ← topology
├── shared-types/            ← submodule: shared TypeScript types
├── core-lib/                ← submodule: core business logic
├── api-gateway/             ← submodule: Express/Fastify API
├── worker-service/          ← submodule: background job processor
└── web-app/                 ← submodule: React/Next.js frontend
```

### overunity.yaml

```yaml
org: my-org
build:
  provider: npm
  node-version: '22'
  base-modules: [shared-types]
pipeline: pipeline.yaml
```

### pipeline.yaml

```yaml
levels:
  - id: L0
    stacks:
      - [shared-types]        # build first — everything depends on this

  - id: L1
    resume: true
    stacks:
      - [core-lib]            # depends on shared-types

  - id: L2
    resume: true
    stacks:
      - [api-gateway, worker-service]  # parallel — both depend on core-lib
      - [web-app]                      # parallel — depends on shared-types

```

### What happens on push

1. **L0**: `npm install && npm run build` in `shared-types/`
2. **L1**: `npm install && npm run build` in `core-lib/` (uses L0 artifacts)
3. **L2**: three repos build in parallel across two runners

If `api-gateway` fails due to a network error, overunity repairs and retries.
If the retry fails, the next push resumes from L2 — L0 and L1 are skipped.

## Complete Quickstart: Rust

A Cargo workspace split across repos.

### overunity.yaml

```yaml
org: my-org
build:
  provider: rust
pipeline: pipeline.yaml
```

### pipeline.yaml

```yaml
levels:
  - id: L0
    stacks:
      - [common-crate]

  - id: L1
    resume: true
    stacks:
      - [auth-service, storage-service]
      - [cli-tool]
```

Each repo runs `cargo build` then `cargo test`. No `artifact-group`
or `base-modules` needed — Cargo resolves dependencies via `Cargo.toml`.

## Dashboard Setup Tiers

Overunity's dashboard and observability stack is optional and modular.
Start with zero infrastructure and add layers as needed.

---

### Tier 1 — Pure GitHub (zero external infrastructure)

No sign-ups. No deployments. Everything runs on GitHub.

**What you get:** A dashboard at `https://yourorg.github.io/ci-dashboard/`
that shows the latest completed build — pipeline visualization, phase status,
test counts, build history. Updates after each build finishes (not live).

**overunity.yaml:**

```yaml
build:
  provider: maven         # or npm, gradle, rust, dotnet, custom
  java-version: '22'

dashboard:
  backend: github-pages
  repo: yourorg/ci-dashboard    # create this repo first; can be private

events:
  backend: github-artifacts     # event log uploaded as artifact per build
```

**GitHub Actions workflow:**

```yaml
# .github/workflows/ci.yml
name: CI
on: [push, pull_request, workflow_dispatch]

permissions:
  contents: write
  packages: read
  actions: write
  pull-requests: write
  checks: write

jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
    secrets: inherit
```

**GitHub secrets required:**

| Secret | Value |
|--------|-------|
| `GH_PAT` | Personal Access Token with `repo` + `workflow` scopes |

**Setup steps:**
1. Create `yourorg/ci-dashboard` on GitHub
2. Settings → Pages → Source: "Deploy from a branch" → Branch: `gh-pages`
3. Add `GH_PAT` secret to your project repo
4. Add both files above, push — first build publishes the dashboard

**Dashboard URL:** `https://yourorg.github.io/ci-dashboard/`

---

### Tier 2 — Add Cloudflare (live updates during builds)

Adds a Cloudflare Worker as a real-time state store. The dashboard now
updates as each phase completes rather than waiting for the build to finish.

**What it adds:**
- Live build progress (~1s latency)
- In-build event log
- Event subscriptions for LLMs and webhooks

**Additional overunity.yaml:**

```yaml
dashboard:
  backend: cloudflare
  url: https://your-ci-dashboard.workers.dev
  token-secret: CI_DASHBOARD_TOKEN

events:
  backend: cloudflare-kv    # optional: adds real-time event query
```

**Additional secret:**

| Secret | Value |
|--------|-------|
| `CI_DASHBOARD_TOKEN` | Write token you create during Worker setup |

**Setup:** See [backends.md → Cloudflare Dashboard Backend](backends.md#cloudflare-backend) for Worker deployment steps.

---

### Tier 3 — Add Turso (historical data and analytics)

Adds a SQL-backed history store. Unlocks trend analysis, DORA metrics,
flaky test tracking, healing effectiveness panels, and build health scores.

**What it adds:**
- Build history (unlimited, stored in Turso free tier)
- DORA metrics (lead time, change failure rate, deployment frequency)
- Flaky test detection and tracking
- Self-healing effectiveness trends
- Build health score (composite metric, 7-day window)

**Additional overunity.yaml:**

```yaml
storage:
  backend: turso
  url: https://your-storage-worker.workers.dev
  token-secret: STORAGE_TOKEN

health:
  window: 7    # days for health score calculation

counter:
  backend: upstash    # optional: adds sparkline charts on dashboard
  url: https://your-counter.workers.dev
  token-secret: COUNTER_TOKEN
```

**Additional secrets:**

| Secret | Value |
|--------|-------|
| `STORAGE_TOKEN` | Write token for Turso Worker |
| `COUNTER_TOKEN` | REST token for Upstash (if using counter) |

**Setup:** See [backends.md → Storage Backends](backends.md#storage-backends) for Turso Worker deployment steps.

---

## Per-Repo Overrides

Most repos follow the provider's conventions — a Maven project has
`pom.xml` at the root, an npm project has `package.json`, etc. When a
repo breaks convention, override it in `pipeline.yaml`:

```yaml
# pipeline.yaml
levels:
  - id: L3
    build-file:
      my-service: my-service/server/pom.xml     # non-standard build file location
    extra-args:
      my-service: "-pl api -am"                 # only build specific modules
    stacks:
      - [my-service]
```

Or set a global override in `overunity.yaml` for a repo that always
uses a non-standard path:

```yaml
# overunity.yaml
overrides:
  my-service:
    build-file: server/pom.xml
    timeout: 60
```

Overrides work for any provider — the orchestration resolves the build
file path and passes it to the provider. The provider knows how to use
it with its build tool (`mvn -f`, `npm --prefix`, `cargo --manifest-path`,
etc.).

## PR-Triggered Builds

Overunity's reactor is a reusable workflow (`workflow_call`), so PR
triggers live in your caller workflow. When the caller triggers on
`pull_request`, the reactor auto-detects the PR number from
`github.event.pull_request.number` and posts build results as a PR
comment — no extra configuration needed.

### Basic setup

Add `pull_request` to your workflow triggers (shown in the Quick Start
example above):

```yaml
on: [push, pull_request, workflow_dispatch]
```

### With path filters

Skip builds on docs-only changes:

```yaml
on:
  push:
    branches: [main]
  pull_request:
    paths-ignore:
      - 'docs/**'
      - '*.md'
      - 'LICENSE'
  workflow_dispatch:
```

### Skipping publish on PR builds

By default, the reactor publishes artifacts when `publish.target` is
configured. To skip publishing on PR builds, pass `build_mode: compile`:

```yaml
jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
      build_mode: ${{ github.event_name == 'pull_request' && 'compile' || 'full' }}
    secrets: inherit
```

This runs a compile-only build on PRs (fast feedback, no publish) and
a full build on push to main.

### Manual PR number override

For workflows where the PR number isn't auto-detected (e.g. push
triggers for a branch with an open PR), pass it explicitly:

```yaml
jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
      pr_number: '42'
    secrets: inherit
```

### Permissions for PR annotations

PR annotations require `pull-requests: write` and `checks: write`
in the caller workflow's `permissions` block. Without these, the
build runs normally but the PR comment is silently skipped.

## Optional Features

Add these sections to `overunity.yaml` to enable more features:

```yaml
# Live dashboard — real-time build visualization
dashboard:
  backend: cloudflare
  url: https://my-dashboard.workers.dev
  token-secret: CI_DASHBOARD_TOKEN

# Artifact publishing — verified-green snapshots
publish:
  target: github-pages
  repo: myorg/packages

# Event system — push-based monitoring for LLM agents
events:
  backend: webhook
  subscribers:
    - name: failure-alert
      url: https://my-webhook.example.com
      filter: "*.failure"

# Build history and analytics
storage:
  backend: turso
  url: https://my-storage.workers.dev
  token-secret: STORAGE_TOKEN

# Counter — sparkline metrics for dashboard
counter:
  backend: upstash
  url: https://my-counter.workers.dev
  token-secret: COUNTER_TOKEN

# CI health score — composite metric (uses storage data)
health:
  window: 7
  thresholds:
    green: 80
    yellow: 60
```

See [configuration.md](configuration.md) for the full reference.

## What You Get

| Feature | How |
|---------|-----|
| Parallel pipeline | Repos at the same dependency depth build simultaneously |
| Self-healing | Corrupt artifacts, CDN failures, network errors — classified and repaired automatically |
| Resume | Restart from the failed level — skip everything that already passed |
| Auto-retry | Transient failures trigger an automatic resume build (up to 2 retries) |
| Live dashboard | Real-time build visualization with per-repo status, test counts, timing |
| Artifact publishing | Verified-green snapshots to GitHub Pages or R2 |
| Event system | Subscribe to build/phase events — webhook push or poll-based |
| Build history | Turso or no-op — structured build data, flaky test tracking, healing stats. See [turso-storage.md](turso-storage.md) for setup. |
| Health score | Composite CI health metric from pass rate, healing, stability, flakiness |
| PR annotations | Build results posted as PR comments with historical comparison |
| Maven artifact store | Three-layer resolution (local → Worker → Google mirror → Central) eliminates 429 rate-limit errors |

## Build Modes

| Mode | What it does |
|------|-------------|
| `dry` | Validate pipeline structure only (~4 min) |
| `compile` | Compile, skip tests (~25 min) — **default** |
| `test` | Test only, reuse cached compile (~40-60 min) |
| `full` | Compile + test (~60-90 min) |

Pass `build_mode` as an input to the reusable workflow:

```yaml
jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      build_mode: full
    secrets: inherit
```

### Compile→Test Workflow

For faster CI cycles, compile first, then test against cached artifacts:

```bash
# 1. Compile only
gh workflow run ci.yml -f build_mode=compile
# 2. If green, run tests (uses cached artifacts)
gh workflow run ci.yml -f build_mode=test
```

Automate this with a second workflow that triggers on compile success:

```yaml
# .github/workflows/ci-test.yml
name: CI Tests
on:
  workflow_run:
    workflows: ["CI"]
    types: [completed]

jobs:
  test:
    if: >
      github.event.workflow_run.conclusion == 'success' &&
      github.event.workflow_run.head_branch == github.event.repository.default_branch
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      build_mode: test
      source_run_id: ${{ github.event.workflow_run.id }}
    secrets: inherit
```

**Important:** Pin the checkout to the compile build's commit so tests
run against the same code that was compiled:

```yaml
# In your ci-test.yml, before the reactor call:
- uses: actions/checkout@v4
  with:
    ref: ${{ github.event.workflow_run.head_sha }}
```

## Next Steps

- [Configuration Reference](configuration.md) — all overunity.yaml options
- [Pipeline Format](pipeline-format.md) — topology file reference
- [Providers](providers.md) — build tool integration
- [Backends](backends.md) — dashboard, publish, and events
- [Self-Healing](self-healing.md) — how automatic repair works
- [Architecture](architecture.md) — how the system is built
- [Cache Policy](cache-policy.md) — caching rules across all layers
