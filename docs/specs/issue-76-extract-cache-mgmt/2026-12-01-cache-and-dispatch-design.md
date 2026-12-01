# Cache Architecture and Topology-Aware Dispatch

**Issues:** #76, #79, #80, #77, #81
**Branch:** issue-76-extract-cache-mgmt
**Date:** 2026-12-01

## Overview

Overunity is the build infrastructure for both multi-repo pipelines
(casehub-all) and single-repo CI (individual casehub repos). This design
unifies caching and cross-repo coordination across three execution contexts:

- **L1 (CI):** GitHub Actions via reactor.yml — ephemeral runners, actions/cache
- **L2 (Org proxy):** Cloudflare Worker + R2 — shared Maven Central mirror
- **L3 (Local):** Developer machines via build-all.sh — persistent filesystem

It also replaces casehub's crude `repository_dispatch` cascade with
topology-aware dispatch: a coordinator that knows the dependency graph
and triggers only the repos that actually need rebuilding.

### Motivation

Each casehub repo currently has its own CI workflow (`publish.yml`) that
independently downloads ~1.5GB of Maven dependencies, builds, publishes
to GitHub Packages, and fires `repository_dispatch` events at hardcoded
downstream repos. 30 repos doing this independently means:

- Massive download waste (same deps fetched 30 times)
- Maven Central rate-limiting (429 errors)
- Explosive cascade fan-out (no deduplication, no topology awareness)
- Duplicated build infrastructure (each repo reinvents CI)

The fix: every repo calls reactor.yml, shares a layered cache, and
delegates cross-repo coordination to a topology-aware coordinator.

---

## 1. Cache Policy

A reference document at `docs/cache-policy.md` defines the rules all
layers follow. Each layer enforces them in its own way — there is no
shared code abstraction because the layers operate at different
granularities.

### Rules

| # | Rule | Rationale |
|---|------|-----------|
| 1 | Cache releases permanently | Maven releases are immutable by convention |
| 2 | Never cache SNAPSHOTs | Mutable — caching causes cross-repo contamination |
| 3 | Never cache metadata files | `maven-metadata.xml` changes on every publish |
| 4 | Verify after resolve | Corrupt downloads are the #1 CDN failure mode |
| 5 | Strip own artifacts from dependency cache | Prevents project SNAPSHOTs from polluting the third-party cache |

### Enforcement per layer

| Rule | L1 (reactor.yml) | L2 (R2 proxy) | L3 (local) |
|------|---|---|---|
| Releases permanent | actions/cache with POM-hash key | R2 stores permanently | ~/.m2 persists naturally |
| No SNAPSHOTs | warm-cache strips project's OWN artifacts (cross-project SNAPSHOTs handled by `-nsu` at build time) | Passthrough — no R2 store | Passive — `-nsu` prevents network SNAPSHOT resolution |
| No metadata | N/A (not in actions/cache scope) | Passthrough — no R2 store | N/A |
| Verify after resolve | `provider_validate_artifacts` in build-level.sh (line 100) | Worker validates upstream response code | `validate-cache.sh --heal` available locally |
| Strip own artifacts | warm-cache job step (exists) | Cache rules prevent project artifacts entering R2 | Not applicable — local builds use own artifacts |

---

## 2. L1: Reactor Single-Repo Support (#79)

### What exists

Reactor.yml already handles single-repo builds as a degenerate case of
its multi-repo topology. A single-repo `pipeline.yaml` with one level
and one repo produces a single-entry matrix. Level jobs L2-L7 are
skipped (no repos at those levels). The existing cache infrastructure
works unchanged:

- `warm-cache` job: restore, install deps, strip own artifacts, save
- Per-level: restore dependency cache, restore snapshot cache
- `finalize`: custom eviction for snapshot cache via `gh cache delete`,
  then `cache/save`

### Two distinct caches

L1 manages two caches with different eviction strategies:

**Dependency cache** (key: `deps-{OS}-{project-key}-{hash(build files)}`)
- Third-party Maven Central artifacts
- GitHub-managed 7-day LRU eviction — tolerable because warm-cache
  re-downloads on miss
- Stored at `provider_cache_paths()` (Maven: `~/.m2/repository`)

**Snapshot cache** (key: `{project-key}-{OS}-{SHA}`)
- Project build artifacts from prior levels/runs
- Custom eviction: finalize deletes old entries before saving new ones
- Two patterns from issue #76 are **not yet implemented** and are
  required as part of the L1 audit (Phase 1):
  - **Partial-save:** currently, finalize only saves snapshot cache when
    `build_ok == 'true'`. On partial failure (e.g. L0-L3 green, L4 red),
    no snapshot cache is saved. Fix: save snapshot cache on partial
    success, gated on at least one level succeeding.
  - **Regression guard:** the artifact count is computed in finalize but
    never compared against a previous value. Fix: compare current count
    against the restored baseline; skip save when count decreases
    (prevents partial build overwriting a richer cache from a previous
    full run).
  - **Extraction:** both patterns should be extracted into a reusable
    script (`scripts/save-snapshot-cache.sh`) as issue #76 specifies.
- 10GB per-repo cache limit is the dominant eviction constraint

### What changes

**Audit.** Verify reactor.yml's existing cache handling against the five
policy rules. Expected: most rules already enforced; gaps documented and
fixed.

**Event emission.** Add a dedicated "Classify and emit build event"
step in reactor.yml's finalize job, **separate from** the existing
`update-progress.sh finish` call. The finish command handles dashboard
archival only — event emission is a distinct concern with different
data requirements.

The new step runs after dashboard finalization, before snapshot cache
operations. It:
1. Sources the events backend (`scripts/backends/events/${OVERUNITY_EVENTS_BACKEND}/backend.sh`)
2. Runs cascade classification (git diff for changed paths, commit
   message scan — see §5.4)
3. Calls `events_emit "build.success" "{...}"` with cascade metadata

The step runs in the GitHub Actions context where all required metadata
is available as expressions: `${{ github.repository }}` (repo),
`${{ github.sha }}` (SHA), `${{ github.event.before }}` (diff base).
The finalize job env must include `OVERUNITY_EVENTS_BACKEND` and
`OVERUNITY_EVENT_SUBSCRIBERS` (currently set in level jobs but not in
finalize).

This follows the existing finalize pattern: separate steps for separate
backends (dashboard finalize, storage flush, counter flush — now event
emission). The coordinator subscribes to `build.success` events via
`events.subscribers` in overunity.yaml (Section 5).

**Consumer setup.** Each casehub repo adds:
- `overunity.yaml` — provider, java-version, base-modules, maven-proxy URL
- `pipeline.yaml` — single level with one repo
- `.github/workflows/ci.yml` — one-liner calling `reactor.yml@main`

---

## 3. L2: Org Maven Proxy (#80)

A Cloudflare Worker + R2 bucket deployed once per org. All repos
(CI and local) resolve through it, eliminating cold-start download
latency and Maven Central rate-limiting.

### Location

`infrastructure/maven-proxy/` — shared org-wide infrastructure, not a
backend extension point. Backends are shell scripts exporting functions
sourced by the orchestration layer. The proxy is a standalone HTTP
service consumed directly by Maven via settings.xml.

```
infrastructure/
  maven-proxy/
    worker/
      index.js        ← request handler (~30 lines)
      wrangler.toml   ← R2 binding, route config
    INTERFACE.md       ← operational contract
```

### Request flow

```
Request arrives
  → Extract password from Basic auth header (token)
  → Reject if missing or invalid (401)
  → Check path:
      contains "SNAPSHOT"              → passthrough to Maven Central
      ends with "maven-metadata.xml"   → passthrough to Maven Central
      everything else (releases)       → check R2
        → R2 hit:  serve from R2
        → R2 miss: fetch from Maven Central
            → upstream OK:  store in R2 + serve
            → upstream error: return error (don't cache failures)
  → On R2 error: fall back to Maven Central direct
```

The Worker is a speedup, never a blocker. If R2 is down, the Worker
falls back to Maven Central passthrough.

**Failover:** The proxy is configured as an **additional repository**
(not a `<mirrorOf>` mirror) in settings.xml. Maven resolves from
repositories in declaration order: the proxy is listed first, Maven
Central second. If the proxy is unreachable, Maven falls through to
Central directly. This avoids the fundamental Maven mirror limitation:
mirrors configured via `<mirrorOf>central</mirrorOf>` do NOT support
automatic fallback — when a mirror is unreachable, Maven fails rather
than trying Central. The additional-repository approach provides
transparent failover at zero cost.

**Connection timeout:** The settings.xml server entry for the proxy
must specify a short connection timeout (3 seconds) to make failover
fast. Without this, Maven's default 30-second connection timeout
means each artifact resolution waits 30s before trying Central —
impractically slow for 1500 artifacts. With a 3-second timeout,
worst-case failover overhead is ~75 minutes (and in practice much
less due to Maven's parallel resolution and fast DNS failure).

### Authentication

Token validated on every request via **HTTP Basic auth** (password-as-
token pattern). Maven's settings.xml `<server>` elements provide
credentials via `<username>` and `<password>` fields, which Maven sends
as `Authorization: Basic <base64(username:password)>`. The Worker
extracts the password from the Basic auth header (Base64 decode, split
on `:`, take the password portion) and validates it as the proxy token.
The username is ignored (a dummy value like `proxy` is sufficient).

This follows the same pattern GitHub Packages uses: `actions/setup-java`
generates a `<server>` entry with `GITHUB_ACTOR` as username and
`GITHUB_TOKEN` as password. Maven sends Basic auth; the server validates
the password as the token.

Token management:

- **CI (L1):** Stored as GitHub org secret `MAVEN_PROXY_TOKEN`. Reactor.yml
  injects it into a generated `settings.xml` `<server>` entry during the
  warm-cache job (username: `proxy`, password: `${{ secrets.MAVEN_PROXY_TOKEN }}`).
- **Local (L3):** `build-all.sh` reads from `MAVEN_PROXY_TOKEN` env var
  (or a dotfile) and generates a local `settings.xml` with the same
  `<server>` entry. No manual `~/.m2/settings.xml` editing.

### Configuration

New key in `overunity.yaml`:

```yaml
build:
  maven-proxy: https://maven-cache.casehub.workers.dev
```

Phase 2 adds `OVERUNITY_MAVEN_PROXY` to `read-config.py`'s
`resolve_config()` as `build.get('maven-proxy', '')`. When present,
reactor.yml's warm-cache job generates a `settings.xml` that lists the
proxy as an additional repository before Maven Central. The generated
settings.xml is **appended** to the one `actions/setup-java@v4`
creates (which provides the GitHub Packages `server-id: github`
entry) — both coexist: setup-java provides server credentials, the
proxy config provides repository ordering. When `maven-proxy` is
absent, Maven resolves directly from Central. No breaking change —
existing consumers without the key work exactly as before.

This key should be documented in `docs/configuration.md` alongside the
other build config keys.

### Free-tier fit

Cloudflare R2 free tier: 10GB storage, 10M reads/month, 1M writes/month.

**Worst case (no L1 cache):** 30 repos × 20 builds/day × 1500 artifacts
= 900K reads/day × 30 days = 27M reads/month — 2.7× the free tier.

**Expected (with L1 cache hits):** L1 (actions/cache) has a ~90% hit
rate for dependency caches. On cache hit, Maven resolves from the local
`~/.m2/repository` and never contacts the proxy. Only cache misses
(cold starts, POM hash changes) fall through to L2. At 90% L1 hit rate:
~90K reads/day × 30 = 2.7M reads/month — fits within the 10M free tier.

Releases are immutable, so writes are one-time per artifact. If build
volume exceeds expectations, R2 paid tier is $0.36/million reads — a
high-volume month costs single-digit dollars.

### Provider scope

Phase 2 targets the **Maven provider only**. Overunity supports 6
providers (Maven, Gradle, npm, Rust, dotnet, custom), but Maven is the
only casehub provider currently in use. The proxy configuration uses
Maven-specific settings.xml.

Gradle builds also resolve from Maven Central and would benefit from the
proxy, but Gradle requires different configuration (an `init.gradle`
file or `repositories {}` block in `settings.gradle`). Gradle proxy
support is deferred to a follow-up issue.

---

## 4. L3: Local Backend (#77)

Single-node offline builds for developer machines. Same config
(`overunity.yaml`), different executor.

### Architecture

```
overunity.yaml → read-config.py → source provider
  → read pipeline.yaml for topology → flatten levels → build in order
  → for each repo:
      provider_build_cmd(repo, build_file)   ← build flags from provider
      provider_test_cmd(repo, build_file)     ← test flags from provider
  → Maven -T 1C for per-module parallelism within each level
```

`build-all.sh` sources the provider for **build commands and flags only**.
CI-specific cache functions (`provider_warm_cache_init`,
`provider_warm_cache_repo`, `provider_clear_resolution_cache`) are not
called — local machines don't have the ephemeral-runner problem these
solve. `~/.m2/repository` persists naturally between runs.

### Key behaviors

- **First run:** Downloads all deps (~10 min). After that, fully offline
  with `-nsu` (no SNAPSHOT updates from network).
- **Incremental:** SHA-based skip decision per repo (BUILD/TEST/SKIP).
  Unchanged repos are skipped entirely.
- **L2 integration:** If `maven-proxy` is configured in `overunity.yaml`,
  local builds use it too. Cold starts on a new machine resolve from R2
  instead of Maven Central — dramatically faster initial setup.
- **Validation:** `validate-cache.sh --heal` available locally for
  detecting and fixing corrupt JARs.

### Developer experience

```bash
./build-all.sh               # first: download deps (~10 min)
./build-all.sh               # subsequent: offline (~3 min compile)
./build-all.sh --head        # use repo HEAD instead of verified SHAs
./build-all.sh --skip-tests  # compile only
```

### What exists vs what's new

The script lives at `scripts/build-all.sh` in overunity. It replaces
the existing `parent/build-all.sh` in casehub-all, which has most of
the build logic (aggregator POM, incremental SHA decisions, module
ordering). The casehub-all version is superseded — not wrapped.
Developers invoke it from their casehub-all checkout root:

```bash
.overunity/scripts/build-all.sh          # from casehub-all root
```

New work vs the existing casehub-all version:
- Source overunity's provider for build flags
- Read `overunity.yaml` for config via `read-config.py`
- Generate local `settings.xml` with maven-proxy token when configured
- Read `pipeline.yaml` for build order

---

## 5. Topology-Aware Dispatch (#81)

Replaces casehub's crude `repository_dispatch` cascade with coordinated,
deduplicated, topology-aware cross-repo triggering.

### Current state: crude cascade

Each casehub repo's `publish.yml` hardcodes its downstream repos:

```yaml
- name: Trigger downstream CI
  run: |
    for repo in scaffold openclaw claudony ...; do
      gh api repos/casehubio/$repo/dispatches \
        -f event_type=upstream-published
    done
```

Problems:
- Repos must know their downstreams (tight coupling)
- No deduplication (if A and B both trigger C, C builds twice)
- No topology awareness (fire-and-forget, not ordered)
- Explosive fan-out (platform triggers 13 repos directly)

### New architecture

Three components: event emission, dependency graph, and coordinator.

#### 5.1 Event emission

A dedicated step in reactor.yml's finalize job emits the build event.
This step is **separate from** `update-progress.sh finish` (which
handles dashboard archival) and runs after it, before snapshot cache
operations.

**Checkout depth:** The finalize job's `actions/checkout@v4` step
currently uses the default `fetch-depth: 1` (shallow clone). The
cascade classification step requires git history for `git diff` and
`git merge-base` commands. The finalize checkout must specify
`fetch-depth: 0` (full history). Without this, all three diff
strategies fail silently (the `before` commit, `origin/main`, and
`HEAD~1` are all absent in a depth-1 clone), producing an empty
diff — which means auto-cascade for `pom.xml` changes would never
trigger.

**Finalize step sequence (relevant steps):**

```
Checkout caller repo        → fetch-depth: 0 (required for cascade diff)
Compute build result        → sets build_ok
Finalize CI dashboard       → update-progress.sh finish (dashboard only)
Classify and emit build event → NEW: cascade classification + events_emit
Flush storage               → existing
Flush counters              → existing
Snapshot cache operations   → existing
```

**The new step** sources the events backend and runs inline:

```bash
source .overunity/scripts/backends/events/${OVERUNITY_EVENTS_BACKEND}/backend.sh

# Cascade classification (see §5.4 for diff strategy)
CASCADE=$(bash .overunity/scripts/classify-cascade.sh)

events_emit "build.success" \
  "{\"run_id\":$RUN_ID,\"repo\":\"$REPO\",\"sha\":\"$SHA\",\"cascade\":$CASCADE}"
```

Where `$REPO` = `${{ github.repository }}`, `$SHA` = `${{ github.sha }}`,
`$RUN_ID` = `${{ github.run_id }}` — all available as GitHub Actions
expressions in the finalize job. The finalize job env must add
`OVERUNITY_EVENTS_BACKEND` and `OVERUNITY_EVENT_SUBSCRIBERS` (currently
set in level jobs but missing from finalize).

**Event payload** extends the standard `build.success` schema (defined
in `scripts/backends/events/INTERFACE.md`) with cascade-specific fields:

```json
{
  "type": "build.success",
  "run_id": 12345,
  "repo": "casehubio/engine",
  "sha": "abc123",
  "cascade": true,
  "ts": 1733050200000
}
```

The `cascade` field is determined by path-based intelligence (see §5.4).
The `repo` and `sha` fields are added to the standard payload.

This uses the existing event taxonomy — no new event types are needed.
The coordinator subscribes to `build.success` events via the webhook
backend's subscriber configuration in overunity.yaml:

```yaml
events:
  backend: webhook
  subscribers:
    - name: dispatch-coordinator
      url: https://dispatch.casehub.workers.dev/webhook
      filter: "build.success"
      secret-name: DISPATCH_WEBHOOK_SECRET
```

The `secret-name` field references a GitHub org secret. When present,
the webhook backend computes HMAC-SHA256 of the JSON payload using the
secret value and adds an `X-Webhook-Signature: sha256=<hex>` header to
the POST. The coordinator verifies this signature. The webhook backend
currently has no signing code — the `secret-name` field, HMAC
computation, and signature header are new additions to
`scripts/backends/events/webhook/backend.sh` (Phase 3 deliverable).

The subscriber schema in `read-config.py` must be extended to include
`secret-name` alongside the existing `name`, `url`, and `filter`
fields. The secret value is resolved from GitHub Actions secrets at
runtime (not stored in overunity.yaml).

The extended `build.success` schema (with `repo`, `sha`, `cascade`)
must be reflected in `scripts/backends/events/INTERFACE.md` as part of
Phase 3 deliverables so future events backend implementations include
the cascade fields.

#### 5.2 Dependency graph

The coordinator needs actual Maven dependency edges — not level-based
approximation from pipeline.yaml. Level-based dispatch ("all L1 depends
on all L0") over-approximates and triggers the same repos as the crude
cascade, just in waves.

A script in overunity parses POM files and outputs the cross-repo
dependency graph:

```
platform → engine, eidos, ledger, connectors, worker
engine → scaffold, openclaw, claudony, blocks, ...
ledger → work, qhorus, eidos, clinical, life
qhorus → engine, claudony, drafthouse, devtown, life, blocks
```

The graph is uploaded to the coordinator's Durable Object as
configuration. It must be regenerated when POM dependencies change.

**Staleness detection:** A CI check in casehub-all's pipeline
regenerates the dependency graph from current POM files and compares
it against the stored graph. If they diverge, the check fails — this
surfaces as a PR check failure when someone adds a Maven dependency
without updating the graph. The check runs on any push that modifies
a `pom.xml` file. This is a concrete, enforceable mechanism — not a
"post-commit hook or scheduled job" suggestion.

#### 5.3 Coordinator Worker

A Cloudflare Worker at `infrastructure/dispatch-coordinator/` with a
Durable Object for consistent state.

```
infrastructure/
  dispatch-coordinator/
    worker/
      index.js        ← webhook handler + Durable Object
      wrangler.toml   ← DO binding, GitHub token secret
    INTERFACE.md       ← operational contract
```

**Authentication:** The coordinator verifies incoming webhook requests
via HMAC signature verification. The webhook backend computes
HMAC-SHA256 of each POST payload using the per-subscriber secret
(configured via `secret-name` in `events.subscribers`, see §5.1) and
adds an `X-Webhook-Signature: sha256=<hex>` header. The coordinator
verifies this signature using the shared secret
(`DISPATCH_WEBHOOK_SECRET`, stored as a GitHub org secret and as a
Cloudflare Worker secret). Unsigned or incorrectly signed requests
are rejected with 401.

**Dispatch flow:**

```
Repo X builds successfully
  → Finalize step "Classify and emit build event" runs (§5.1)
  → events_emit sends build.success through webhook backend
  → Webhook backend POSTs to coordinator (HMAC-signed)
  → Coordinator forwards event to Durable Object
  → DO writes event to its state: {repo: X, timestamp: T}
  → DO alarm fires after 30s window
  → DO reads all events in the window
  → Looks up dependency graph: finds direct children of all published repos
  → Deduplicates: each child appears at most once
  → Dispatches reactor runs for each unique child via GitHub API
  → Children build, publish, emit build.success
  → Next generation starts (recursive)
  → Terminates when leaf repos complete (no children to trigger)
  → Maximum cascade depth: 8 generations (matching pipeline topology)
```

**Why Durable Objects, not KV:** KV is eventually consistent — writes
propagate to other Cloudflare colos in ~60 seconds. If two repos
complete simultaneously and their `build.success` events land at
different edge locations, a KV-based batching window shorter than the
propagation delay would miss events and break deduplication. Durable
Objects provide strong consistency via a single global instance: all
events are forwarded to one DO, which handles the timer (via the
Alarms API) and batching window atomically. No multi-colo race
conditions.

**Deduplication mechanism:**

Time-windowed batching via Durable Object state. Within a 30-second
window, if `ledger` and `eidos` both complete and both have `neocortex`
as a downstream, `neocortex` is dispatched once. The DO tracks
dispatched repos with TTL for automatic cleanup.

The 30s window adds minimal latency — for a CI cascade where each
level takes minutes, 30 seconds is negligible. The window size is
configurable.

**Cycle detection:** The coordinator tracks the cascade chain via a
`generation` counter passed through each dispatch. Each dispatched
build includes the current generation number in the event metadata.
The coordinator refuses to dispatch at generation > 8 (matching the
maximum pipeline topology depth of 8 levels). Additionally, the
coordinator tracks repos already in the current cascade chain and
refuses to dispatch a repo that appears in its own ancestry.

**Failure mode — best-effort dispatch:** Cascade dispatch is explicitly
**best-effort**. The webhook backend delivers events with a 5-second
timeout and swallows failures (`2>/dev/null || true`). If the
coordinator is unreachable, webhook delivery fails silently, no
cascade happens, and no error is surfaced to the calling build. This
is acceptable because individual repo CI is fully independent of the
coordinator — a repo's build succeeds or fails on its own merits. Missed
cascades are caught by the next casehub-all full build, which runs
the entire topology regardless of coordinator state. The coordinator is
a latency optimization, not a correctness requirement.

**Concurrent job constraint:**

6 repos × 5 jobs/repo = 30 concurrent jobs can exceed GitHub free tier
(20 concurrent). Mitigations:

1. Coordinator staggers dispatch (30s between repos in the same generation)
2. GitHub concurrency groups prevent duplicate runs per repo
3. Single-repo reactor runs skip unused levels (most run 2-3 jobs, not 5+)

#### 5.4 Cascade intelligence

Not every push needs to cascade. Cascade is **opt-in by default**, with
path-based intelligence to guide the developer.

| Changed paths | Cascade behavior |
|---|---|
| `.md`, `docs/`, `.github/`, `src/test/` | Never — cannot affect downstream builds |
| `pom.xml`, build config | Auto — dependency or version changes propagate |
| `src/main/java` | Suggest — "Java source changed, add `[cascade]` if API-affecting" |
| `[cascade]` in commit message | Force — developer override |
| `[no-cascade]` in commit message | Suppress — developer override |

**Diff strategy:** Reactor.yml's cascade classification step computes
the changed file set using
`git diff --name-only ${{ github.event.before }}...${{ github.sha }}`.
This covers multi-commit pushes (the diff spans the entire push, not
just the last commit). For force-pushes where `github.event.before`
may reference a rewritten commit, the diff falls back to
`git diff --name-only $(git merge-base HEAD origin/main)..HEAD` —
all changes on the branch relative to main. This captures the full
branch diff regardless of commit rewriting (e.g., an amend-push with
5 commits where commit 2 changed `pom.xml` and commit 5 changed
`docs/`). The merge-base pattern is established in the codebase
(`.githooks/pre-push` line 58). If the merge-base can't be determined
(orphan branch), fall back to `HEAD~1..HEAD` as a last resort. The
cascade classification considers the **entire push/branch**, not
individual commits — a push containing both `docs/` changes and
`pom.xml` changes triggers the `pom.xml` rule (auto-cascade wins
over never-cascade).

The commit message overrides (`[cascade]`, `[no-cascade]`) take
precedence over path-based rules. The override is checked across all
commits in the push — any `[cascade]` forces cascade, any
`[no-cascade]` suppresses it (with `[no-cascade]` taking priority
if both appear).

**Safety net:** casehub-all's regular full builds catch anything a missed
cascade annotation would have triggered. No change is permanently
invisible — only temporarily delayed.

#### 5.5 What the cascade currently does that this preserves

- Push to any repo propagates downstream ✓
- Each repo builds independently ✓
- Failure in one repo doesn't block unrelated repos ✓

#### 5.6 What this adds

- No repo needs to know its downstreams (coordinator owns the graph)
- Deduplication (multiple parents completing simultaneously → one child build)
- Topology ordering (dependency-correct, not fire-and-forget)
- Selective cascade (only substantive changes trigger downstream builds)
- Observable (coordinator logs the propagation chain)

---

## 6. Delivery Order

Dependencies between deliverables determine the implementation sequence.

### Phase 1: Cache foundation

**Cache policy doc** — write `docs/cache-policy.md` defining the five
rules and per-layer enforcement. No code changes. Reference for all
subsequent work.

**L1 audit** (#79) — verify reactor.yml against the cache policy. Fix
gaps. Confirm single-repo case works (single-level pipeline, one-entry
matrix). This is mostly verification, not new code.

### Phase 2: Infrastructure

**L2 Maven proxy** (#80) — deploy the Worker + R2 bucket. Add
`maven-proxy` config key to `overunity.yaml` and `read-config.py`.
Update reactor.yml's warm-cache job to generate `settings.xml` when
the proxy is configured. Independent of dispatch — delivers value
immediately.

**L3 local backend** (#77) — create `build-all.sh` that sources the
provider for build flags, reads `overunity.yaml`, and builds in
topology order. Add `settings.xml` generation for the maven-proxy
token. Independent of dispatch.

### Phase 3: Dispatch

**Dependency graph script** — parse POM files, output cross-repo
dependency edges. Prerequisite for the coordinator.

**Coordinator Worker** (#81) — deploy the dispatch Worker + Durable
Object. Implement HMAC-verified webhook handler, time-windowed
batching, deduplication, cycle detection, and GitHub API dispatch.

**Webhook backend HMAC extension** — extend
`scripts/backends/events/webhook/backend.sh` to support per-subscriber
`secret-name` field. When present, compute HMAC-SHA256 of the payload
and add `X-Webhook-Signature` header. Extend the subscriber schema in
`read-config.py` to include `secret-name`.

**Cascade intelligence** — add a dedicated "Classify and emit build
event" step in reactor.yml's finalize job (separate from the dashboard
finalize step). Change finalize checkout to `fetch-depth: 0` (required
for cascade diff commands). Implements path-based classification
(`scripts/classify-cascade.sh`), commit annotation parsing, and
`build.success` event emission with cascade metadata. Add
`OVERUNITY_EVENTS_BACKEND` and `OVERUNITY_EVENT_SUBSCRIBERS` to the
finalize job env. Update `scripts/backends/events/INTERFACE.md` with
the extended `build.success` schema (`repo`, `sha`, `cascade` fields).

**Migration** — incrementally remove hardcoded `repository_dispatch`
loops from each casehub repo's `publish.yml`. This cannot be atomic
across 30 repos.

**Migration order:** dependency-leaf repos first (they have no
downstreams to cascade to), working upward to roots. This minimizes
the coexistence window where both crude cascade and coordinator
dispatch are active.

**During transition:** migrated repos emit `build.success` events
(coordinator dispatches children). Unmigrated repos still fire crude
`repository_dispatch` and may duplicate-trigger migrated children.
GitHub concurrency groups (§5.3) prevent duplicate runs: if a
migrated child receives both a coordinator dispatch and a crude
cascade trigger, the concurrency group ensures only one run executes.

**Completion gate:** a CI check that verifies no repo still has
`repository_dispatch` loops in its `publish.yml`. Once all 30 repos
pass this check, the crude cascade infrastructure can be removed and
the migration is complete.

### Phase 4: Cleanup

**Close #76** — after Phase 1 delivers the two patterns #76 specifies
(partial-save, regression guard) and the extraction into
`scripts/save-snapshot-cache.sh`. These are implemented as part of the
L1 audit, not merely acknowledged. #76 cannot be closed until the
implementation is verified in reactor.yml.

---

## References

- `scripts/validate-cache.sh` — existing cache integrity verification
- `scripts/providers/INTERFACE.md` — provider function contracts (8 cache-related)
- `.github/workflows/reactor.yml` lines 213-329 — warm-cache job
- `.github/workflows/reactor.yml` lines 1276-1314 — finalize snapshot cache management
- `scripts/build-level.sh` — build lifecycle (cache path usage)
- `docs/configuration.md` lines 129-132 — cache config documentation
- `tests/fixtures/sample-pipeline.yaml` — 8-level topology fixture
- casehub `engine/.github/workflows/publish.yml` — canonical cascade pattern (14 downstream repos)
- casehub `platform/.github/workflows/publish.yml` — largest upstream trigger list
- casehub `parent/.github/workflows/build-all.yml` — centralized orchestrator with SHA-based incremental builds
- Issue #76 — extract cache management (partial-save, regression guard)
- Issue #79 — repo-level warm cache
- Issue #80 — org-level Maven proxy (Worker + R2)
- Issue #77 — local backend offline builds
- Issue #81 — topology-aware dispatch
- Decision review `issue-76-decision-20261201-215026/responses/reviewer-1.md` — 16 findings, 7 decisions revised
