# Overunity

## Project Type

type: custom
GitHub repo: mdproctor/overunity
**Stage:** pre-release

## What This Is

Multi-repo CI orchestrator for GitHub Actions. Runs parallel pipelines
across 10s of repos with dependency-aware levels, self-healing builds,
live dashboard, artifact publishing, and push-based event monitoring.
Zero infrastructure cost (GitHub Actions free runners + Cloudflare free tier).

Extracted from casehub-all (30+ repo, 90,000+ test production system).
Packaged as a GitHub Marketplace action with a reusable workflow.

**How consumers use it:** Add two files — a one-liner workflow calling
`mdproctor/overunity/.github/workflows/reactor.yml@main` and an
`overunity.yaml` config file. Everything else is auto-discovered.

## Architecture

Four pluggable extension points, each a drop-in folder:

```
Orchestration Layer (build-tool agnostic)
├── Build Providers      scripts/providers/{maven,npm,gradle,rust,dotnet,custom}/provider.sh
├── Dashboard Backends   scripts/backends/dashboard/{cloudflare,github-pages,none}/backend.sh
├── Publish Backends     scripts/backends/publish/{github-pages,r2,none}/backend.sh
├── Event Backends       scripts/backends/events/{cloudflare-kv,webhook,github-artifacts,none}/backend.sh
└── Storage Backends     scripts/backends/storage/{turso,none}/backend.sh
```

Each extension has an INTERFACE.md documenting the contract. Adding a new
provider or backend = create a folder, implement the functions.

## Repository Structure

```
.github/
  workflows/
    reactor.yml              ← THE PRODUCT — reusable workflow (1150+ lines)
    reactor-minimal.yml      ← stripped-down version for cross-org testing
    ci-tests.yml             ← runs test suite on push
    deploy-pages.yml         ← deploys website to GitHub Pages
  actions/
    build-level/action.yml   ← composite action (kept for local testing, NOT
    build-sliced-level/      ← used by reactor.yml — see cross-org note below)

scripts/
  build-level.sh             ← build lifecycle for a pipeline level
  run-with-progress.sh       ← self-healing build wrapper (detect → repair → retry)
  update-progress.sh         ← dashboard reporting (sources dashboard backend)
  publish-packages.sh        ← artifact publishing (sources publish backend)
  compute-matrices.py        ← pipeline.yaml → GitHub Actions matrices
  init-dashboard.py          ← dashboard init payload builder
  read-config.py             ← overunity.yaml → shell variables
  auto-retry.sh              ← resume from failure, dispatch new run
  listen-events.py           ← async event listener for LLMs (run_in_background)
  watch-events.sh            ← shell wrapper (use listen-events.py instead)
  check-cycles.py            ← dependency cycle detection
  check-pipeline-consistency.py ← topology validation
  validate-cache.sh          ← build cache integrity
  verify-artifacts.sh        ← pre-build artifact check
  generate-slices.py         ← auto test slicing
  heal_resume.py             ← DEAD — moved to providers/maven/heal_resume.py
  update-submodules.sh       ← submodule management
  assemble-storage-payload.py ← dashboard progress → storage flush payload
  init-dashboard.sh          ← simple dashboard init wrapper

  providers/
    INTERFACE.md             ← 13 functions every provider must implement
    maven/
      provider.sh            ← full implementation (from casehub-all)
      heal_resume.py         ← maps ClassNotFoundException → upstream repo level
    npm/provider.sh          ← TypeScript/JavaScript
    gradle/provider.sh       ← Java/Kotlin with Gradle
    rust/provider.sh         ← Cargo builds
    dotnet/provider.sh       ← C#/F# with NuGet
    custom/provider.sh       ← reads commands from overunity.yaml

  backends/
    dashboard/
      INTERFACE.md           ← 5 functions: read/write progress, phases, init
      cloudflare/
        backend.sh           ← HTTP calls to Worker
        worker/              ← deployable Cloudflare Worker (KV store)
        index.html           ← live dashboard frontend
      github-pages/backend.sh
      none/backend.sh
    publish/
      INTERFACE.md           ← 3 functions: upload, finalize, check
      github-pages/backend.sh ← orphan push to repo
      r2/
        backend.sh           ← PUT to R2 Worker
        worker/              ← deployable R2 Worker
      none/backend.sh
    events/
      INTERFACE.md           ← 2 functions: emit, query
      cloudflare-kv/backend.sh ← server-side emission, /events query
      webhook/backend.sh     ← POST to subscriber URLs
      github-artifacts/backend.sh ← JSON file in build artifacts
      none/backend.sh
    storage/
      INTERFACE.md           ← 4 functions: flush, query_builds, query_flaky_tests, query_heal_stats
      turso/backend.sh       ← curl wrappers to shared Turso Worker
      none/backend.sh
    turso/
      worker/                ← shared Turso Worker (storage routes, dashboard routes later)

docs/                        ← reference documentation (markdown)
  architecture.md
  backends.md                ← includes Cloudflare free-tier techniques
  configuration.md           ← full overunity.yaml reference
  getting-started.md
  pipeline-format.md
  providers.md
  self-healing.md
  specs/                     ← design docs (historical)

website/                     ← GitHub Pages site (pure HTML/CSS)
  index.html                 ← landing page
  docs/index.html            ← documentation hub
  style.css
  screenshots/

tests/
  test-ci-scripts.py         ← 65+ regression tests (ported from casehub-all)
  test-auto-retry.py         ← heal_resume tests
  fixtures/
    sample-pipeline.yaml     ← 8-level casehub-all topology (test fixture)
    sample-overunity.yaml    ← example config

action.yml                   ← GitHub Marketplace entry point
overunity.yaml               ← self-test config (for reactor.yml validation)
```

## Build Lifecycle

Each level job executes this sequence via `build-level.sh`:

```
submodule init (level repos only, if .gitmodules exists)
  → provider_check_base_cached (verify base module artifacts in cache)
  → provider_validate_artifacts (opt-in via OVERUNITY_DEEP_VALIDATE)
  → snapshot before build
  → resolve build file per repo (default from provider, override from pipeline.yaml)
  → for each repo in level:
      provider_build_cmd(repo, build_file) or provider_test_cmd(repo, build_file)
      (wrapped by run-with-progress.sh for self-healing)
  → collect new artifacts (diff before/after)
  → upload artifacts for next level
```

Self-healing in `run-with-progress.sh`:
```
run command
  → if exit 0: done
  → if code failure (provider_code_failure_patterns): fail immediately
  → if infrastructure failure: classify, repair, retry once
     repair classes: corrupt_jar, cdn_resolution, corrupt_jandex,
                     network, oom, disk_full, lock_contention
```

## Key Design Decisions

**No composite action cross-repo.** GitHub Actions reusable workflows
can't reference composite actions from other repos. All build steps are
inlined in reactor.yml via `build-level.sh`. The `.github/actions/`
composite actions exist for local testing only.

**No sparse-checkout on path checkouts.** `actions/checkout@v4` with
`sparse-checkout` runs `git sparse-checkout set` on the workspace ROOT,
not on the checkout's `path:` subdirectory. This clobbers the caller's
working tree. All overunity checkouts use full checkout to `.overunity/`.

**Pipe to while loses output.** `cmd | while read` creates a subshell.
Writes to `$GITHUB_OUTPUT` inside the subshell don't persist. The
read-config step writes directly: `python3 read-config.py >> $GITHUB_OUTPUT`.

**Provider functions, not abstractions.** Each provider is a shell script
exporting functions. The orchestration layer sources the provider and calls
them directly. No classes, no interfaces, no frameworks — just shell.

**Build file: orchestration resolves, provider uses.** The orchestration
layer resolves which build file to use (default from `provider_build_file()`
or override from `build-file:` in pipeline.yaml/overunity.yaml). The
provider receives the resolved path in `provider_build_cmd(repo, build_file)`
and knows how to pass it to its build tool. Consumer config keys are
provider-agnostic (`build-file:`, `extra-args:`) — no Maven-specific naming.

## Waiting for a Build (LLM)

**Always use `listen-events.py`, never a polling loop.**

```bash
# Fire with run_in_background: true — returns immediately.
# Task-notification fires when a matching event arrives (exit 0).
python3 scripts/listen-events.py "build.success,build.failure"

# Scope to a specific run
python3 scripts/listen-events.py "build.*" --run-id=49454109454

# Phase-level granularity
python3 scripts/listen-events.py "phase.failure:connectors"
```

`$CI_DASHBOARD_URL` must be set (or pass `--url=`). The script polls the
Worker's `/events` endpoint every 5 seconds using async I/O — no busy-wait,
no session turns consumed while waiting. When an event matches, it prints
JSON to stdout and exits, triggering the task notification.

**Do not** write a `while true; do curl /events; sleep 30; done` loop.
That burns a session turn per iteration and fills context with output.

## Build & Test

```bash
# Run the regression test suite (65+ tests)
python3 tests/test-ci-scripts.py

# Validate workflow YAML (requires actionlint)
actionlint .github/workflows/*.yml

# Test config parser
python3 scripts/read-config.py --config overunity.yaml --json

# Test compute-matrices
python3 scripts/compute-matrices.py --pipeline tests/fixtures/sample-pipeline.yaml --preview

# Trigger a dry run from this repo
gh workflow run reactor.yml -f build_mode=dry
```

## Cross-Org Reusable Workflow

When a consumer calls `uses: mdproctor/overunity/.github/workflows/reactor.yml@main`:

1. Each job checks out the CALLER's repo (for code, overunity.yaml, pipeline)
2. Each job checks out overunity into `.overunity/` (for scripts)
3. `read-config` parses the caller's `overunity.yaml` → job outputs
4. All downstream jobs read config from `needs.read-config.outputs.*`
5. `build-level.sh` runs in the caller's workspace, sourcing provider from `.overunity/`

The `github.repository` context is the CALLER's repo. The `github.workflow`
context is the CALLER's workflow name. All queries (gate, auto-detect)
must use these contexts, not hardcoded names.

## Relationship to casehub-all

casehub-all at `/Users/mdproctor/claude/casehub/casehub-all` is the
upstream source and first consumer. Overunity was extracted from its
`docs/` CI scripts. When casehub-all fully migrates:

- casehub-all KEEPS: `overunity.yaml`, `docs/pipeline.yaml`, `docs/publish.yaml`
- casehub-all DELETES: all `docs/*.sh`, `docs/*.py`, `.github/actions/`
- casehub-all ADDS: `.github/workflows/ci.yml` (one-liner calling reactor)

## Project Artifacts

Paths that are project content (not workspace noise). Skills use this to avoid
filtering or dropping commits that touch these paths.

| Path | What it is |
|------|------------|
| `CLAUDE.md` | Project conventions (build, test, naming) |
| `docs/specs/` | Design specs (historical) |

## Dashboard Worker — casehub-ci-dashboard

The deployed Cloudflare Worker for casehub-all is at
`/Users/mdproctor/claude/casehub/all/docs/worker/`.

**Always deploy via npm — never `npx wrangler deploy` directly:**
```bash
cd /Users/mdproctor/claude/casehub/all/docs/worker
npm run deploy   # runs test-worker.mjs first, blocks on failure
npm test         # run tests only
```

**Always rotate tokens via the script — never manually:**
```bash
bash /Users/mdproctor/claude/casehub/all/docs/worker/rotate-token.sh
```
The script checks for in-progress builds first. Manual rotation during a build
silently drops all in-flight phase writes (secrets are injected at job start).

**KV schema:** the full worker uses `parseScope` → prefix `org:default:topology:casehub-all:`.
If `src/index.js` is < 400 lines, the wrong (simple) worker version is deployed.

**Storage proxy:** uses `env.TURSO.fetch()` service binding — never direct `fetch()`
(same-account workers block direct HTTP calls, returning Cloudflare error 1042).

## Work Tracking

Issue tracking: declined
