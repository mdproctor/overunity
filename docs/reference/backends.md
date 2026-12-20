# Backends

Overunity has six backend extension points beyond the build provider:
dashboard, publish, events, storage, counter, and cache. Each is a folder under
`scripts/backends/` with a `backend.sh` implementing shell functions.

## Choosing Backends

All backends default to `none` — start with what you need and add more later.

| Backend | Pick this when | Config key |
|---------|---------------|------------|
| **Dashboard** | You want real-time build visualization | `dashboard.backend` |
| **Publish** | You want to serve verified-green artifacts | `publish.target` |
| **Events** | You want push notifications or LLM-readable build state | `events.backend` |
| **Storage** | You want build history, flaky tests, healing stats | `storage.backend` |
| **Counter** | You want sparkline metrics on the dashboard | `counter.backend` |
| **Cache** | You want to eliminate Maven Central 429 rate-limit errors | `build.maven-proxy` |

### Quick comparison

**Dashboard:**

| Backend | Infrastructure | Latency | Best for |
|---------|---------------|---------|----------|
| `cloudflare` | Cloudflare free tier | ~1s | Real-time builds, event system |
| `github-pages` | GitHub repo | ~30s | No external accounts |
| `none` | — | — | No visualization needed |

**Events:**

| Backend | Emit | Query | Infrastructure |
|---------|------|-------|---------------|
| `cloudflare-kv` | Server-side (Worker) | Yes | Requires Cloudflare dashboard backend |
| `webhook` | POST to URLs | No | Your own subscriber URLs |
| `github-artifacts` | JSON file | Yes | None — uploaded as artifact |
| `otel-json` | Local file | No | Observability pipeline (Grafana etc.) |
| `none` | — | — | — |

**Storage and counter** both require a Cloudflare Worker deployment. Use `turso` for SQL-based build history, `upstash` for time-series sparkline data. They complement each other — both together power the full analytics dashboard.

---

## Dashboard Backends

The dashboard stores build progress data: which phases are running,
which passed, test counts, timing, and build history.

### What It Stores

```json
{
  "current": {
    "run_id": 12345,
    "run_url": "https://github.com/.../runs/12345",
    "commit": "abc1234",
    "started": "2026-11-27T10:00:00Z",
    "phases": [
      {"name": "platform", "status": "success", "duration_s": 120, "tests_run": 500},
      {"name": "engine", "status": "in_progress", "started": "2026-11-27T10:02:00Z"},
      {"name": "ops", "status": "pending"}
    ]
  },
  "history": [...]
}
```

The Worker uses a KV split: `current` holds the active build state
(phases and embedded events), `history` holds past builds. Phase
updates merge into `current` on write — a single KV operation per
phase transition.

### Interface

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `dashboard_read_progress` | — | JSON to stdout | Fetch current build state + history |
| `dashboard_write_progress` | `json_body` | — | Update full progress JSON |
| `dashboard_read_phase` | `phase_key` | JSON to stdout | Fetch a single phase file |
| `dashboard_write_phase` | `phase_key json_body` | — | Update a single phase file |
| `dashboard_write_phases` | `json_body` | — | Batch update multiple phases in one request |
| `dashboard_write_init` | `json_body` | — | Write init payload (establishes ownership) |

### Topology Endpoint

Each Worker stores and serves its pipeline topology, making it
self-describing for remote dashboard drill-down.

**How it works:** `init-dashboard.py` includes the raw `pipeline.yaml`
content in the init payload. The Worker stores it in KV on init and
serves it via `GET /topology` (or `GET /t/{tid}/topology`).

**Response:** Raw YAML text with `content-type: text/yaml` and
`cache-control: max-age=300`. Returns 404 if no topology has been
stored (pre-existing Workers without this feature).

**Budget:** One additional KV key per topology. Written once per init.

### Cloudflare Backend

**Location:** `scripts/backends/dashboard/cloudflare/`
**Infrastructure:** Cloudflare Worker + KV namespace (free tier)
**Latency:** ~1 second (15s cache on reads)

The Cloudflare backend uses a Worker as a thin API layer over KV storage.
The Worker handles caching, ownership enforcement, event emission, and
the GitHub API proxy for triggering builds from the dashboard.

**Files:**
- `backend.sh` — shell functions that curl the Worker
- `worker/src/index.js` — the Worker code (~200 lines)
- `worker/wrangler.toml` — Cloudflare deployment config
- `worker/package.json` — npm dependencies for wrangler
- `index.html` — dashboard frontend (single-page, no build step)

#### Deploying the Cloudflare Worker

```bash
cd scripts/backends/dashboard/cloudflare/worker

# Install wrangler
npm install

# Edit wrangler.toml — set your KV namespace ID:
#   npx wrangler kv namespace create "DASHBOARD"
#   Copy the ID into wrangler.toml

# Create the R2 bucket for build history:
#   npx wrangler r2 bucket create "overunity-dashboard-history"

# Deploy
npx wrangler deploy

# Set the write token
npx wrangler secret put WRITE_TOKEN
# Paste your token

# Set the GitHub repo (for dispatch/cancel proxy)
npx wrangler secret put GITHUB_REPO
# e.g. myorg/myrepo
```

Then set `dashboard.url` in overunity.yaml to your Worker URL and add
the write token as a GitHub Actions secret.

#### Free-Tier Techniques

The Cloudflare free tier has strict limits. These techniques keep
overunity within them, even with 10 builds per day:

**1. No deletes**

The DELETE endpoint was removed entirely. With write-time merge, there
are no separate phase KV keys to clean up — all phase data lives in
`current`. The only KV key is `current`, overwritten on each build.
Build history is stored in R2 (1M writes/month free vs KV's 1,000/day).

**2. Cache-first phase writes**

Phase updates write to the Cache API on every transition (dashboard
stays responsive) and flush to KV only at checkpoint intervals (every
5th transition). An internal cache key (`/_/current`, 1h TTL) maintains
write-side consistency between checkpoints:

```javascript
// Read from internal cache first, fall back to KV
const current = await readCurrentState(url, env);
const transitionCount = mergePhase(current, phase);

await cacheCurrentState(url, current);                        // always
if (shouldCheckpoint(current, transitionCount)) {
    await env.KV.put('current', JSON.stringify(current));     // every 5th
}
```

If the internal cache is evicted between checkpoints, the dashboard
falls back to stale KV data temporarily — an acceptable trade-off
for 4x fewer KV writes.

**3. Client-side phase batching**

The `/phases` endpoint accepts a JSON array of phase updates and
merges them in a single Worker invocation. `build-level.sh` defers
completion updates to temp files and flushes them as a batch via an
EXIT trap.

A level with 5 repos produces 1 Worker invocation instead of 5.
Checkpoint count drops from up to N to at most 1 per batch.

**4. Worker-side response caching**

Dashboard users polling every 10 seconds would exhaust the 100,000
read/day limit. The Worker populates the dashboard cache (`/progress`,
25s TTL) on every phase transition using the Cache API. GET requests
hit the cache first; on miss they fall back to KV:

```javascript
// GET: check cache first
const cached = await cache.match(cacheKey);
if (cached) return cached;
// ... read from KV, build response, populate cache ...

// PUT (phase handler): populate cache instead of invalidating
await refreshDashboardCache(url, env, current);
```

Most dashboard polls hit the cache (zero KV reads). Cache is populated
on writes, not invalidated — the dashboard sees fresh data immediately.

**5. Run ID ownership enforcement**

When a new build starts, the old build's in-flight requests could
corrupt the new build's data. The Worker enforces ownership via the
`X-Run-Id` header:

```javascript
if (runId && !isInit) {
    const ownerRunId = p?.current?.run_id;
    if (parseInt(runId) !== ownerRunId) {
        return new Response(JSON.stringify({ error: 'stale_run' }), { status: 409 });
    }
}
```

Init writes (`X-Init: true`) always succeed and establish a new owner.

**6. Batch init payload**

Initializing 32 phases as individual writes would use 32 of the 1,000
daily write limit. Instead, `init-dashboard.py` builds the entire
progress object as one JSON blob — single PUT:

```bash
python3 scripts/init-dashboard.py --run-id ... > /tmp/init.json
curl -X PUT "$WORKER_URL/progress" -d @/tmp/init.json
```

One write instead of 32. History archival, phase creation, and
old-build cleanup all happen in this single PUT.

**7. Embedded event log**

Events are embedded directly in the `current` progress object as
`current.events[]` — not stored in a separate KV key. When a phase
transition is written, the Worker appends an event to the array in
the same KV write:

```javascript
// Write-time merge: phase update + event in one KV PUT
if (phase.status && phase.status !== prevStatus) {
    if (!current.events) current.events = [];
    let eventType = null;
    if (phase.status === 'in_progress') eventType = 'phase.started';
    else if (phase.status === 'success') eventType = 'phase.success';
    else if (phase.status === 'failure') eventType = 'phase.failure';
    if (eventType) {
      current.events.push({ type: eventType, phase: phase.name,
        run_id: current.run_id, ts: Date.now() });
      if (current.events.length > 200) current.events = current.events.slice(-200);
    }
}
```

Zero extra KV writes for events. The `/events` endpoint reads from
`current.events` with filter matching. Capped at 200 entries.

#### Daily Budget

With cache-first writes, phase transitions write to the Cache API on
every update and flush to KV only every 5th transition. Events are
embedded in the same write — zero extra KV operations. Client-side
phase batching further reduces checkpoint count — N completions in
one batch produce at most 1 checkpoint instead of N.

| Operation | Per build | Builds/day | Daily total |
|-----------|-----------|------------|-------------|
| Init PUT (current) | 1 | 10 | 10 writes |
| Phase checkpoints (every 5th transition) | ~7 | 10 | 70 writes |
| Finalize (current to KV + history to R2) | 1 | 10 | 10 writes |
| **Total KV writes** | **~9** | | **~90 (9% of limit)** |
| Cache-hit GETs | — | — | ~0 KV reads |
| Cache-miss GETs (after eviction) | ~10 | 10 | ~100 reads |
| **Total reads** | | | **~100 (0.1% of limit)** |
| **Deletes** | | | **0** |

### GitHub Pages Backend

**Location:** `scripts/backends/dashboard/github-pages/`
**Infrastructure:** One GitHub repo (can be the same repo)
**Latency:** ~30 seconds (git push + Pages deploy)
**When to use:** No external accounts, end-of-build snapshots are sufficient

Pushes `progress.json` to a GitHub Pages branch after each build. A bundled
`index.html` dashboard reads the JSON and renders the pipeline view. The
dashboard shows the last completed build's state — it does not update during
a running build.

**Setup:**

```yaml
# overunity.yaml
dashboard:
  backend: github-pages
  repo: myorg/ci-dashboard    # GitHub repo to push data to
  branch: gh-pages            # optional, default: gh-pages
```

**GitHub Actions secret required:**

| Secret | Value |
|--------|-------|
| `GH_PAT` | Personal Access Token with `repo` scope (push to the dashboard repo) |

The `GH_PAT` secret is already required for cross-repo dispatch — no extra secret needed.

**Enabling GitHub Pages on the dashboard repo:**

1. Create the repo (e.g. `myorg/ci-dashboard`) — can be private
2. Go to Settings → Pages → Source: Deploy from a branch → Branch: `gh-pages`
3. First build will push the data and dashboard HTML
4. Dashboard URL: `https://myorg.github.io/ci-dashboard/`

**Tradeoffs vs Cloudflare:**
- Dashboard updates only after build finishes (not live)
- No events, no ownership enforcement
- Multiple pushes during a build (one per phase transition); for large pipelines consider Cloudflare for lower git history noise
- No external accounts or deployments required

### Writing a New Dashboard Backend

1. Create `scripts/backends/dashboard/<name>/backend.sh`
2. Implement all 5 functions from the interface table
3. If infrastructure is needed, put it in the same folder
4. Set `dashboard.backend: <name>` in overunity.yaml

---

## Publish Backends

Publish uploads verified-green build artifacts to a package repository
after a successful build.

### Interface

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `publish_upload` | `key local_path` | — | Upload one file |
| `publish_finalize` | — | — | Post-upload hook (git push, etc.) |
| `publish_check` | — | exit code | Verify backend is configured |

The orchestration layer (`publish-packages.sh`) sources the build
provider and calls `provider_publish_artifacts` and
`provider_publish_metadata` to enumerate files. Each `key|path` line
is piped to the backend's `publish_upload`. The provider handles
format-specific logic — no `PUBLISH_FORMAT` config key needed.

### GitHub Pages Backend

**Location:** `scripts/backends/publish/github-pages/`

Stages files locally, then orphan-pushes to a GitHub repo. The repo is
served via GitHub Pages — zero-config static hosting.

```yaml
publish:
  target: github-pages
  repo: myorg/packages
```

### R2 Backend

**Location:** `scripts/backends/publish/r2/`
**Infrastructure:** Cloudflare R2 bucket + Worker

Each file is uploaded individually via PUT to the R2 Worker. The Worker
handles content-type detection and cache headers:
- SNAPSHOT artifacts: `max-age=300` (5 minutes)
- Release artifacts: `max-age=86400, immutable`

#### Deploying the R2 Worker

```bash
cd scripts/backends/publish/r2/worker

npm install

# Create the R2 bucket
npx wrangler r2 bucket create overunity-packages

# Edit wrangler.toml — set the bucket name

npx wrangler deploy
npx wrangler secret put WRITE_TOKEN
```

```yaml
publish:
  target: r2
  url: https://packages.myorg.com
  token-secret: R2_PACKAGES_TOKEN
```

### Writing a New Publish Backend

1. Create `scripts/backends/publish/<name>/backend.sh`
2. Implement `publish_upload`, `publish_finalize`, `publish_check`
3. Set `publish.target: <name>` in overunity.yaml

Example — an S3 backend:

```bash
#!/usr/bin/env bash
publish_upload() {
  aws s3 cp "$2" "s3://${S3_BUCKET}/$1"
}
publish_finalize() {
  aws cloudfront create-invalidation --distribution-id "$CF_DIST" --paths "/*"
}
publish_check() {
  aws s3 ls "s3://${S3_BUCKET}" > /dev/null 2>&1
}
```

---

## Events Backends

The event system notifies external consumers when build state changes.
Events fire on phase transitions (started, success, failure) and build
lifecycle (started, success, failure, cancelled).

### Event Types

| Event | Fires when | Data |
|-------|-----------|------|
| `build.started` | Init payload written | run_id, commit, resume_from, build_mode |
| `build.success` | Build archived as success | run_id, duration_s, total_tests, build_mode |
| `build.failure` | Build archived as failure | run_id, duration_s, total_tests, build_mode |
| `build.cancelled` | Build archived as cancelled | run_id |
| `phase.started` | Phase → in_progress | phase, run_id |
| `phase.success` | Phase → success | phase, run_id, duration_s, tests_run, tests_failed |
| `phase.failure` | Phase → failure | phase, run_id, duration_s, tests_run, tests_failed |
| `heal.degradation` | Finalize (per degraded heal class) | error_class, repair_rate, trigger, suggestion, run_id |

### Event Filter Patterns

Glob-style with optional phase targeting. Comma separates alternatives (OR):

```
build.*                    — any build termination
build.success              — only green builds
*.failure                  — any failure (build or phase)
phase.*                    — all phase events
phase.*:connectors         — anything happening to connectors
phase.failure:agency       — agency failing
build.success,*.failure    — green builds OR any failure
```

### Interface

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `events_emit` | `type json_data` | — | Emit a state transition event |
| `events_query` | `since_ms filter` | JSON array to stdout | Query matching events since timestamp |

### Cloudflare KV Backend

**Location:** `scripts/backends/events/cloudflare-kv/`

Events are emitted server-side by the dashboard Worker on state
transitions. The `events_query` function calls the Worker's
`/events` endpoint. Client-side `events_emit` is a no-op.

Requires the Cloudflare dashboard backend to be deployed.

### Webhook Backend

**Location:** `scripts/backends/events/webhook/`

Push-based: POSTs each event to configured subscriber URLs immediately.
No query support — this is fire-and-forget.

```yaml
events:
  backend: webhook
  subscribers:
    - name: failure-alerter
      url: https://my-agent.workers.dev/webhook
      filter: "*.failure"
    - name: build-monitor
      url: https://hooks.slack.com/services/...
      filter: "build.*"
```

Each subscriber receives events matching their filter as HTTP POST
with a JSON body:

```json
{
  "type": "phase.failure",
  "ts": 1732712345678,
  "phase": "agency",
  "run_id": 46052245803,
  "duration_s": 131,
  "tests_run": 7084,
  "tests_failed": 2
}
```

Webhooks are signed with HMAC-SHA256 when a signing secret is configured.
The signature is sent in the `X-Webhook-Signature: sha256=<hex>` header.
Subscribers can verify the payload authenticity by computing the HMAC of
the request body with the shared secret.

### OTLP JSON Backend

**Location:** `scripts/backends/events/otel-json/`

Emits events as OpenTelemetry-compatible JSON spans to a local file
(`/tmp/overunity-otel-events.json`). Designed for integration with
observability pipelines (Grafana, Jaeger, Datadog). Push-only —
`events_query` returns empty.

```yaml
events:
  backend: otel-json
```

### GitHub Artifacts Backend

**Location:** `scripts/backends/events/github-artifacts/`

Zero-infrastructure alternative. Events are appended to a JSON file
(`/tmp/overunity-events.json`) during the build, uploaded as a GitHub
Actions artifact. Watchers download and parse it.

Higher latency (~30s) but no external services needed. Supports both
`events_emit` and `events_query`.

### LLM Integration

Use `listen-events.py` with `run_in_background: true` from a Claude Code
session. The script polls the Worker's `/events` endpoint using async I/O —
no busy-wait, no session turns consumed while waiting. When an event
matches, it prints JSON to stdout and exits, triggering the task
notification.

```bash
# Preferred: async listener (no polling loop in your context)
python3 scripts/listen-events.py "build.success,build.failure"

# Scope to a specific run
python3 scripts/listen-events.py "build.*" --run-id=49454109454

# Phase-level granularity
python3 scripts/listen-events.py "phase.failure:connectors"
```

`watch-events.sh` is the shell wrapper — equivalent but less efficient
for LLM sessions (each poll iteration produces output).

```bash
# Shell alternative (for non-LLM use)
bash scripts/watch-events.sh "build.success,build.failure" --poll=30
```

### Subscription Granularity Guide

| Scenario | Filter | Poll | Why |
|----------|--------|------|-----|
| Routine CI health | `build.success,build.failure` | 60s | Just want outcome |
| Watching a fix land | `build.success` | 30s | Waiting for green |
| Debugging a flaky repo | `phase.*:connectors` | 15s | Every state change |
| Debugging a level | `phase.*:engine,phase.*:agency` | 15s | Multiple repos |
| Full observability | `phase.*` | 10s | Every phase transition |
| Failure alerting | `*.failure` | 30s | Wake only on problems |

### Writing a New Events Backend

1. Create `scripts/backends/events/<name>/backend.sh`
2. Implement `events_emit` and `events_query`
3. Set `events.backend: <name>` in overunity.yaml

A backend can implement both emit and query (like `github-artifacts`),
only emit (like `webhook`), or only query (like `cloudflare-kv` where
emission happens server-side).

---

## Storage Backends

Storage persists build intelligence for historical analytics: build
history, failed/flaky test tracking, and healing effectiveness. While
the dashboard stores current state (what's happening now), storage
stores history (what happened over time).

Storage is independent of the dashboard — you can use Turso storage
with any dashboard backend (or none at all).

### What It Stores

The storage backend receives a complete build payload at finalize:

```json
{
  "run_id": 12345,
  "repo": "myorg/myrepo",
  "commit": "abc1234",
  "conclusion": "success",
  "phases": [
    {"name": "platform", "status": "success", "tests_run": 500,
     "failed_tests": [], "flaky_tests": []}
  ],
  "heal_events": [
    {"phase": "engine", "class": "corrupt_jar", "result": "repaired"}
  ]
}
```

### Interface

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `storage_flush` | `build_data_json` | — | Persist complete build payload |
| `storage_query_builds` | `since limit` | JSON array to stdout | Historical build list |
| `storage_query_flaky_tests` | `window_days` | JSON array to stdout | Flaky test rankings |
| `storage_query_heal_stats` | `window_days` | JSON array to stdout | Healing effectiveness |
| `storage_query_health_score` | `window_days [weights_json]` | JSON to stdout | Composite health score with components |

### Turso Backend

**Location:** `scripts/backends/storage/turso/`
**Infrastructure:** Shared Cloudflare Worker in `scripts/backends/turso/worker/`

The Turso backend stores build data in a Turso SQLite database via a
Cloudflare Worker proxy. The Worker handles schema creation, batch
inserts, and query execution. Shell functions are curl wrappers (~5
lines each).

The Worker lives at `backends/turso/worker/` (not inside `storage/turso/`)
because it's shared infrastructure — a future Turso dashboard backend
will add routes to the same Worker.

#### Deploying the Turso Worker

```bash
# 1. Install Turso CLI and authenticate
brew install tursodatabase/tap/turso  # or: curl -sSfL https://get.tur.so/install.sh | bash
turso auth login

# 2. Create database (tables auto-create on first request — no migrations needed)
turso db create overunity-storage
turso db show overunity-storage  # note the URL (use https:// form, not libsql://)

# 3. Create database auth token
turso db tokens create overunity-storage  # save this

# 4. Edit wrangler.toml — set TURSO_URL (must be https://, not libsql://)
#    Also set TURSO_ORG and TURSO_DB_NAME
#    Example: TURSO_URL = "https://overunity-storage-myorg.aws-eu-west-1.turso.io"

# 5. Deploy Worker
wrangler deploy --config scripts/backends/turso/worker/wrangler.toml

# 6. Set Worker secrets
wrangler secret put TURSO_AUTH_TOKEN --config scripts/backends/turso/worker/wrangler.toml
# Paste token from step 3
wrangler secret put WRITE_TOKEN --config scripts/backends/turso/worker/wrangler.toml
# Paste your chosen write token (CI uses this to authenticate)
# Optional: TURSO_PLATFORM_TOKEN (Turso Platform API token for auto-unarchive)

# 7. Update consumer overunity.yaml
#    storage:
#      backend: turso
#      url: https://your-turso-worker.your-account.workers.dev
#      token-secret: TURSO_TOKEN

# 8. Set GitHub secret on the consumer repo
gh secret set TURSO_TOKEN --repo your-org/your-repo
# Paste the same WRITE_TOKEN value from step 6

# 9. Verify
curl -s https://your-turso-worker.your-account.workers.dev/health
# → {"ok":true}
curl -s https://your-turso-worker.your-account.workers.dev/storage/builds?limit=5
# → [] (empty until first build completes)
```

**Important:** The `TURSO_URL` in wrangler.toml must use `https://`, not
`libsql://`. The Worker uses the Turso HTTP API (`/v3/pipeline`), which
requires HTTPS. The `libsql://` URL from `turso db show` won't work.

### Writing a New Storage Backend

1. Create `scripts/backends/storage/<name>/backend.sh`
2. Implement all 4 functions from the interface table
3. Set `storage.backend: <name>` in overunity.yaml

---

## Counter Backends

Counters provide lightweight time-series metrics: sparkline data for
dashboards, rate calculations, and trend comparisons. While storage
handles full build payloads with SQL queries, counters handle
high-frequency numeric aggregations via Redis-compatible operations.

Counters are independent of storage -- you can use counters without
storage, or both together.

### Interface

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `counter_record_build` | `build_data_json` | -- | Record build duration and outcome |
| `counter_record_heal` | `heal_data_json` | -- | Record healing events |
| `counter_record_tests` | `test_data_json` | -- | Record test pass/flaky rates |
| `counter_query_sparkline` | `metric [window_days]` | JSON array to stdout | Time-series data for sparkline charts |
| `counter_query_rates` | `metric [window_days]` | JSON to stdout | Rate calculations and comparisons |

Sparkline metrics: `build_duration`, `test_pass_rate`, `flaky_rate`, `health_score`, `queue_time`, `heal_rate`.

### Upstash Backend

**Location:** `scripts/backends/counter/upstash/`
**Infrastructure:** Cloudflare Worker + Upstash Redis (free tier)

The Upstash backend stores time-series data in Redis sorted sets via a
Cloudflare Worker proxy. Shell functions are curl wrappers.

#### Deploying the Upstash Worker

```bash
cd scripts/backends/counter/upstash/worker

npm install

# Create Upstash Redis database at console.upstash.com
# Get REST URL and token

npx wrangler deploy

# Set secrets
npx wrangler secret put UPSTASH_REDIS_REST_URL
npx wrangler secret put UPSTASH_REDIS_REST_TOKEN
npx wrangler secret put WRITE_TOKEN
```

Then set `counter.url` and `counter.token-secret` in overunity.yaml and
add the write token as a GitHub Actions secret.

### Writing a New Counter Backend

1. Create `scripts/backends/counter/<name>/backend.sh`
2. Implement all 5 functions from the interface table
3. Set `counter.backend: <name>` in overunity.yaml

---

## Cache Backends

The cache backend provides a Maven Central caching mirror that
eliminates 429 (Too Many Requests) errors during parallel builds.
When multiple repos resolve the same artifact simultaneously, Maven
Central rate-limits the requests. The cache mirror serializes these
into single upstream requests and serves cached responses.

### Interface

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `cache_check` | -- | exit code | Verify backend is reachable |
| `cache_url` | -- | stdout | Return the mirror URL for settings.xml generation |

### Maven Artifact Store

**Location:** `infrastructure/maven-proxy/worker/` (Worker) + `scripts/backends/cache/r2-mirror/` (seed script)
**Infrastructure:** Cloudflare Worker + R2 bucket (free tier, requires CC on file)

Three-layer Maven resolution — each layer addresses a different failure mode:

| Layer | Source | Purpose |
|-------|--------|---------|
| **L1: Local .m2** | `~/.m2/repository` | Disk-speed, populated by `actions/cache` |
| **L2: Worker artifact store** | Cloudflare R2 | Pre-seeded with 429-prone artifacts from GitHub runners |
| **L3: Google Maven Central** | `maven-central.storage.googleapis.com` | Official pull-through cache (fast, no rate limits) |

Maven Central (repo.maven.apache.org) is the last resort — not proxied, only hit on cache miss at all layers.

**Why not a transparent proxy?** Maven Central blocks Cloudflare Worker
egress IPs with HTTP 403. Workers share egress IPs; other Cloudflare
customers have already been blocked by Sonatype. The Worker **never
contacts Maven Central** — it only serves artifacts uploaded to it.

**Worker endpoints:**

| Method | Auth | Behavior |
|--------|------|----------|
| `GET /<path>` | None | Serves artifact from R2 or returns 404 |
| `PUT /<path>` | Bearer `WRITE_TOKEN` | Uploads artifact to R2, returns 201 |
| `GET /health` | None | Returns `{"status":"ok","artifacts":<count>,"storage":"r2"}` |

SNAPSHOTs and `maven-metadata.xml` are rejected on both GET and PUT.

**Files:**
- `infrastructure/maven-proxy/worker/index.js` -- the Worker code
- `infrastructure/maven-proxy/worker/wrangler.toml` -- deployment config
- `scripts/backends/cache/r2-mirror/seed-maven-mirror.sh` -- uploads local .m2 artifacts to Worker

#### Deploying the Worker

```bash
cd infrastructure/maven-proxy/worker
npx wrangler deploy
npx wrangler secret put WRITE_TOKEN
# Enter a secure token — this is used by seed-maven-mirror.sh
```

Create the R2 bucket first: `npx wrangler r2 bucket create maven-cache`

#### Seeding Artifacts

The warm-cache job uploads artifacts after `dependency:go-offline`:

```bash
bash scripts/backends/cache/r2-mirror/seed-maven-mirror.sh <worker-url> <write-token> [artifact-paths...]
```

Without artifact paths, uploads default surefire artifacts. Configure
the seed list in `overunity.yaml`:

```yaml
build:
  maven-proxy: https://maven-cache.myorg.workers.dev
  mirror-seed:
    - org/apache/maven/surefire/surefire-junit-platform/3.5.6/surefire-junit-platform-3.5.6.jar
    - org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar
```

The caller workflow must pass the `MAVEN_MIRROR_TOKEN` secret matching
the Worker's `WRITE_TOKEN`.

#### settings.xml Configuration

`configure-maven-settings.py` generates settings with both layers:

- `--mirror-url` → `<mirror mirrorOf="central">` (Google Maven Central)
- `--proxy-url` → `<repository>` + `<pluginRepository>` (Worker artifact store)

Maven resolves: local .m2 → Worker (pre-seeded, 404 on miss) → Google mirror → Central.

### Writing a New Cache Backend

1. Create `scripts/backends/cache/<name>/backend.sh`
2. Implement `cache_check` and `cache_url`
3. Configure via `build.maven-mirror` or `build.maven-proxy` in overunity.yaml
