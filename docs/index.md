# Overunity

**Self-healing CI orchestrator for GitHub Actions.**

Multi-repo dependency-aware pipelines, live dashboards, automatic repair, and resume from failure. Runs entirely on GitHub Actions free runners. Zero infrastructure cost.

```bash
npx github:mdproctor/overunity setup
```

Or see the [Getting Started guide](getting-started.md) for manual setup.

## What you get

- **Parallel pipelines** — dependency-aware levels, repos at the same depth build simultaneously
- **Self-healing** — corrupt artifacts, CDN failures, network errors classified and repaired automatically
- **Resume + auto-retry** — restart from the failed level, skip what already passed
- **Live dashboard** — real-time build visualization on Cloudflare or GitHub Pages
- **8 extension points** — providers, dashboard, publish, events, storage, counter, cache, health checks

## Quick start

Two files. Push. Done.

```yaml
# .github/workflows/ci.yml
jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
    secrets: inherit
```

```yaml
# overunity.yaml
build:
  provider: maven
  java-version: '22'
```
