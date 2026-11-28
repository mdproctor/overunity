# Overunity

**More CI than you put in.**

Multi-repo CI orchestrator for GitHub Actions. Define your build topology in YAML — get parallel pipelines, a live dashboard, artifact publishing, self-healing, and push-based monitoring. Zero infrastructure cost.

**Website:** [mdproctor.github.io/overunity](https://mdproctor.github.io/overunity/) | **Docs:** [docs/](docs/)

## Quick Start

Add two files to your repo:

```yaml
# .github/workflows/ci.yml
name: CI
on: [push, workflow_dispatch]

permissions:
  contents: write
  packages: read
  actions: write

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
  provider: maven         # maven | npm | gradle | rust | dotnet | custom
  java-version: '22'
  base-modules: [parent, platform]
  artifact-group: io/myorg
pipeline: pipeline.yaml
```

Push. Overunity runs your build: parallel levels, self-healing, resume from failure.

## What you get

| Feature | How |
|---------|-----|
| **Parallel pipeline** | Dependency-aware levels, repos at same depth build simultaneously |
| **Self-healing** | Corrupt artifacts, CDN 429s, network failures — classified and repaired automatically |
| **Resume** | Per-repo resume with auto-detect — only rebuild what failed |
| **Auto-retry** | Transient failures trigger automatic resume builds (up to 2 retries) |
| **Live dashboard** | Real-time build visualization — per-repo status, test counts, timing, LOC |
| **6 build providers** | Maven, npm, Gradle, Rust, .NET, custom — each a drop-in folder |
| **Artifact publishing** | Verified-green snapshots to GitHub Pages or Cloudflare R2 |
| **Event system** | Subscribe to build/phase transitions — webhook push, KV poll, or GitHub Artifacts |
| **Test slicing** | Auto-distributes slow repo tests across parallel runners based on timing data |

## Architecture

```
┌──────────────────────────────────────────────────────────┐
│  Orchestration Layer (build-tool agnostic)                │
│  ─ topology engine (pipeline.yaml → parallel GitHub jobs) │
│  ─ self-healing (detect → classify → repair → retry)      │
│  ─ resume / auto-retry / concurrency gate                 │
│  ─ artifact flow between levels                           │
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

Four extension points, all drop-in folders. Adding a new provider or backend: create a folder, implement shell functions, set it in `overunity.yaml`.

### Backend strategies

| Strategy | Dashboard | Publish | Events | Cost | Setup |
|----------|-----------|---------|--------|------|-------|
| **cloudflare** | Worker + KV | R2 bucket | KV event log | Free tier | `npx wrangler deploy` |
| **github-pages** | JSON file on Pages | Orphan push repo | — | Free | Zero config |
| **webhook** | — | — | POST to URLs | Free | Subscriber config |
| **github-artifacts** | — | — | JSON artifact | Free | Zero config |
| **none** | Disabled | Disabled | Disabled | — | — |

## Configuration

```yaml
# overunity.yaml — full example
org: myorg
build:
  provider: maven
  java-version: '22'
  base-modules: [parent, platform]
  artifact-group: io/myorg
  extra-cache-path: ~/.mylibs        # additional cache path
  extra-cache-key: native-libs       # cache key for extra path
  extra-warm-commands:                # project-specific dep resolution
    - mvn com.diffplug.spotless:spotless-maven-plugin:3.4.0:apply -f engine/pom.xml

pipeline: pipeline.yaml

dashboard:
  backend: cloudflare
  url: https://my-dashboard.workers.dev
  token-secret: CI_DASHBOARD_TOKEN

publish:
  target: github-pages
  format: maven
  repo: myorg/packages
  repos: [core, api, engine]

events:
  backend: webhook
  subscribers:
    - name: failure-alert
      url: https://my-webhook.example.com
      filter: "*.failure"
```

See [docs/configuration.md](docs/configuration.md) for the full reference.

## Status

**Beta.** Extracted from [casehub-all](https://github.com/casehubio/casehub-all), a production CI system orchestrating 30+ repos with 90,000+ tests across an 8-level parallel pipeline. Battle-tested across 100+ builds with 65+ regression tests.

### What's built

- [x] Build-tool-agnostic orchestration engine
- [x] 6 build providers (Maven, npm, Gradle, Rust, .NET, custom)
- [x] 3 dashboard backends (Cloudflare, GitHub Pages, none)
- [x] 3 publish backends (GitHub Pages, R2, none)
- [x] 4 event backends (Cloudflare KV, webhook, GitHub Artifacts, none)
- [x] Self-healing with auto-retry and upstream source detection
- [x] Auto-distributed test slicing with timing-based rebalancing
- [x] Reusable workflow — consumers add 2 files
- [x] Website with docs at [mdproctor.github.io/overunity](https://mdproctor.github.io/overunity/)

### Roadmap

- [ ] `npx overunity init` — CLI to scan org, generate config
- [ ] GitHub Marketplace listing (v1 tag)
- [ ] Auto-discovery: scan org repos, infer dependency graph
- [ ] S3/AWS backend
- [ ] Provider-specific healing hooks (`provider_healing_rules`)

## Documentation

- [Getting Started](docs/getting-started.md) — 3-file setup with examples for 5 languages
- [Configuration](docs/configuration.md) — full overunity.yaml reference
- [Pipeline Format](docs/pipeline-format.md) — topology file reference
- [Providers](docs/providers.md) — build tool integration guide
- [Backends](docs/backends.md) — dashboard, publish, and events
- [Self-Healing](docs/self-healing.md) — how automatic repair works
- [Architecture](docs/architecture.md) — system design and extension points

## License

Apache 2.0
