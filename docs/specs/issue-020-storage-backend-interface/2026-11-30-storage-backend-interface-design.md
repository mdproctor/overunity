# Storage Backend Interface — Design Spec

**Issue:** mdproctor/overunity#20
**Branch:** issue-020-storage-backend-interface
**Date:** 2026-11-30

## Overview

A fourth pluggable extension point — `storage` — alongside dashboard,
publish, and events. Storage persists build intelligence for historical
analytics: build history, failed/flaky test tracking, healing
effectiveness.

Dashboard stores current state (what's happening now). Storage stores
history (what happened over time). They serve different time horizons,
have independent interfaces, and may share infrastructure (a Turso DB,
a Worker) without requiring each other to be configured.

**Interface:** 4 functions — 1 write (flush), 3 queries. Schema-aware.

**Backends:** `turso` (full capability via shared Cloudflare Worker) and
`none` (no-op).

## File Layout

```
scripts/backends/
  storage/
    INTERFACE.md              ← contract + JSON schemas
    turso/backend.sh          ← curl wrappers to shared Worker
    none/backend.sh           ← no-op (2 lines per function)
  turso/
    worker/                   ← shared Turso Worker
      src/index.js            ← storage routes now, dashboard routes later
      wrangler.toml
      package.json
```

The shared Worker lives at `backends/turso/worker/` — not inside either
`storage/turso/` or `dashboard/turso/`. Both backend types' `backend.sh`
scripts curl the same Worker URL with different route prefixes
(`/storage/...` vs `/dashboard/...`).

Storage routes land first in this issue. Dashboard routes are added when
the follow-on Turso dashboard issue lands — adding routes to the
existing Worker, not deploying a new one.

## Interface Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `storage_flush` | `build_data_json` | — | Persist complete build payload |
| `storage_query_builds` | `since limit` | JSON array to stdout | Historical build list |
| `storage_query_flaky_tests` | `window_days` | JSON array to stdout | Flaky test rankings |
| `storage_query_heal_stats` | `window_days` | JSON array to stdout | Healing effectiveness |

### Sourcing

```bash
source "scripts/backends/storage/${OVERUNITY_STORAGE_BACKEND}/backend.sh"
```

### Environment

Backends can read these env vars set by the orchestration layer:

- `OVERUNITY_STORAGE_URL` — from `storage.url` in overunity.yaml
- `OVERUNITY_STORAGE_TOKEN` — from the secret named in `storage.token-secret`
- `GITHUB_RUN_ID` — current GitHub Actions run ID

## Flush Payload Schema

The `storage_flush` function receives a single JSON payload containing
the complete build data. The Worker decomposes it into tables internally.

```json
{
  "run_id": 12345,
  "repo": "myorg/myrepo",
  "commit": "abc1234",
  "branch": "main",
  "started": "2026-11-30T10:00:00Z",
  "finished": "2026-11-30T10:45:00Z",
  "duration_s": 2700,
  "conclusion": "success",
  "build_mode": "full",
  "phases": [
    {
      "name": "platform",
      "status": "success",
      "duration_s": 120,
      "tests_run": 500,
      "tests_failed": 0,
      "tests_skipped": 3,
      "failed_tests": [],
      "flaky_tests": []
    }
  ],
  "heal_events": [
    {
      "phase": "engine",
      "class": "corrupt_jar",
      "target": "core-api-1.0.jar",
      "result": "repaired",
      "retry_outcome": "success"
    }
  ]
}
```

`failed_tests` and `flaky_tests` are arrays of test name strings within
each phase — sourced from `provider_parse_stats`' existing `test_errors`
and `tests_flaky` output. No new data extraction pipeline needed.

## Query Return Schemas

### `storage_query_builds(since, limit)`

`since` is an ISO-8601 timestamp. `limit` caps results (default 50).
Returns newest-first.

```json
[
  {
    "run_id": 12345,
    "repo": "myorg/myrepo",
    "commit": "abc1234",
    "branch": "main",
    "started": "2026-11-30T10:00:00Z",
    "duration_s": 2700,
    "conclusion": "success",
    "total_tests": 5000,
    "total_failed": 0,
    "total_heals": 1,
    "phase_count": 8
  }
]
```

### `storage_query_flaky_tests(window_days)`

Returns tests that have failed at least once in the window, ranked by
occurrence count descending.

```json
[
  {
    "test_name": "FooTest.testBar",
    "phase": "engine",
    "occurrences": 5,
    "last_seen": "2026-11-29T14:00:00Z",
    "failure_rate": 0.15
  }
]
```

`failure_rate` is `occurrences / total_builds_in_window`. A test that
appears in `flaky_tests` (detected as flaky by the provider) is counted
separately from one that appears in `failed_tests` (hard failure) —
both contribute to `occurrences` for ranking purposes.

### `storage_query_heal_stats(window_days)`

Returns healing class effectiveness over the window.

```json
[
  {
    "class": "corrupt_jar",
    "total": 12,
    "repaired": 11,
    "repair_rate": 0.917,
    "retry_success": 10,
    "retry_success_rate": 0.909
  }
]
```

`repair_rate` = `repaired / total`. `retry_success_rate` =
`retry_success / repaired` (of those repaired, how many passed on
retry).

## Data Flow

```
build-level.sh (per level job)
  → provider_parse_stats → test counts, failures, flaky, heals
  → dashboard_write_phase (existing) → real-time dashboard

finalize step (after all levels complete)
  → assemble build_data JSON from dashboard progress + provider stats
  → storage_flush(run_id, build_data_json)
  → backend.sh curls POST /storage/flush to shared Worker
  → Worker batch-INSERTs into Turso tables
```

The finalize step in `reactor.yml` already reads the full progress
payload (via `dashboard_read_progress`). The storage flush assembles
this data plus heal events into the flush payload schema and calls
`storage_flush`.

### Cancelled Builds

Cancelled builds do not reach the finalize step (`if: always() &&
!cancelled()`). Storage data for cancelled builds is lost. This is
acceptable for v1 — a future iteration can add a `storage_flush` step
with `if: always()` or event-driven writes via webhook subscription.

## Turso Schema

The Worker creates these tables on first flush (idempotent via
`CREATE TABLE IF NOT EXISTS`).

```sql
CREATE TABLE IF NOT EXISTS builds (
  run_id INTEGER PRIMARY KEY,
  repo TEXT NOT NULL,
  commit TEXT NOT NULL,
  branch TEXT NOT NULL,
  started TEXT NOT NULL,
  finished TEXT NOT NULL,
  duration_s INTEGER NOT NULL,
  conclusion TEXT NOT NULL,
  build_mode TEXT NOT NULL,
  total_tests INTEGER,
  total_failed INTEGER,
  total_heals INTEGER
);

CREATE TABLE IF NOT EXISTS phases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES builds(run_id),
  name TEXT NOT NULL,
  status TEXT NOT NULL,
  duration_s INTEGER,
  tests_run INTEGER,
  tests_failed INTEGER,
  tests_skipped INTEGER
);

CREATE TABLE IF NOT EXISTS test_failures (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES builds(run_id),
  phase TEXT NOT NULL,
  test_name TEXT NOT NULL,
  is_flaky INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS heal_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES builds(run_id),
  phase TEXT NOT NULL,
  class TEXT NOT NULL,
  target TEXT,
  result TEXT NOT NULL,
  retry_outcome TEXT
);
```

Indexes for query performance:

```sql
CREATE INDEX IF NOT EXISTS idx_builds_started ON builds(started);
CREATE INDEX IF NOT EXISTS idx_test_failures_test_name ON test_failures(test_name, run_id);
CREATE INDEX IF NOT EXISTS idx_heal_events_class ON heal_events(class, run_id);
```

## Shared Turso Worker

### Routes

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/storage/flush` | Receive build payload, batch-INSERT |
| GET | `/storage/builds?since=&limit=` | Query build history |
| GET | `/storage/flaky-tests?window_days=` | Query flaky test rankings |
| GET | `/storage/heal-stats?window_days=` | Query healing effectiveness |
| GET | `/health` | Health check (Turso connectivity) |

All write routes require `Authorization: Bearer <token>`.
Read routes are unauthenticated (public query data).

Dashboard routes (`/dashboard/...`) are reserved for the follow-on
Turso dashboard issue.

### Turso Connection

The Worker connects to Turso via the libSQL HTTP API. Connection
details are configured in `wrangler.toml` as environment variables:

```toml
[vars]
TURSO_URL = "libsql://mydb-myorg.turso.io"

# Set via: npx wrangler secret put TURSO_AUTH_TOKEN
# Set via: npx wrangler secret put WRITE_TOKEN
```

### Batch Insert

The flush endpoint receives the full payload and executes a transaction:

1. INSERT into `builds` (1 row)
2. INSERT into `phases` (N rows, one per phase)
3. INSERT into `test_failures` (M rows, from `failed_tests` +
   `flaky_tests` across all phases)
4. INSERT into `heal_events` (K rows, from `heal_events` array)

All within a single Turso transaction via the pipeline API. Typical
build: ~1 + 8 + 10 + 2 = ~21 rows.

### Error Handling

The Worker returns structured errors:

```json
{"error": "turso_unreachable", "detail": "Connection timeout"}
{"error": "schema_mismatch", "detail": "Missing required field: run_id"}
```

The shell backend silently swallows errors — storage failures must
never break builds.

## Configuration

```yaml
# overunity.yaml
storage:
  backend: turso          # turso | none
  url: https://storage.myorg.workers.dev
  token-secret: STORAGE_TOKEN
```

Parsed by `read-config.py` into:

| Variable | Source |
|----------|--------|
| `OVERUNITY_STORAGE_BACKEND` | `storage.backend` (default: `none`) |
| `OVERUNITY_STORAGE_URL` | `storage.url` |
| `OVERUNITY_STORAGE_TOKEN_SECRET` | `storage.token-secret` |

## Shell Backend Implementations

### `turso/backend.sh`

```bash
#!/usr/bin/env bash
storage_flush() {
  local body="$1"
  curl -sf -X POST "${OVERUNITY_STORAGE_URL}/storage/flush" \
    -H "Authorization: Bearer $OVERUNITY_STORAGE_TOKEN" \
    -H "Content-Type: application/json" \
    -d "$body" > /dev/null || true
}

storage_query_builds() {
  local since="$1" limit="${2:-50}"
  curl -sf "${OVERUNITY_STORAGE_URL}/storage/builds?since=${since}&limit=${limit}" \
    2>/dev/null || echo '[]'
}

storage_query_flaky_tests() {
  local window_days="$1"
  curl -sf "${OVERUNITY_STORAGE_URL}/storage/flaky-tests?window_days=${window_days}" \
    2>/dev/null || echo '[]'
}

storage_query_heal_stats() {
  local window_days="$1"
  curl -sf "${OVERUNITY_STORAGE_URL}/storage/heal-stats?window_days=${window_days}" \
    2>/dev/null || echo '[]'
}
```

### `none/backend.sh`

```bash
#!/usr/bin/env bash
storage_flush() { :; }
storage_query_builds() { echo '[]'; }
storage_query_flaky_tests() { echo '[]'; }
storage_query_heal_stats() { echo '[]'; }
```

## Reactor Workflow Changes

### `read-config` job

Add outputs for storage config:

```yaml
OVERUNITY_STORAGE_BACKEND: ${{ steps.config.outputs.OVERUNITY_STORAGE_BACKEND }}
OVERUNITY_STORAGE_URL: ${{ steps.config.outputs.OVERUNITY_STORAGE_URL }}
OVERUNITY_STORAGE_TOKEN_SECRET: ${{ steps.config.outputs.OVERUNITY_STORAGE_TOKEN_SECRET }}
```

### `finalize` job

After dashboard finalization, add storage flush:

```yaml
- name: Flush storage
  if: needs.read-config.outputs.storage-backend != 'none'
  env:
    OVERUNITY_STORAGE_BACKEND: ${{ needs.read-config.outputs.storage-backend }}
    OVERUNITY_STORAGE_URL: ${{ needs.read-config.outputs.storage-url }}
    OVERUNITY_STORAGE_TOKEN: ${{ secrets[needs.read-config.outputs.storage-token-secret] }}
  run: |
    source .overunity/scripts/backends/storage/${OVERUNITY_STORAGE_BACKEND}/backend.sh
    # Assemble flush payload from dashboard progress data
    python3 .overunity/scripts/assemble-storage-payload.py \
      --progress /tmp/progress.json > /tmp/storage-payload.json
    storage_flush "$(cat /tmp/storage-payload.json)"
```

### New script: `assemble-storage-payload.py`

Reads the dashboard progress JSON (already available in finalize) and
transforms it into the storage flush payload schema. Extracts:

- Build metadata (run_id, repo, commit, branch, timing, conclusion)
- Phase details (name, status, duration, test counts)
- Failed/flaky test names from `test_errors` and `tests_flaky` in each
  phase's stats
- Heal events from `[HEAL_RESULT]` markers in build logs (already
  parsed by `run-with-progress.sh`)

## Deploying the Turso Worker

```bash
cd scripts/backends/turso/worker

npm install

# Create Turso database
turso db create overunity-storage
# Get the URL: turso db show overunity-storage --url

# Edit wrangler.toml — set TURSO_URL

npx wrangler deploy

# Set secrets
npx wrangler secret put TURSO_AUTH_TOKEN
# Paste token from: turso db tokens create overunity-storage
npx wrangler secret put WRITE_TOKEN
# Paste your chosen write token
```

Then set `storage.url` and `storage.token-secret` in overunity.yaml and
add the write token as a GitHub Actions secret.

## DORA Metrics

DORA metrics (lead time, deployment frequency, MTTR, change failure
rate) are computed downstream from `storage_query_builds` data, not in
the storage interface. A future utility script
(`scripts/compute-dora.py`) can query build history and compute DORA
approximations. This keeps the storage interface data-oriented and
backends simple.

Note: DORA metrics are defined in terms of deployments, not CI builds.
If builds don't correspond 1:1 to deployments, the computed metrics are
approximations.

## Known Limitations

- **Cancelled builds:** Data is lost (finalize doesn't run). Future:
  add `if: always()` flush step or event-driven writes.
- **No KV backend:** Binary choice between Turso (full) and none.
  Users who want basic storage without Turso have no option.
- **Retention:** No automatic pruning. At ~21 rows/build × 10
  builds/day, Turso's 5 GB free tier lasts years for typical usage.
  If individual test failure volume grows, a retention policy may be
  needed.

## Follow-on Work

- **Turso dashboard backend** — add `/dashboard/...` routes to the
  shared Worker, enabling Turso-only deployments with no Cloudflare
- **DORA utility script** — `scripts/compute-dora.py` consuming
  `storage_query_builds`
- **Cancelled build recovery** — flush step with `if: always()` or
  event-driven persistence
- **Backend TCK suites** — shared test suite per interface type
  (storage, dashboard, events, publish) that runs against any
  conforming backend. Sources the backend, calls every interface
  function with known inputs, verifies return shapes match the schema.
  Applies to all 4 backend types, not just storage.

## References

- `scripts/backends/dashboard/INTERFACE.md` — dashboard backend contract
- `scripts/backends/publish/INTERFACE.md` — publish backend contract
- `scripts/backends/events/INTERFACE.md` — events backend contract
- `scripts/providers/INTERFACE.md` — provider SPI (source of stats data)
- `scripts/backends/dashboard/cloudflare/worker/src/index.js` — precedent
  for Worker serving multiple concerns
- `scripts/backends/publish/r2/worker/` — precedent for backend-specific
  Worker deployment
- `scripts/read-config.py` — config parser (needs storage section)
- Issue #20 — Storage backend interface requirement
