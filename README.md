# Overunity

**More CI than you put in.**

Multi-repo CI orchestrator for GitHub Actions. Define your build topology in YAML — get parallel pipelines, a live dashboard, artifact publishing, self-healing, and push-based monitoring. Zero infrastructure cost.

## What it does

You have 10, 20, 50 repos with dependencies between them. You need to know they all compile and pass tests together. Enterprise CI systems (TeamCity, Bamboo, CircleCI) charge per-seat or per-minute for this. Overunity does it on free GitHub Actions runners.

```yaml
# overunity.yaml — the only file you write
org: myorg
```

Everything else is discovered automatically:
- **Repos** — scans your GitHub org
- **Dependencies** — parses POMs / package.json
- **Build order** — topological sort into parallel levels
- **Test slicing** — auto-splits slow repos based on historical timing
- **Rebalancing** — adjusts slice boundaries after each build to equalize wall clock

### What you get

| Feature | How |
|---------|-----|
| **Parallel pipeline** | Dependency-aware levels, repos at the same depth build simultaneously |
| **Live dashboard** | Real-time build visualization — per-repo status, test counts, timing, LOC |
| **Resume** | Per-repo resume with auto-detect — only rebuild what failed |
| **Self-healing** | Corrupt JARs, CDN 429s, timeouts — classified and repaired automatically |
| **Artifact publishing** | Verified-green snapshots to GitHub Pages (no auth, no cost) |
| **Push monitoring** | Event system — subscribe to build/phase transitions, wake on failure |
| **Regression tests** | Auto-generated infrastructure tests run on every push |

### Overrides only

The config file is for exceptions, not declarations:

```yaml
org: myorg
overrides:
  legacy-service:
    pom: server/pom.xml      # non-standard POM path
    skip_tests: true          # exclude from test runs
  monolith:
    timeout: 60               # needs more than the default 30 min

dashboard:
  strategy: github-pages      # or: cloudflare-worker, s3, none

publish:
  strategy: github-pages      # or: r2, nexus, artifactory, none
  repos: [core, api, engine]  # what to publish (default: all)
```

## Architecture

```
overunity.yaml          → topology config (overrides only, rest auto-discovered)
    ↓
scan + resolve          → dependency graph from actual POM/package.json files
    ↓
pipeline.yaml           → generated build topology (levels, stacks, test slices)
    ↓
workflow.yml            → GitHub Actions workflow (data-driven from pipeline.yaml)
    ↓
composite action        → shared build steps (compile, test, upload, dashboard)
    ↓
dashboard               → live visualization (pluggable backend)
    ↓
publish                 → verified-green artifacts (pluggable target)
```

### Backend strategies

| Strategy | Dashboard | Publish | Events | Cost | Setup |
|----------|-----------|---------|--------|------|-------|
| **github-pages** | JSON file on Pages | Orphan push repo | Polling JSON | Free | Zero config |
| **cloudflare** | Worker + KV | R2 bucket | KV event log | Free tier | `npx wrangler deploy` |
| **s3** | Static hosting | S3 bucket | SNS/SQS | AWS account | Terraform |
| **none** | Disabled | Disabled | Disabled | — | — |

Default: `github-pages` for everything. No external accounts needed.

## Status

**Pre-alpha.** Extracted from [casehub-all](https://github.com/casehubio/casehub-all), a production CI system orchestrating 30+ repos with 90,000+ tests across an 8-level parallel pipeline.

The casehub-all implementation is battle-tested (100+ builds, 65 regression tests). Overunity generalises it into a reusable tool.

### Roadmap

- [ ] Extract casehub-specific logic into pluggable providers
- [ ] Auto-discovery: scan org repos, parse POMs, infer dependency graph
- [ ] Auto-leveling: topological sort into optimal parallel levels
- [ ] `npx overunity init` — generates config from your org
- [ ] Test slice auto-balancing from historical build times
- [ ] GitHub Pages backend (zero-config default)
- [ ] Cloudflare backend
- [ ] npm/Yarn repo support alongside Maven
- [ ] Gradle support

## License

Apache 2.0
