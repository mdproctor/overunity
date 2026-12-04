# Overunity

**More CI than you put in.**

Multi-repo CI orchestrator for GitHub Actions. Define your build topology
in YAML — get parallel pipelines, a live dashboard, artifact publishing,
self-healing, and push-based monitoring. Zero infrastructure cost.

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

Push. Overunity runs your build: parallel levels, self-healing, resume
from failure.

## Features

- **Parallel pipelines** -- dependency-aware levels, repos at the same depth build simultaneously
- **Self-healing** -- corrupt artifacts, CDN failures, network errors -- classified and repaired automatically via declarative rule engine
- **Resume + auto-retry** -- restart from the failed level, skip what already passed, up to 2 automatic retries
- **Live dashboard** -- real-time build visualization with per-repo status, test counts, timing, health score gauge
- **6 build providers** -- Maven, npm, Gradle, Rust, .NET, custom -- each a drop-in folder with shell functions
- **Artifact publishing** -- verified-green snapshots to GitHub Pages or Cloudflare R2, provider-delegated format
- **Event system** -- subscribe to build/phase transitions via webhook, Cloudflare KV, or GitHub Artifacts, with OTel semantic convention attributes
- **Test slicing** -- auto-distributes slow repo tests across parallel runners based on timing data
- **Build history** -- Turso storage for structured build data, flaky test tracking, healing effectiveness
- **Health score** -- composite CI health metric from pass rate, healing success, time stability, flakiness
- **Maven mirror** -- Cloudflare Worker caching proxy eliminates Maven Central 429 rate-limit errors
- **PR annotations** -- build results posted as PR comments with historical comparison
- **Seven extension points** -- providers, dashboard, publish, events, storage, counter, cache -- all drop-in folders with documented interfaces

## Status

**Beta.** Extracted from a production CI system orchestrating 30+ repos
with 90,000+ tests across an 8-level parallel pipeline. Battle-tested
across 100+ builds with 65+ regression tests.

## Documentation

- [Getting Started](docs/getting-started.md) -- setup with examples for 5 languages
- [Configuration](docs/configuration.md) -- full overunity.yaml reference with OTel conventions
- [Pipeline Format](docs/pipeline-format.md) -- topology file reference
- [Providers](docs/providers.md) -- build tool integration
- [Backends](docs/backends.md) -- dashboard, publish, events, storage, counter, and cache backends
- [Events](docs/events.md) -- event system, filters, OTel attributes, watch-events.sh
- [Self-Healing](docs/self-healing.md) -- declarative healing rules and telemetry
- [Cache Policy](docs/cache-policy.md) -- caching rules across CI, mirror, and local layers
- [Architecture](docs/architecture.md) -- system design and extension points

## License

Apache 2.0
