# Getting Started

## Guided setup (recommended)

Run the setup wizard from your project root:

```bash
npx github:mdproctor/overunity setup
```

The wizard opens a browser checklist, asks a few questions (build
tool, optional dashboard, optional storage), then handles authentication,
Worker deployment, and config file generation automatically. When it
finishes, two files are ready to commit:

- `overunity.yaml` — your build configuration
- `.github/workflows/ci.yml` — the CI workflow

Commit and push. Done.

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
    secrets: inherit
```

### 2. Config file

The minimum is two lines:

```yaml
# overunity.yaml
build:
  provider: maven   # maven | npm | gradle | rust | dotnet | custom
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
  provider: npm
  node-version: '22'
pipeline: pipeline.yaml
```

```yaml
# With dashboard and storage
org: myorg
build:
  provider: maven
  java-version: '22'
pipeline: pipeline.yaml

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

## Troubleshooting startup failures

If your workflow fails with `startup_failure` (zero jobs, no error
message), run:

```bash
python3 scripts/check-consumer.py --consumer .github/workflows/ci.yml
```

This catches permission mismatches and unknown inputs that GitHub
reports as opaque startup failures.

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
