# Backends

Overunity has three backend extension points beyond the build provider:
dashboard, publish, and events. Each is a folder under `scripts/backends/`
with a `backend.sh` implementing shell functions.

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

Phase files are stored separately per-phase per-run (`phase-{runId}-{name}`)
for parallel-safe writes. The dashboard merges them on read.

### Interface

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `dashboard_read_progress` | — | JSON to stdout | Fetch current build state + history |
| `dashboard_write_progress` | `json_body` | — | Update full progress JSON |
| `dashboard_read_phase` | `phase_key` | JSON to stdout | Fetch a single phase file |
| `dashboard_write_phase` | `phase_key json_body` | — | Update a single phase file |
| `dashboard_write_init` | `json_body` | — | Write init payload (establishes ownership) |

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

**1. TTL-based expiry instead of deletes**

Phase files are per-build ephemeral data. Instead of deleting them when
a build finishes (which counts against the 1,000 delete/day limit),
every PUT includes a 24-hour TTL:

```javascript
const kvOptions = key.startsWith('phase-') ? { expirationTtl: 86400 } : {};
await env.KV.put(key, body, kvOptions);
```

Result: zero deletes. The DELETE endpoint was removed entirely.

**2. Parallel-safe phase files**

Multiple parallel jobs (e.g. 5 L6 stacks) can't safely read-modify-write
a shared KV key. Instead, each phase writes its own KV key
(`phase-{runId}-{phaseName}`). The Worker merges them on GET:

```javascript
// On GET /progress: read base, then merge phase files
const phases = data.current.phases.filter(p => p.status !== 'success');
await Promise.all(phases.map(async p => {
    const pd = await env.KV.get(`phase-${runId}-${name}`);
    if (pd) Object.assign(match, JSON.parse(pd));
}));
```

N parallel writes become N independent PUTs (no contention). One
read-time merge gives a consistent view.

**3. Worker-side response caching**

Dashboard users polling every 10 seconds would exhaust the 100,000
read/day limit. The Worker caches GET responses for 15 seconds using
Cloudflare's Cache API:

```javascript
// GET: check cache first
const cached = await cache.match(cacheKey);
if (cached) return cached;
// ... read from KV, build response ...
await cache.put(cacheKey, response.clone());

// PUT: invalidate cache
await cache.delete(new Request(progressUrl));
```

Most dashboard polls hit the cache (zero KV reads). KV is only read
after a PUT — which happens once per phase transition.

**4. Run ID ownership enforcement**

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

**5. Batch init payload**

Initializing 32 phases as individual writes would use 32 of the 1,000
daily write limit. Instead, `init-dashboard.py` builds the entire
progress object as one JSON blob — single PUT:

```bash
python3 scripts/init-dashboard.py --run-id ... > /tmp/init.json
curl -X PUT "$WORKER_URL/progress" -d @/tmp/init.json
```

One write instead of 32. History archival, phase creation, and
old-build cleanup all happen in this single PUT.

**6. Event log in a single KV key**

Events are appended to one KV key (`event-log`) as a JSON array,
capped at 500 entries with a 24h TTL:

```javascript
async function emitEvent(env, type, data) {
    const events = JSON.parse(await env.KV.get('event-log') || '[]');
    events.push({ type, ts: Date.now(), ...data });
    if (events.length > 500) events.splice(0, events.length - 500);
    await env.KV.put('event-log', JSON.stringify(events), { expirationTtl: 86400 });
}
```

#### Daily Budget

| Operation | Per build | Builds/day | Daily total |
|-----------|-----------|------------|-------------|
| Init PUT (progress) | 1 | 10 | 10 writes |
| Phase file PUTs | ~64 | 10 | 640 writes |
| Event emissions | ~35 | 10 | 350 writes |
| **Total writes** | | | **1,000 (at limit)** |
| Cache-hit GETs | — | — | ~0 KV reads |
| Cache-miss GETs | ~100 | 10 | 1,000 reads |
| **Total reads** | | | **1,000 (1% of limit)** |
| **Deletes** | | | **0** |

### GitHub Pages Backend

**Location:** `scripts/backends/dashboard/github-pages/`
**Infrastructure:** None — uses any GitHub repo
**Latency:** ~30 seconds (git push + Pages deploy)

Writes `progress.json` and phase files to a git repo and pushes.
Simpler than Cloudflare but no real-time updates — the dashboard
polls the JSON file.

Tradeoffs:
- No server-side caching or merging
- No ownership enforcement
- No event emission (use a separate events backend)
- Higher latency (git push per update)
- No write limits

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

The orchestration layer (`publish-packages.sh`) handles format-specific
logic (Maven metadata generation, npm tarball extraction) and calls the
backend for the actual upload.

### GitHub Pages Backend

**Location:** `scripts/backends/publish/github-pages/`

Stages files locally, then orphan-pushes to a GitHub repo. The repo is
served via GitHub Pages — zero-config static hosting.

```yaml
publish:
  target: github-pages
  format: maven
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
  format: maven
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

### GitHub Artifacts Backend

**Location:** `scripts/backends/events/github-artifacts/`

Zero-infrastructure alternative. Events are appended to a JSON file
(`/tmp/overunity-events.json`) during the build, uploaded as a GitHub
Actions artifact. Watchers download and parse it.

Higher latency (~30s) but no external services needed. Supports both
`events_emit` and `events_query`.

### LLM Integration

Run `watch-events.sh` with `run_in_background: true` from a Claude Code
session. The process blocks until a matching event fires, then returns
the event data. Zero tokens consumed while waiting.

```bash
# Wake on build completion
bash scripts/watch-events.sh "build.success,build.failure" --poll=30

# Watch a specific flaky repo
bash scripts/watch-events.sh "phase.*:connectors" --poll=15

# Watch for any failure
bash scripts/watch-events.sh "*.failure" --poll=15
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
