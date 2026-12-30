# Getting Started

## Guided setup (recommended)

Run the setup wizard from your project root (or any empty directory for a new multi-repo pipeline):

```bash
npx github:mdproctor/overunity setup
```

The wizard asks about your build tool, optional dashboard and storage backends, and whether you need a multi-repo pipeline. For a **single repo**, it writes two files ready to commit:

- `overunity.yaml` — build configuration
- `.github/workflows/ci.yml` — CI workflow

For a **multi-repo pipeline**, the wizard also asks for:
- An orchestration repo name (e.g. `myorg/myproject-all`) — created on GitHub automatically
- A local path for the repo
- Target repos to include (one per line)
- Maven/Gradle artifact group (e.g. `org/kie`) — required for correct slice analysis
- Cross-org support: target repos and the orchestration repo can be in different orgs

It then creates the GitHub repo, adds target repos as submodules, runs a **slice analysis** to show projected build time reduction and lets you tune the slice count, writes `overunity.yaml`, `docs/pipeline.yaml`, and `.github/workflows/ci.yml`, then commits and pushes. The pipeline is live when setup exits.

**Prerequisites:** `gh` CLI (authenticated) for repo creation. Without `gh`, the wizard walks you through manual repo creation.

---

## Manual setup

Prefer to do it by hand? Two files, then push.

### 1. CI workflow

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
    secrets:
      GH_PAT: ${{ secrets.GH_PAT }}
      DASHBOARD_TOKEN: ${{ secrets.DASHBOARD_TOKEN }}
```

### 2. Config file

The minimum is two lines:

```yaml
# overunity.yaml
build:
  provider: maven   # maven | npm | pnpm | gradle | rust | dotnet | custom
```

That gets you self-healing builds, auto-repair, and resume from failure.

**Common starting configs:**

```yaml
# Single repo — Java/Maven
build:
  provider: maven
  java-version: '22'
```

```yaml
# Multi-repo — with pipeline topology
org: myorg
build:
  provider: maven
  java-version: '22'
  artifact-group: io/myorg   # required for slice dependency analysis
pipeline: docs/pipeline.yaml
```

> **Maven BOM note:** If your project uses BOM POMs (`<dependencyManagement><scope>import</scope>`)
> or shared parent POMs, add them to `base-modules`. Without this, parallel builds can hit a
> POM initialization race causing mysterious "Could not resolve" failures at startup.
> See the [configuration reference](reference/configuration.md#maven-bom-and-the-initialization-race).
>
> If your BOMs live inside a **Git submodule**, use `extra-warm-commands` instead — it lets you
> init the submodule and run `mvn install` before the parallel build starts, in a single
> warm-cache step. `extra-warm-commands` failures surface immediately (the warm-cache job fails),
> so there is no silent degradation. Any command that is optional should end with `|| true`.

```yaml
# With dashboard and storage
org: myorg
build:
  provider: maven
  java-version: '22'
pipeline: docs/pipeline.yaml

dashboard:
  backend: cloudflare
  url: https://your-ci-dashboard.workers.dev
  token-secret: CI_DASHBOARD_TOKEN

storage:
  backend: turso
  url: https://your-storage-worker.workers.dev
  token-secret: TURSO_TOKEN
```

---

## Required secret: GH_PAT

After setup, add `GH_PAT` as a repository secret before triggering a build:

```bash
gh secret set GH_PAT --repo <your-org/your-repo>
```

**Required scopes:** `repo`, `workflow`, `read:packages`

**Why it's needed:**

| Use case | Scope needed |
|----------|-------------|
| Maven dependencies hosted on GitHub Packages | `read:packages` |
| Cross-org reusable workflow calls (`secrets: inherit` only works within the same org) | `repo`, `workflow` |
| Cross-repo artifact downloads (cascade builds, `cache-source`) | `repo` |
| Pushing to `gh-pages` branch for the dashboard | `repo` |

**Without it:** Maven downloads from GitHub Packages fail with 403, cross-org pipelines won't authenticate, and dashboard pushes may fail.

The setup wizard reminds you to set this when it finishes. If you used manual setup, set it now before your first push.

---

## Troubleshooting startup failures

If your workflow fails with `startup_failure` (zero jobs, no error
message), run:

```bash
python3 scripts/check-consumer.py --consumer .github/workflows/ci.yml
```

This catches permission mismatches and unknown inputs that GitHub
reports as opaque startup failures.

**Analysing reactor.yml changes:**

```bash
python3 scripts/check-reactor-impact.py --base=HEAD~1
```

Runs all registered health checks comparing the previous `reactor.yml` to the current one. Reports structural changes (level dependencies, concurrency, timeouts) and estimates their wall-clock impact. Use `--repo=<org/name> --runs=5` to fetch real timing data from recent GitHub Actions runs.

---

## Ad-hoc cascade (multi-repo without a reactor)

For ecosystems where each repo has its own CI but successful builds
should trigger downstream repos, use `propagation: dag`. Cascade
targets are auto-derived from a dependency topology — no manual
target lists to maintain.

### 1. Generate the topology

From your multi-repo checkout:

```bash
python3 scripts/generate-topology.py \
  --repos-dir /path/to/all-repos \
  --group-id io.myorg \
  --output docs/adhoc-topology.yaml
```

This walks POM dependencies and produces a `pipeline.yaml` with
levels derived from the actual dependency graph.

### 2. Commit the topology to your orchestration repo

```bash
# In your *-all repo (the one with submodules)
git add docs/adhoc-topology.yaml
git commit -m "feat: add POM-derived cascade topology"
git push
```

### 3. Configure each repo

Add to each repo's `overunity.yaml`:

```yaml
propagation: dag
cascade-source: myorg/myproject-all
cascade-pipeline: docs/adhoc-topology.yaml
```

When a repo's CI succeeds, overunity fetches the topology, finds the
repo's direct dependents, and dispatches only to those — not every
downstream repo.

### 4. Regenerate when dependencies change

```bash
python3 scripts/generate-topology.py \
  --repos-dir /path/to/all-repos \
  --group-id io.myorg \
  --output docs/adhoc-topology.yaml
git commit -am "chore: regenerate cascade topology"
git push
```

---

## Add more features

| I want… | Guide |
|---------|-------|
| A live CI dashboard | [guides/add-dashboard.md](guides/add-dashboard.md) |
| Build history and analytics | [guides/add-storage.md](guides/add-storage.md) |
| Multiple repos in one pipeline | [guides/multi-repo.md](guides/multi-repo.md) |
| To understand self-healing | [guides/self-healing.md](guides/self-healing.md) |

## Full reference

| Topic | Reference |
|-------|-----------|
| All `overunity.yaml` options | [reference/configuration.md](reference/configuration.md) |
| Dashboard, storage, event backends | [reference/backends.md](reference/backends.md) |
| Build providers | [reference/providers.md](reference/providers.md) |
| `pipeline.yaml` format | [reference/pipeline-format.md](reference/pipeline-format.md) |
| Self-healing internals | [reference/self-healing.md](reference/self-healing.md) |
| Architecture | [reference/architecture.md](reference/architecture.md) |
| Cache policy | [reference/cache-policy.md](reference/cache-policy.md) |
| Event system | [reference/events.md](reference/events.md) |
| Health checks & impact analysis | [reference/health-checks.md](reference/health-checks.md) |
| Scripts & tools | [reference/scripts.md](reference/scripts.md) |
