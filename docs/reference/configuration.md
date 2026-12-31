# Configuration

## Setup Guide

All configuration lives in `overunity.yaml` at the root of your repo.
The `read-config` job parses this file and exports values to all subsequent jobs.

### What do you need?

The minimal viable config is two lines:

```yaml
build:
  provider: maven   # maven | npm | gradle | rust | dotnet | custom
```

That gets you self-healing builds, auto-repair, and resume from failure.
Everything else is optional — add it when you need it.

### Adding features

| Feature | What to add |
|---------|-------------|
| Multi-repo pipeline | `pipeline: docs/pipeline.yaml   # convention: pipeline lives under docs/` + a `pipeline.yaml` file |
| Multiple build topologies | `topologies:` section with named entries — each can override `pipeline:` and `base-modules:` |
| Live dashboard | `dashboard:` section with `backend`, `url`, `token-secret` |
| Build history & analytics | `storage:` section with `backend: turso` |
| Event notifications | `events:` section with backend and subscribers |
| Artifact publishing | `publish:` section with `target` and destination |
| Health score (needs storage) | `health:` section with `window` |
| Dashboard sparklines | `counter:` section with `backend: upstash` |
| Downstream cascade | `propagation: eager` + `cascade:` list |

### Common starting configs

**Single repo — minimal:**

```yaml
build:
  provider: maven
  java-version: '22'
```

**Multi-repo — with pipeline:**

```yaml
org: myorg
build:
  provider: maven
  java-version: '22'
  base-modules: [parent]
  artifact-group: io/myorg
pipeline: docs/pipeline.yaml   # convention: pipeline lives under docs/
```

**With dashboard and storage:**

```yaml
org: myorg
build:
  provider: maven
  java-version: '22'
  base-modules: [parent]
  artifact-group: io/myorg
pipeline: docs/pipeline.yaml   # convention: pipeline lives under docs/

dashboard:
  backend: cloudflare
  url: https://my-ci.workers.dev
  token-secret: CI_DASHBOARD_TOKEN

storage:
  backend: turso
  url: https://my-storage.workers.dev
  token-secret: STORAGE_TOKEN

health:
  window: 7
```

The full field-by-field reference follows.

---

## Maven BOM and the initialization race

Maven parallel builds (`-T 1C`) read all reactor POMs concurrently at startup. If module B
imports BOM A via `<dependencyManagement><scope>import</scope>`, and A is also in the reactor,
B can fail to resolve A's POM because A isn't installed to `~/.m2` yet. This causes "Could not
find artifact" or "Could not resolve" errors at the very start of the build — before any code
compiles.

**`base-modules` fixes this.** Modules listed in `base-modules` are built sequentially in the
warm-cache job, before any parallel level starts. By the time `-T 1C` builds begin, all BOM and
parent POM artifacts are already in `~/.m2`.

**When to use it:** Add a module to `base-modules` if it matches either of these:
- It has `<packaging>pom</packaging>` and a `<dependencyManagement>` section (a BOM)
- It has `<packaging>pom</packaging>` and is referenced as `<parent>` by other modules

**Example** for a project with several BOMs and a shared parent:

```yaml
base-modules:
  - bom/core-bom          # <dependencyManagement> with internal BOM imports
  - bom/platform-bom      # imported by all service modules
  - build-parent          # <parent> for all Maven modules, no <dependencyManagement>
```

If the race is not fixed, symptoms include `-fae` being needed, self-heal retries on startup
failures, and downstream level jobs failing with "artifact does not exist" on modules that
should have been built by an earlier level.

---

## Complete Example

```yaml
# overunity.yaml — annotated with all options

# GitHub org name (used for project identification)
org: myorg

# Build tool configuration
build:
  # Build provider — determines how repos are compiled and tested
  # Options: maven | npm | pnpm | gradle | rust | dotnet | custom
  # Individual levels can override this via pipeline.yaml `provider:` field.
  provider: maven

  # Toolchain versions (provider-specific)
  java-version: '22'       # maven, gradle
  node-version: '22'       # npm

  # Base modules — built sequentially in the warm-cache job BEFORE any parallel level
  # builds start. All base module artifacts land in ~/.m2 before the first -T 1C run.
  #
  # Maven BOM rule: Any module with <packaging>pom</packaging> that other modules import
  # via <dependencyManagement><scope>import</scope> or reference as <parent> MUST be
  # listed here.
  #
  # Why: Maven reads all reactor POMs concurrently during parallel init. If BOM A is
  # imported by BOM B, B can fail to resolve A's POM because A isn't in ~/.m2 yet.
  # base-modules eliminates this race entirely — no -fae, no self-heal retries needed.
  #
  # Symptom when missing: "Could not find artifact", "Could not resolve" on startup,
  # or downstream levels missing artifacts from modules that should have been built.
  base-modules:
    - bom/core-bom      # pom-packaging BOMs with <dependencyManagement>
    - platform-parent   # <parent> POMs used across modules

  # Artifact group path — required for slice dependency analysis in multi-repo pipelines.
  # Maven/Gradle: matches your groupId with dots replaced by slashes (io.myorg → io/myorg,
  #   org.kie → org/kie). Without this, generate-slices.py treats all modules as independent
  #   (no base, random distribution) — slices will be unbalanced and may fail.
  # npm: used as the registry scope
  # Other providers: used for cache directory naming
  artifact-group: io/myorg

  # Maven Central mirror URL (Google Maven Central by default).
  # Configured as a <mirror> in settings.xml — intercepts all Central traffic.
  # Set to "" to disable.
  maven-mirror: https://maven-central.storage.googleapis.com/maven2

  # Worker artifact store URL (pre-seeded, never contacts Maven Central).
  # Configured as <repository> + <pluginRepository> in settings.xml.
  # Returns 404 on miss — Maven falls back to mirror/Central.
  maven-proxy: https://maven-cache.myorg.workers.dev

  # Artifacts to upload to the Worker during warm-cache.
  # Requires MAVEN_MIRROR_TOKEN secret matching Worker's WRITE_TOKEN.
  mirror-seed:
    - org/apache/maven/surefire/surefire-junit-platform/3.5.6/surefire-junit-platform-3.5.6.jar
    - org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar

  # Git clone depth for submodule init at level jobs (default: 50).
  # Reduce to 1 if no build plugins inspect git history.
  submodule-depth: 50

  # When false, Finalize skips the snapshot artifact upload (~5m saved).
  # The warm cache (actions/cache/save) still runs — only the downloadable
  # artifact copy is skipped. Set to false for single-pipeline consumers
  # that don't need the snapshot artifact for individual-repo builds.
  snapshot-artifact: false

  # When to run tests relative to compilation (default: skip).
  # per-level: test each level as it compiles, alongside downstream compile.
  # after-pipeline: test after all levels compile. skip: no tests.
  test-timing: per-level

  # Artifacts to pre-warm on the CDN before build jobs start.
  # Only requires maven-mirror (read-only — no token needed).
  mirror-prime:
    - org/apache/maven/surefire/surefire-junit-platform/3.5.6/surefire-junit-platform-3.5.6.jar
    - org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar

# Path to the pipeline topology file (relative to repo root)
pipeline: docs/pipeline.yaml   # convention: pipeline lives under docs/

# Topology identity — required for multi-topology dashboards.
# DNS label format: [a-z0-9-], 1-63 characters, no leading/trailing hyphen.
# When set, dashboard writes are scoped to /t/{topology-id}/.
# Requires org to be set.
topology-id: casehub-all

# Dashboard — live build visualization
dashboard:
  # Backend implementation
  # Options: cloudflare | github-pages | none
  backend: cloudflare

  # Cloudflare backend: Worker URL
  url: https://my-dashboard.workers.dev

  # Name of the GitHub Actions secret containing the write token
  token-secret: CI_DASHBOARD_TOKEN

  # GitHub Pages backend: repo and branch for JSON data
  # repo: myorg/ci-dashboard
  # branch: gh-pages

# Artifact publishing — upload verified-green build outputs
publish:
  # Target backend
  # Options: github-pages | r2 | none
  target: github-pages

  # GitHub Pages target: the repo to push to
  repo: myorg/packages

  # R2 target: Worker URL and auth secret
  # url: https://packages.myorg.com
  # token-secret: R2_PACKAGES_TOKEN

  # Which repos to publish (default: all repos in pipeline.yaml)
  repos:
    - platform
    - engine
    - work

# Cascade — trigger downstream repos on success
# Default: single (build this repo only, no cascade)
propagation: eager    # single | eager

# List of downstream repos to trigger (org/repo format)
cascade:
  - myorg/service-a
  - myorg/service-b

# Event system — push-based CI monitoring
events:
  # Backend implementation
  # Options: cloudflare-kv | webhook | github-artifacts | none
  backend: cloudflare-kv

  # Webhook subscribers (only for webhook backend)
  subscribers:
    - name: failure-alerter
      url: https://my-agent.workers.dev/webhook
      filter: "*.failure"
    - name: build-monitor
      url: https://slack-webhook-url
      filter: "build.*"

# Build history and analytics
storage:
  # Backend implementation
  # Options: turso | none
  backend: turso

  # Turso backend: shared Worker URL
  url: https://my-storage.workers.dev

  # Name of the GitHub Actions secret containing the write token
  token-secret: STORAGE_TOKEN

# Counter — lightweight time-series metrics
counter:
  # Backend implementation
  # Options: upstash | none
  backend: upstash

  # Counter Worker URL
  url: https://my-counter.workers.dev

  # Name of the GitHub Actions secret containing the write token
  token-secret: COUNTER_TOKEN

# CI health score — composite metric
health:
  window: 7                  # days (default 7)
  weights:
    pass_rate: 0.4           # test pass rate
    heal_effectiveness: 0.25 # self-healing success rate
    time_stability: 0.2      # build duration consistency
    flaky_rate: 0.15         # flaky test rate (inverted)
  thresholds:
    green: 80                # score >= green shows green
    yellow: 60               # score >= yellow shows yellow

# Healing feedback — warnings when remedies are chronically failing
healing:
  build-time-warnings: false   # emit ::warning:: annotations (default: false)
  warn-threshold: 0.7          # rate threshold (default: 0.7)
  consecutive-failures: 3      # streak threshold (default: 3)

# Per-repo overrides — exceptions to the defaults
overrides:
  legacy-service:
    build-file: server/pom.xml  # non-standard build file path
    skip_tests: true          # exclude from test runs
    timeout: 60               # needs more than the default 30 min
```

## Section Reference

### `org`

**Type:** string
**Required:** yes

GitHub organization name. Used for project identification and as the
default project key for cache naming.

### `build`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `provider` | string | `maven` | Build provider: `maven`, `npm`, `gradle`, `rust`, `dotnet`, `custom` |
| `java-version` | string | `22` | Java version for maven/gradle providers |
| `node-version` | string | `22` | Node.js version for npm provider |
| `base-modules` | list | `[]` | Directories to install before level builds. **For submodule repos:** `base-modules` lists paths relative to the workspace root. If your BOM POMs live inside a Git submodule, use `extra-warm-commands` with submodule init instead — `provider_install_base` does not cross submodule boundaries. |
| `artifact-group` | string | `""` | Artifact group path for cache scoping and slice dependency analysis. Maven/Gradle: groupId with slashes (`org.kie` → `org/kie`). **Required** for correct `slices:` analysis — omitting it causes all modules to appear independent. |
| `cache-path` | string | (provider default) | Override build cache path. Defaults: maven→`~/.m2/repository`, npm→`node_modules`, gradle→`~/.gradle/caches`, rust→`~/.cargo/registry`, dotnet→`~/.nuget/packages` |
| `extra-cache-path` | string | `""` | Additional directory to cache (e.g. native libraries) |
| `extra-cache-key` | string | `""` | Cache key prefix for the extra cache path |
| `extra-warm-commands` | list | `[]` | Additional commands to run during warm-cache (project-specific plugin resolution). **Fail-fast:** commands fail immediately on error — if a command is optional, append `|| true` explicitly. **Submodule pattern:** when base modules live inside a Git submodule, init it first: `"git submodule update --init myrepo 2>&1 \| tail -1 && mvn -f myrepo/pom.xml -am -pl bom/core-bom install -DskipTests -ntp -q"`. Without the submodule init, `mvn -f myrepo/pom.xml` fails with "No such file". |
| `pre-build-commands` | list | `[]` | Commands to run in each level build job before the main build step. Use for tool installation (e.g. `helm-docs`, `helm`, custom CLIs) that build scripts require. Commands must not contain `\|` or `\|\|` — overunity uses `\|` as a list delimiter. Use `&&` for chaining and `if/then/fi` for conditional logic. |
| `warm-maven-poms` | list | `[]` | Additional POM files to run `dependency:go-offline` + `clean` against during warm-cache. Use for hybrid pnpm+Maven builds where pnpm packages invoke Maven internally (e.g. a package that runs `mvn deploy` during install). Maven plugin JARs for those POMs are pre-downloaded so level jobs run offline. |
| `warm-playwright` | boolean | `false` | When true, warm-cache installs Playwright browsers (Chromium) before level jobs start. Requires `extra-cache-path: ~/.cache/ms-playwright` and `extra-cache-key` to persist across level jobs. Eliminates browser download during L2. |
| `warm-binaries` | list | `[]` | Tool binaries to download in warm-cache and restore into level jobs. Each entry: `{ name, url, extract (filename in tarball), dest (default: /usr/local/bin) }`. Binaries are cached in `~/.overunity-bin-cache` and restored before the Build step. Use instead of `pre-build-commands` for binary tools — downloads once in warm-cache, never during L1/L2. |
| `maven-mirror` | string | `https://maven-central.storage.googleapis.com/maven2` | Maven Central mirror URL. Configured as a `<mirror>` in settings.xml — intercepts all Central traffic. Default is Google Maven Central (fast, reliable, no rate limits). Set to `""` to disable. |
| `maven-proxy` | string | `""` | URL of the Worker artifact store. When set, configured as both `<repository>` and `<pluginRepository>` — catches plugin runtime deps (surefire etc.). The Worker never contacts Maven Central; it only serves pre-uploaded artifacts. Returns 404 on miss (Maven falls back to mirror/Central). |
| `mirror-seed` | list | `[]` | Maven Central artifact paths to upload to the Worker artifact store during warm-cache. Each path is relative to the repository root (e.g. `org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar`). Requires `maven-proxy` and `MAVEN_MIRROR_TOKEN` secret. |
| `mirror-prime` | list | `[]` | Maven Central artifact paths to pre-warm on the CDN edge cache before build jobs start. Each path is a Maven-style artifact path (e.g. `org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar`). Requires `maven-mirror`. No token needed (read-only). |
| `flaky-detection` | boolean | `false` | When enabled, overunity retries failed tests once. If the rerun passes, the build is green and tests are classified as flaky in telemetry. Supported providers: maven, npm, gradle, rust, dotnet. If your Maven project uses Surefire `rerunFailingTestsCount`, disable it when enabling this — overunity's flaky detection replaces the need for Surefire-level retries. |
| `test-timing` | string | `skip` | Controls when tests run relative to compilation in multi-level pipelines. `skip` = no tests (compile only). `per-level` = test each level as soon as it compiles, alongside downstream compilation. `after-pipeline` = compile all levels first, then test sequentially. Override via dispatch input: `-f test_timing=per-level`. The dispatch input takes precedence over the config value. |
| `skip-quality-gates` | boolean | `false` | When `true`, the maven and gradle providers add skip flags for common quality gate plugins during compile mode: `-Dcheckstyle.skip=true -Dformatter.skip=true -Darchunit.skip=true -Dpmd.skip=true -Dspotbugs.skip=true -Dspotless.check.skip=true -Dsurefire.redirectTestOutputToFile=true`. Useful when quality gate enforcement runs in a separate dedicated CI step. Consumers can still pass plugin-specific flags via `extra-args` per level. |
| `cache-source` | string | `""` | Repository to restore warm cache from on cache miss (e.g. `casehubio/casehub-all`). The source repo's latest successful run must have a `warm-cache` artifact. Fallback chain: local cache hit → L0 restore from source → resolve from internet. Requires `GH_PAT` secret for cross-repo access. |
| `snapshot-artifact` | boolean | `true` | When `false`, Finalize skips the snapshot artifact upload (a second copy of the merged cache uploaded as a downloadable artifact). The warm cache (`actions/cache/save`) still runs. Set to `false` for single-pipeline consumers — saves ~5 minutes per build. Only needed for multi-repo pipelines where individual repos download the snapshot artifact to build against without running the full pipeline. |

### `pipeline`

**Type:** string
**Default:** `pipeline.yaml`

Path to the pipeline topology file, relative to the repo root.
The setup wizard generates this file at `docs/pipeline.yaml` and sets
`pipeline: docs/pipeline.yaml` accordingly. Manual setups may use any path.
See [pipeline-format.md](pipeline-format.md).

### `topologies`

**Type:** map
**Default:** (none)

Named topology definitions. Each entry can override `pipeline:` and `base-modules:` for a specific build scenario. Dispatch a named topology with the `topology` input:

```bash
gh workflow run ci.yml -f topology=snapshot
```

```yaml
topologies:
  reactor:
    pipeline: docs/pipeline.yaml
    description: "Full reactor build — all repos, compile + test"

  snapshot:
    pipeline: docs/snapshot.yaml     # or inline levels: []
    base-modules: [parent]           # override: only build parent BOM
    description: "BOM refresh — parent only, for individual repo CI"
```

Each topology entry supports:

| Key | Type | Description |
|-----|------|-------------|
| `pipeline` | string | Path to this topology's pipeline file. Defaults to global `pipeline:` if omitted. |
| `base-modules` | list | Override `build.base-modules` for this topology only. |
| `description` | string | Human-readable label (informational only). |

**Backward compatible:** omitting `topologies:` or the `topology` input uses the global `pipeline:` as before.

**Snapshot topology pattern:** A topology with an empty `levels: []` pipeline runs only Prepare + Finalize — useful for updating the BOM cache without a full build:

```yaml
# docs/snapshot.yaml
levels: []   # no level builds — just Prepare (builds base-modules) + Finalize
```

```yaml
# overunity.yaml
topologies:
  snapshot:
    pipeline: docs/snapshot.yaml
    base-modules: [parent]
```

### `runners`

Runner infrastructure configuration. All settings are optional — defaults
work on free GitHub-hosted runners with zero configuration.

```yaml
runners:
  cache-provider: github          # github | namespace | depot | blacksmith
  size: standard                  # standard | large-4 | large-8 | large-16
  self-hosted: false              # persistent workspace, skip cache download
  labels: [self-hosted, linux]    # custom runner labels (self-hosted only)
```

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `cache-provider` | string | `github` | Cache backend. `github` = `actions/cache`, `namespace` = NVMe cache volumes (~1000 MB/s), `depot` = persistent NVMe SSD, `blacksmith` = sticky disks. |
| `size` | string | `standard` | Runner size. `standard` = 2 vCPU, `large-4` = 4 vCPU, `large-8` = 8 vCPU, `large-16` = 16 vCPU. Maven parallelism (`-T 2C`) auto-scales with vCPUs. |
| `self-hosted` | boolean | `false` | When true, skips cache restore/save (filesystem persists between runs) and skips the warm-cache job entirely. Use `labels` for runner selection. |
| `labels` | list | `[]` | Custom runner labels for `runs-on` when `self-hosted: true`. |

### `dashboard`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `backend` | string | `none` | Backend: `cloudflare`, `github-pages`, `none` |
| `url` | string | `""` | Worker URL (cloudflare backend) |
| `token-secret` | string | `""` | Secret name for write auth |
| `debounce` | integer | `3` | Seconds to defer `in_progress` dashboard writes. Fast phases (<N seconds) skip the write entirely. Set to `0` to disable. |

### Federated Dashboard

A federated dashboard aggregates build data from multiple Worker
deployments across orgs. Deploy the dashboard as static files on
GitHub Pages and configure data sources in `dashboard-sources.json`:

```json
{
  "sources": [
    {"id": "myorg", "url": "https://myorg-ci.workers.dev", "org": "myorg", "label": "My Org"},
    {"id": "oss", "url": "https://oss-ci.workers.dev", "org": "default", "label": "OSS"}
  ]
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `id` | yes | Unique identifier (used in URL hash) |
| `url` | yes | Worker base URL |
| `org` | yes | Org ID configured on this Worker |
| `label` | yes | Display name in the dashboard |

**Setup:**
1. Copy `index-pages.html`, `dashboard-bundle.js`, `overunity-pipeline.js` to a GitHub Pages repo
2. Create `dashboard-sources.json` with your Worker URLs
3. Push — your federated dashboard is live at `username.github.io/my-dashboard`

When `dashboard-sources.json` is absent, the dashboard operates in
single-source mode (existing behavior).

### `publish`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `target` | string | `none` | Backend: `github-pages`, `r2`, `none` |
| `repo` | string | `""` | Target repo (github-pages) |
| `url` | string | `""` | Target URL (r2) |
| `token-secret` | string | `""` | Secret name for write auth |
| `repos` | list | all | Repos to publish (default: all from pipeline.yaml) |

### `events`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `backend` | string | `none` | Backend: `cloudflare-kv`, `webhook`, `github-artifacts`, `none` |
| `subscribers` | list | `[]` | Webhook subscriber list (webhook backend only) |

Each subscriber:

| Key | Type | Description |
|-----|------|-------------|
| `name` | string | Display name for logging |
| `url` | string | POST target URL |
| `filter` | string | Event filter pattern (see [backends.md](backends.md#event-filter-patterns)) |

### `storage`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `backend` | string | `none` | Backend: `turso`, `none` |
| `url` | string | `""` | Shared Turso Worker URL |
| `token-secret` | string | `""` | Secret name for write auth |

### `counter`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `backend` | string | `none` | Backend: `upstash`, `none` |
| `url` | string | `""` | Counter Worker URL |
| `token-secret` | string | `""` | Secret name for write auth |

### `health`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `window` | integer | `7` | Number of days for the health score window |
| `weights.pass_rate` | float | `0.4` | Weight for test pass rate component |
| `weights.heal_effectiveness` | float | `0.25` | Weight for self-healing success rate |
| `weights.time_stability` | float | `0.2` | Weight for build duration consistency |
| `weights.flaky_rate` | float | `0.15` | Weight for flaky test rate (inverted: 1 - rate) |
| `thresholds.green` | integer | `80` | Score at or above which the gauge shows green |
| `thresholds.yellow` | integer | `60` | Score at or above which the gauge shows yellow (below is red) |

### `healing`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `build-time-warnings` | boolean | `false` | Emit `::warning::` annotations when a heal remedy is chronically failing |
| `warn-threshold` | float | `0.7` | Heal success rate below which a warning is triggered (0.0-1.0) |
| `consecutive-failures` | integer | `3` | Number of consecutive remedy failures that trigger a warning |

### `overrides`

Per-repo overrides. Keys are repo directory names. Values:

| Key | Type | Description |
|-----|------|-------------|
| `build-file` | string | Override build file path |
| `skip_tests` | boolean | Skip tests for this repo |
| `timeout` | integer | Build timeout in minutes (default: 30) |

### `propagation`

**Type:** string
**Default:** `single`

How the reactor handles downstream repos after a successful build.

| Value | Behavior |
|-------|----------|
| `single` | Build this repo only. No downstream triggers. |
| `eager` | On success, dispatch `repository_dispatch` to all repos listed in `cascade`. Each downstream downloads this build's artifacts and starts immediately. |
| `dag` | On success, derive cascade targets from `pipeline.yaml` and dispatch to direct dependents only. No manual `cascade` list needed — targets are computed from the dependency graph. Requires `cascade-source` if the repo doesn't have its own `pipeline.yaml`. |

### `cascade`

**Type:** list of strings
**Default:** `[]`

Downstream repos to trigger on successful build. Each entry is an
`org/repo` reference (e.g. `myorg/platform`). Used with `propagation: eager`.
Not needed with `propagation: dag` (targets are auto-derived).

### `cascade-source`

**Type:** string
**Default:** `""`

Repository containing the topology file to derive cascade targets from.
Format: `org/repo` (e.g. `casehubio/casehub-all`). Used with `propagation: dag`
when the current repo doesn't have its own `pipeline.yaml`. The reactor
fetches the file specified by `cascade-pipeline` from this repo at build time.

### `cascade-pipeline`

**Type:** string
**Default:** `docs/pipeline.yaml`

Path within the `cascade-source` repository to the topology file used for
cascade graph derivation. Override when the cascade topology differs from
the reactor pipeline (e.g. a POM-derived topology vs a hand-written one).

```yaml
cascade-source: casehubio/casehub-all
cascade-pipeline: docs/adhoc-topology.yaml
```

Downstream repos must:
1. Have `repository_dispatch: types: [cascade]` in their workflow trigger
2. Pass `source_run_id` and `source_repository` from the cascade payload
3. Have `GH_PAT` secret configured (see Secrets section)

## Environment Variables

`read-config.py` exports these variables for use by all jobs:

| Variable | Source |
|----------|--------|
| `OVERUNITY_ORG` | `org` |
| `OVERUNITY_BUILD_PROVIDER` | `build.provider` |
| `OVERUNITY_JAVA_VERSION` | `build.java-version` |
| `OVERUNITY_NODE_VERSION` | `build.node-version` |
| `OVERUNITY_BASE_MODULES` | `build.base-modules` (space-separated) |
| `OVERUNITY_ARTIFACT_GROUP` | `build.artifact-group` |
| `OVERUNITY_BUILD_FILE` | `build.build-file` |
| `OVERUNITY_PIPELINE` | `pipeline` |
| `OVERUNITY_TOPOLOGY_ID` | `topology-id` |
| `OVERUNITY_PROPAGATION` | `propagation` |
| `OVERUNITY_CASCADE` | `cascade` (JSON array) |
| `OVERUNITY_CASCADE_SOURCE` | `cascade-source` |
| `OVERUNITY_CASCADE_PIPELINE` | `cascade-pipeline` |
| `OVERUNITY_CACHE_SOURCE` | `build.cache-source` |
| `OVERUNITY_CACHE_PROVIDER` | `runners.cache-provider` |
| `OVERUNITY_RUNNER_SIZE` | `runners.size` |
| `OVERUNITY_SELF_HOSTED` | `runners.self-hosted` |
| `OVERUNITY_RUNNER_LABELS` | `runners.labels` (comma-separated) |
| `OVERUNITY_RUNS_ON` | computed from `runners` (single string for `runs-on:`) |
| `OVERUNITY_DASHBOARD_BACKEND` | `dashboard.backend` |
| `OVERUNITY_DASHBOARD_URL` | `dashboard.url` |
| `OVERUNITY_DASHBOARD_REPO` | `dashboard.repo` |
| `OVERUNITY_DASHBOARD_BRANCH` | `dashboard.branch` (default: `gh-pages`) |
| `OVERUNITY_DASHBOARD_TOKEN_SECRET` | `dashboard.token-secret` |
| `OVERUNITY_PUBLISH_TARGET` | `publish.target` |
| `OVERUNITY_PUBLISH_REPO` | `publish.repo` |
| `OVERUNITY_PUBLISH_URL` | `publish.url` |
| `OVERUNITY_PUBLISH_TOKEN_SECRET` | `publish.token-secret` |
| `OVERUNITY_PUBLISH_REPOS` | `publish.repos` (space-separated) |
| `OVERUNITY_CACHE_PATH` | `build.cache-path` (or provider default) |
| `OVERUNITY_EXTRA_CACHE_PATH` | `build.extra-cache-path` |
| `OVERUNITY_EXTRA_CACHE_KEY` | `build.extra-cache-key` |
| `OVERUNITY_EXTRA_WARM_COMMANDS` | `build.extra-warm-commands` (pipe-separated) |
| `OVERUNITY_PRE_BUILD_COMMANDS` | `build.pre-build-commands` (pipe-separated) |
| `OVERUNITY_MAVEN_PROXY` | `build.maven-proxy` |
| `OVERUNITY_MAVEN_MIRROR` | `build.maven-mirror` (defaults to Google Maven Central) |
| `OVERUNITY_EVENTS_BACKEND` | `events.backend` |
| `OVERUNITY_EVENT_SUBSCRIBERS` | `events.subscribers` (JSON) |
| `OVERUNITY_OTEL_ENDPOINT` | `events.endpoint` |
| `OVERUNITY_OTEL_AUTH` | `events.auth` |
| `OVERUNITY_OTEL_SERVICE_NAME` | `events.service-name` |
| `OVERUNITY_STORAGE_BACKEND` | `storage.backend` |
| `OVERUNITY_STORAGE_URL` | `storage.url` |
| `OVERUNITY_STORAGE_TOKEN_SECRET` | `storage.token-secret` |
| `OVERUNITY_COUNTER_BACKEND` | `counter.backend` |
| `OVERUNITY_COUNTER_URL` | `counter.url` |
| `OVERUNITY_COUNTER_TOKEN_SECRET` | `counter.token-secret` |
| `OVERUNITY_MIRROR_SEED` | `build.mirror-seed` (space-separated) |
| `OVERUNITY_MIRROR_PRIME` | `build.mirror-prime` (space-separated) |
| `OVERUNITY_PHASE_DEBOUNCE` | `dashboard.debounce` |
| `OVERUNITY_SUBMODULE_DEPTH` | `build.submodule-depth` (default: 50) |
| `OVERUNITY_HEALTH_WINDOW` | `health.window` |
| `OVERUNITY_HEALTH_WEIGHTS` | `health.weights` (JSON) |
| `OVERUNITY_HEALTH_THRESHOLDS` | `health.thresholds` (JSON) |
| `OVERUNITY_HEAL_BUILD_WARNINGS` | `healing.build-time-warnings` |
| `OVERUNITY_HEAL_WARN_THRESHOLD` | `healing.warn-threshold` |
| `OVERUNITY_HEAL_CONSEC_FAILURES` | `healing.consecutive-failures` |
| `OVERUNITY_SNAPSHOT_ARTIFACT` | `build.snapshot-artifact` |
| `OVERUNITY_DEEP_VALIDATE` | Env var only — set `true` for full CRC artifact validation (diagnostic mode) |
| `OVERUNITY_SLICE_MODE` | Set to `true` by `build-level.sh` when the job is a slice (not from config) |
| `OVERUNITY_SLICE_LABEL` | Slice label (`a`, `b`, ...) — set by `build-level.sh` in slice mode |
| `OVERUNITY_SLICE_FILTERS` | Provider-specific filter flags — set by `build-level.sh` in slice mode. For pnpm: `--workspace-concurrency=1 --filter "./pkg/a" ...`. For Maven: `-pl mod1,mod2 -am`. Custom `build-cmd` scripts should check `OVERUNITY_SLICE_MODE=true` and use this variable instead of parsing positional args. |

## Caller Workflow Requirements

### Permissions

The caller workflow must include a `permissions` block granting the
reusable workflow access to operate:

```yaml
permissions:
  contents: write    # submodule pointer advance, publish
  packages: read     # package registry access
  actions: write     # cancel/retry workflow runs
  pull-requests: write  # PR annotations
  checks: write      # check run creation
```

### Secrets

The reactor workflow declares these named secrets (must be mapped explicitly):

| Secret | Purpose | When needed |
|--------|---------|-------------|
| `DASHBOARD_TOKEN` | Write auth for the dashboard backend | Required if `dashboard.backend` is set |
| `GH_PAT` | Personal Access Token — scopes: `repo`, `workflow`, `read:packages` | Required for: GitHub Packages Maven auth (403 without it), cross-org reusable workflow calls, cascade builds, `cache-source`, dashboard gh-pages push |
| `MAVEN_MIRROR_TOKEN` | Write auth for the Worker artifact store | Required if `build.mirror-seed` is configured |

Additional secrets are accessed by name from your config (via `secrets: inherit`):

| Config key | Secret value | When needed |
|------------|-------------|-------------|
| `storage.token-secret` | Write auth for Turso Worker | Required if `storage.backend: turso` |
| `counter.token-secret` | Write auth for Upstash Worker | Required if `counter.backend: upstash` |
| `dashboard.token-secret` | Mapped to `DASHBOARD_TOKEN` | Required if `dashboard.backend` is set |

**Important:** `secrets: inherit` does NOT reliably forward named
secrets through `workflow_call`. Always pass declared secrets explicitly:

**`GH_PAT` required scopes** (classic PAT):

| Scope | Why |
|-------|-----|
| `repo` | Dispatch workflows for cascade, push to gh-pages for dashboard, cross-repo artifact downloads |
| `workflow` | Trigger workflow_dispatch events |
| `read:packages` | Download Maven/npm packages from GitHub Packages (many orgs require auth even for public packages) |

**Without `GH_PAT`:** Maven builds fail with 403 on GitHub Packages dependencies, cross-org workflow calls fail to authenticate, and cascade triggers don't fire.

**Setting GH_PAT:**

```bash
# Set on a single repo
gh secret set GH_PAT --repo myorg/my-repo

# Set on multiple repos (cascade chain)
TOKEN=$(gh auth token)
for repo in myorg/repo-a myorg/repo-b myorg/repo-c; do
  gh secret set GH_PAT --repo $repo --body "$TOKEN"
done
```

Map secrets explicitly in your workflow:

```yaml
jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
    secrets:
      DASHBOARD_TOKEN: ${{ secrets.CI_DASHBOARD_TOKEN }}
      GH_PAT: ${{ secrets.GH_PAT }}
```

## Workflow Dispatch Inputs

These inputs apply when calling the reactor as a reusable workflow (`workflow_call`)
or triggering it manually (`workflow_dispatch`):

| Input | Type | Default | Description |
|-------|------|---------|-------------|
| `config_path` | string | `overunity.yaml` | Path to config file |
| `build_mode` | choice | `compile` | `dry` / `compile` / `test` / `full` |
| `test_timing` | choice | `""` | Override `build.test-timing` for this run: `per-level` / `after-pipeline` / `skip`. Empty = use config value. |
| `source_run_id` | string | `""` | Run ID of a compile build to test against (`build_mode=test`) or cascade upstream |
| `source_repository` | string | `""` | Repository to download cascade artifacts from (`org/repo` format) |
| `build_args` | string | `""` | Extra build args (escape hatch) |
| `resume_from` | choice | `""` | Resume from level (L1–L6) — skips earlier levels, uses cached artifacts |
| `resume_repos` | string | `""` | Only rebuild these repos at the resume level (comma-separated). Empty = all repos. |
| `submodule_update` | choice | `pinned` | `pinned` = use committed SHAs, `all` = pull latest main, `list` = named repos only |
| `submodule_list` | string | `""` | Repos to update (when `submodule_update=list`, comma-separated) |
| `if_running` | choice | `abort` | `abort` = cancel this run if one is in progress, `cancel_existing` = stop existing |
| `retry_count` | number | `0` | Auto-retry counter (internal — do not set manually) |
| `pr_number` | string | `""` | PR number for annotations (auto-detected from PR triggers, manual override for push) |
| `topology` | string | `""` | Named topology from `topologies:` in overunity.yaml. Empty = default pipeline. Example: `gh workflow run ci.yml -f topology=snapshot` |

## OTel Semantic Conventions

Overunity automatically enriches all events, dashboard payloads, and
storage payloads with [OpenTelemetry CI/CD semantic convention](https://opentelemetry.io/docs/specs/semconv/cicd/)
attributes (v1.27+). No configuration needed — this is always on.

### Attributes added

Events and dashboard data include OTel-compatible attributes as flat
dotted keys alongside existing fields. Existing fields are unchanged.

**Resource attributes** (every event and payload):
- `cicd.pipeline.name` — from `GITHUB_WORKFLOW`
- `cicd.pipeline.run.id` — from `GITHUB_RUN_ID`
- `vcs.repository.url.full` — from `GITHUB_SERVER_URL/GITHUB_REPOSITORY`
- `vcs.ref.head.revision` — from `GITHUB_SHA`
- `vcs.ref.head.name` — from `GITHUB_REF_NAME`

**Task-level attributes** (phase events):
- `cicd.pipeline.task.run.result` — `success`, `failure`, `error`, or `timeout`
- `cicd.pipeline.task.type` — `build` or `test`
- `cicd.pipeline.task.name` — phase name
- `overunity.failure.class` — Overunity-specific classification (failures only)

**Build-level attributes** (build events and storage):
- `cicd.pipeline.result` — `success`, `failure`, or `cancellation`
- `cicd.pipeline.run.url.full` — full GitHub Actions run URL

### Mapping

| Overunity failure_class | `cicd.pipeline.task.run.result` |
|---|---|
| `code_failure` | `failure` |
| `test_failure` | `failure` |
| `infra_failure` | `error` |
| `infra_healed` | `error` |
| `stale_cache` | `error` |
| `timeout` | `timeout` |
| `unknown` | `failure` |

### Consuming OTel attributes

Use any OTel-compatible backend (Grafana, Datadog, Elastic) to query
events by standard CI/CD attributes. Example webhook payload:

```json
{
  "type": "phase.failure",
  "phase": "engine",
  "run_id": 123,
  "cicd.pipeline.task.run.result": "failure",
  "cicd.pipeline.task.type": "test",
  "overunity.failure.class": "test_failure",
  "cicd.pipeline.name": "CI",
  "vcs.repository.url.full": "https://github.com/myorg/myrepo"
}
```

## Developer notes — adding new config keys

When adding a new key to `overunity.yaml`, update **all three locations** or the key will silently have no effect:

1. **`scripts/read-config.py`** — parse the key and write it to `$GITHUB_OUTPUT` as `OVERUNITY_KEY_NAME`
2. **`reactor.yml` `read-config` job `outputs:` block** — declare the output: `key-name: ${{ steps.config.outputs.OVERUNITY_KEY_NAME }}`  
   Without this, the key is invisible to `config_json` passed to level build jobs.
3. **`build-level.yml`** — read from `steps.config.outputs.key-name` (the job output name, lowercase-hyphen)  
   Not `steps.config.outputs.OVERUNITY_KEY_NAME` — the config is unpacked from `config_json` using job output names.

The `config_json` passed to level jobs is `toJSON(needs.read-config.outputs)`, which uses job output names (lowercase-hyphen), not the internal step output names (OVERUNITY_uppercase_underscore).
