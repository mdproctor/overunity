# Overunity

**More CI than you put in.**

Multi-repo CI orchestrator for GitHub Actions. Define your build topology
in YAML — get parallel pipelines, a live dashboard, artifact publishing,
self-healing, and push-based monitoring. Zero infrastructure cost.

**Website:** [mdproctor.github.io/overunity](https://mdproctor.github.io/overunity/) | **Docs:** [docs/](docs/)

## Quick Start

```bash
npx github:mdproctor/overunity setup
```

The wizard opens a browser checklist, asks which features you want
(dashboard, storage), handles authentication and Worker deployment,
then writes `overunity.yaml` and `.github/workflows/ci.yml`. Commit
and push.

**Manual path:** See [docs/getting-started.md](docs/getting-started.md)
for the two-file manual setup and per-language examples.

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
- **Eight extension points** -- providers, dashboard, publish, events, storage, counter, cache, health checks -- all drop-in folders with documented interfaces

## Status

**Beta.** Extracted from a production CI system orchestrating 30+ repos
with 90,000+ tests across an 8-level parallel pipeline. Battle-tested
across 100+ builds with 65+ regression tests.

## Documentation

**Guides** — task-oriented, start here:
- [Getting Started](docs/getting-started.md) — wizard setup and manual path
- [Add a dashboard](docs/guides/add-dashboard.md) — live CI progress view
- [Add storage](docs/guides/add-storage.md) — build history and analytics
- [Multi-repo pipeline](docs/guides/multi-repo.md) — dependency-aware parallel builds
- [Self-healing](docs/guides/self-healing.md) — how automatic repair works

**Reference** — exhaustive detail:
- [Configuration](docs/reference/configuration.md) — full overunity.yaml reference
- [Backends](docs/reference/backends.md) — dashboard, publish, events, storage, cache
- [Pipeline Format](docs/reference/pipeline-format.md) — topology file schema
- [Providers](docs/reference/providers.md) — build tool integration
- [Events](docs/reference/events.md) — event system, filters, OTel attributes
- [Self-Healing](docs/reference/self-healing.md) — healing rules and telemetry
- [Cache Policy](docs/reference/cache-policy.md) — caching across CI, mirror, and local layers
- [Health Checks](docs/reference/health-checks.md) — reactor.yml impact analysis, writing check plugins
- [Architecture](docs/reference/architecture.md) — system design and extension points

## License

Apache 2.0
