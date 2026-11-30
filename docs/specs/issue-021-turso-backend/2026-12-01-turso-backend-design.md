# Turso Backend — Schema, Payload Enrichment, Archival Handling

**Issue:** mdproctor/overunity#21
**Date:** 2026-12-01
**Status:** Approved

## Context

Overunity's storage backend interface (INTERFACE.md, #20) defines four
functions: `storage_flush`, `storage_query_builds`, `storage_query_flaky_tests`,
`storage_query_heal_stats`. A Turso implementation already exists — a
Cloudflare Worker that proxies to Turso via the libSQL HTTP pipeline API,
with shell functions in `backend.sh` that curl the Worker.

The current implementation uses a simplified schema that drops timing
breakdowns, per-test results, and detailed heal event data that the
dashboard progress JSON already carries. This spec aligns the Worker
schema with the full data model, enriches the payload assembler to
populate the new fields, extends providers to emit per-test results,
and adds archival handling.

## Schema

All tables use `CREATE TABLE IF NOT EXISTS` and all indexes use
`CREATE INDEX IF NOT EXISTS` for safe cold-start behaviour (the
in-memory `tablesCreated` flag resets on every Worker eviction). The
old `test_failures` table is dropped as a one-time migration (see
§Worker Changes / Schema migration).

### builds

```sql
CREATE TABLE builds (
  run_id INTEGER PRIMARY KEY,
  repo TEXT NOT NULL,
  commit TEXT NOT NULL,
  branch TEXT NOT NULL,
  started TEXT NOT NULL,
  finished TEXT NOT NULL,
  duration_s REAL,
  conclusion TEXT NOT NULL,
  build_mode TEXT,
  failure_class TEXT,
  total_tests INTEGER,
  total_failed INTEGER,
  total_flaky INTEGER,
  total_heals INTEGER,
  health_score REAL,
  queue_time REAL,
  setup_time REAL,
  build_time REAL,
  test_time REAL,
  artifact_time REAL
);
CREATE INDEX IF NOT EXISTS idx_builds_started ON builds(started);
CREATE INDEX IF NOT EXISTS idx_builds_repo ON builds(repo);
```

`failure_class`: the dominant failure class across phases (most common
non-empty `failure_class` from phases, or NULL if all phases succeeded).

`health_score`: 0.0–1.0 composite, computed during payload assembly
after heal events are mapped. `no_infra_failures` counts only
`infra_failure` (heal failed), not `infra_healed` (heal succeeded —
the infra issue was resolved).

```python
heals_succeeded = sum(1 for h in heal_events if h['remedy_succeeded'])
total_heals = len(heal_events)

test_pass_rate = 1.0 if total_tests == 0 else 1.0 - (total_failed / total_tests)
heal_success_rate = 1.0 if total_heals == 0 else heals_succeeded / total_heals
no_infra_failures = 0.0 if any(
    p.get('failure_class') == 'infra_failure' for p in phases
) else 1.0

health_score = round(
    0.6 * test_pass_rate + 0.3 * heal_success_rate + 0.1 * no_infra_failures,
    3
)
```

Timing breakdowns (`queue_time`, `setup_time`, `build_time`, `test_time`,
`artifact_time`): aggregated from phase-level timing. `queue_time` and
`setup_time` are not currently emitted by the orchestration layer — stored
as NULL until a future issue adds those markers. `build_time` and
`test_time` are sums of phase-level values. `artifact_time` is not
currently tracked — NULL.

### phases

```sql
CREATE TABLE phases (
  run_id INTEGER NOT NULL REFERENCES builds(run_id),
  name TEXT NOT NULL,
  level INTEGER,
  status TEXT NOT NULL,
  duration_s REAL,
  failure_class TEXT,
  tests_run INTEGER,
  tests_failed INTEGER,
  tests_flaky INTEGER,
  build_time REAL,
  test_time REAL,
  PRIMARY KEY (run_id, name)
);
CREATE INDEX IF NOT EXISTS idx_phases_run_id ON phases(run_id);
```

`level`: the phase's index in the pipeline topology (0-based). Derived
from the phase's position in the `phases` array of the flush payload.

`failure_class`: from the phase's `failure_class` field in the dashboard
progress data, set by `[FAILURE_CLASS]` log markers.

`build_time`, `test_time`: from the phase's `timing_breakdown` field,
set by `[TIMING_BREAKDOWN]` log markers.

### test_results

```sql
CREATE TABLE test_results (
  run_id INTEGER NOT NULL,
  phase TEXT NOT NULL,
  test_name TEXT NOT NULL,
  test_class TEXT,
  status TEXT NOT NULL,
  duration_ms INTEGER,
  is_flaky INTEGER NOT NULL DEFAULT 0,
  failure_message TEXT,
  PRIMARY KEY (run_id, phase, test_name)
);
CREATE INDEX IF NOT EXISTS idx_test_results_run_phase ON test_results(run_id, phase);
CREATE INDEX IF NOT EXISTS idx_test_results_name ON test_results(test_name);
```

`status`: one of `passed`, `failed`, `skipped`, `flaky`.

`test_name`: the full provider-parsed test identifier used as part of
the primary key. For Maven this is the fully-qualified dotted name
(e.g. `com.example.FooTest.testBar`) — the existing truncation to
`ClassName.methodName` loses package disambiguation and causes PK
collisions across packages. The parsing is updated to retain the full
name (see §Provider Changes / Maven).

`test_class`: the fully-qualified class name extracted from `test_name`
(e.g. `com.example.FooTest`). NULL when the provider's log format
doesn't expose class-level structure.

`duration_ms`: per-test execution time in milliseconds. NULL when the
provider's log format doesn't expose individual test durations.

`failure_message`: first 500 characters of the failure output. NULL for
passing tests.

Capped at 500 results per phase. When more exist, all failures are kept
plus passing tests sorted by duration descending until the cap is reached.

### heal_events

```sql
CREATE TABLE heal_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL,
  phase TEXT NOT NULL,
  error_class TEXT NOT NULL,
  detected INTEGER NOT NULL DEFAULT 1,
  pattern_matched TEXT,
  remedy TEXT,
  remedy_attempted INTEGER NOT NULL DEFAULT 0,
  remedy_succeeded INTEGER NOT NULL DEFAULT 0,
  detect_time_ms INTEGER,
  repair_time_ms INTEGER,
  ts TEXT
);
CREATE INDEX IF NOT EXISTS idx_heal_events_run_id ON heal_events(run_id);
CREATE INDEX IF NOT EXISTS idx_heal_events_class ON heal_events(error_class);
```

**Foreign key omission (test_results, heal_events):** These tables
intentionally omit `REFERENCES builds(run_id)`. The chunked flush model
(§Worker Changes / Flush handler) uses independent transactions per
segment. Adding FK constraints would require CASCADE DELETE, but the
re-flush DELETE in segment 1 must succeed before segment 2 inserts new
rows — a circular dependency with FK cascades. Orphaned rows from
partial segment failures are acceptable since they are overwritten on
the next successful flush.

Mapped from the phase-level `self_healing` data (populated by
`[HEAL_RESULT]` log markers emitted in `run-with-progress.sh`):
- `error_class`: from `self_healing.classes[]` (e.g. `corrupt_jar`, `network`).
  One row per class — a heal attempt with `classes=['network', 'cdn_resolution']`
  produces two rows sharing the same overall result.
- `remedy`: NULL. The specific remediation actions (jar deletion, jandex
  purge, resolution cache clearing) are performed by `provider_heal` and
  the generic heal function but are not captured in the `self_healing`
  data structure. Future work (#TBD) may add `[HEAL_ACTION]` markers.
- `remedy_attempted`: always 1 when a `[HEAL_RESULT]` marker is present
  (the marker is only emitted after a heal attempt).
- `remedy_succeeded`: 1 if `self_healing.result == 'success'`. Note:
  `[HEAL_RESULT]` emits `success` or `failure`, not `repaired`.

Fields not currently available from logs: `detect_time_ms`, `repair_time_ms`,
`pattern_matched`. Stored as NULL.

### flaky_tests

```sql
CREATE TABLE flaky_tests (
  test_name TEXT PRIMARY KEY,
  test_class TEXT,
  flake_count INTEGER NOT NULL DEFAULT 0,
  last_seen TEXT
);
```

Materialized aggregate, updated on each flush:
- For each test_result with `is_flaky = 1`: UPSERT into `flaky_tests`,
  incrementing `flake_count`, updating `last_seen`.

`flake_rate` is computed at query time as
`flake_count / COUNT(DISTINCT run_id) FROM builds WHERE started >= ?`,
matching the semantics of the existing flaky query (`index.js:115`).
Tracking `appearance_count` from `test_results` is unreliable because
the 500/phase cap means fast-passing tests rarely appear in the sample,
inflating rates for tests that only appear when they flake.

This replaces the current approach of computing flaky stats on the fly
from `test_failures`. The materialized table is cheaper for dashboard
queries and supports the `storage_query_flaky_tests` interface directly.

## Provider Changes

### New field: test_results

Extend `provider_parse_stats` output to include a `test_results` array:

```json
{
  "test_results": [
    {"test_name": "com.example.FooTest.testBar", "test_class": "com.example.FooTest",
     "status": "passed", "duration_ms": 1234},
    {"test_name": "com.example.FooTest.testBaz", "test_class": "com.example.FooTest",
     "status": "failed", "duration_ms": 567,
     "failure_message": "AssertionError: expected 3 but was 4"}
  ]
}
```

Existing fields (`tests_run`, `tests_failed`, `test_errors`,
`slowest_tests`) remain for backward compatibility with the dashboard.
`test_results` is the canonical source for storage.

Cap at 500 per invocation. Priority: all failures, then passing tests
sorted by duration descending.

### Per-provider parsing

**Maven**: Log lines match `Time elapsed: (\d+\.\d+) s.*?-- in ([\w.]+)`.
Status is `FAILURE!` or `ERROR!` on that line, otherwise `passed`.
`test_name` is the full dotted name (e.g. `com.example.FooTest.testBar`)
— the existing truncation to `ClassName.methodName` (`provider.sh:211`)
is removed to prevent PK collisions across packages. `test_class` is
derived as all-but-last segment (e.g. `com.example.FooTest`).
`duration_ms` = seconds × 1000. Failure messages from the existing
error-context parsing (lines after `<<< FAILURE!`). Flaky detection
from `Flakes:` markers.

**Gradle**: Log lines match `> Task :module:test` completion lines and
JUnit-style output. Parse `(\w+) > (\w+)\(\) (PASSED|FAILED)` patterns
and `(\d+) tests completed, (\d+) failed` summaries. Duration from
individual test timing when available.

**npm**: Parse Jest/Vitest output: `✓ test name (Xms)` for passes,
`✗ test name` for failures. Duration from parenthetical timing.

**Rust**: Parse `cargo test` output: `test module::test_name ... ok` and
`test module::test_name ... FAILED`. No per-test duration in default
output — `duration_ms` will be NULL.

**dotnet**: Parse `dotnet test` output: `Passed test_name [Xms]` and
`Failed test_name [Xms]`. Duration from bracket timing.

**custom**: No parsing — `test_results` will be empty. Users who need
test results with custom providers should emit `[TEST_RESULT]` markers
in their build output (future enhancement).

### INTERFACE.md update

Add `test_results` to the `provider_parse_stats` return schema
documentation. Mark it as optional — providers that don't implement it
simply don't emit the field, and storage receives no test_results for
those phases.

## Payload Assembly Enrichment

`assemble-storage-payload.py` currently extracts: `run_id`, `repo`,
`commit`, `branch`, `started`, `finished`, `duration_s`, `conclusion`,
`build_mode`, phases (name, status, duration_s, tests_run, tests_failed,
tests_skipped, failed_tests, flaky_tests), heal_events (phase, class,
target, result, retry_outcome).

### New extractions

From each phase in the dashboard progress:

| Source field | Target field | Mapping |
|---|---|---|
| `timing_breakdown.build_time` | `phase.build_time` | Direct (seconds as REAL) |
| `timing_breakdown.test_time` | `phase.test_time` | Direct |
| `failure_class` | `phase.failure_class` | Direct |
| `tests_flaky` | `phase.tests_flaky` | Direct |
| `test_results` | `phase.test_results` | Direct pass-through |
| Phase index in array | `phase.level` | 0-based position |

From aggregation across phases:

| Computed | Target field | Formula |
|---|---|---|
| Sum of phase build_time | `build.build_time` | Σ phase.build_time |
| Sum of phase test_time | `build.test_time` | Σ phase.test_time |
| Dominant failure_class | `build.failure_class` | Most frequent non-null |
| Composite score | `build.health_score` | See builds schema above |
| Count of flaky | `build.total_flaky` | Σ phase.tests_flaky |

### Data access model

`parse_build_stats` returns a flat dict (provider stats + universal
markers). `update-progress.sh` merges this at the phase top level via
`p.update(stats)` — so `timing_breakdown`, `failure_class`,
`self_healing`, `test_results` are at `phase.timing_breakdown`, not
`phase.stats.timing_breakdown`. The enriched `assemble-storage-payload.py`
reads all new fields from the phase top level. The existing nested
`phase.stats.test_errors` path is preserved for backward compatibility
with the dashboard.

The sample fixture (`tests/fixtures/sample-progress.json`) has an older
nested `stats` structure with `stats.heal_events[]` — this does not
reflect the runtime data path and must be updated to match.

### Heal events enrichment

Map from phase-level `self_healing` data (populated by `[HEAL_RESULT]`
markers — see `run-with-progress.sh:328-331`). Note: the sample
fixture's `stats.heal_events[]` is a different data structure with
different field names and semantics (`result: 'repaired'` vs
`result: 'success'`); it does not come from `parse_build_stats` and
is not used.

```python
for phase in phases:
    sh = phase.get('self_healing', {})
    if not sh or 'result' not in sh:
        continue
    classes = sh.get('classes', [])
    result = sh.get('result', '')
    for cls in classes:
        heal_events.append({
            'phase': phase['name'],
            'error_class': cls,
            'detected': 1,
            'remedy': None,
            'remedy_attempted': 1,
            'remedy_succeeded': 1 if result == 'success' else 0,
        })
```

## Worker Changes

### Schema migration

Use `CREATE TABLE IF NOT EXISTS` for all new tables (safe across Worker
cold starts — the in-memory `tablesCreated` flag resets on every
eviction, so `ensureTables` runs on each cold start). One-time
migration: check whether the old `test_failures` table exists and
DROP it:

```javascript
{ sql: "SELECT name FROM sqlite_master WHERE type='table' AND name='test_failures'" }
```

If the query returns a row, execute `DROP TABLE test_failures`. This
runs once (the check is a no-op after the table is gone) and doesn't
require a schema version stored in the database.

For the initial deployment, the existing `builds` table has `duration_s
INTEGER NOT NULL` and `commit_sha TEXT` which differ from the new schema
(`duration_s REAL`, `commit TEXT`). Since no production data exists yet,
the initial deployment can DROP and recreate `builds` and `phases` as a
one-time operation (a manual `curl` to the Worker's `/admin/migrate`
endpoint, not automated in `ensureTables`). Post-production, schema
migrations will require an explicit versioning mechanism.

### tursoExecuteRaw type mapping fix

The existing pipeline function (renamed to `tursoExecuteRaw` per
§Archival handling) maps all JavaScript numbers as hrana `integer` type
(`index.js:163`). This corrupts REAL columns — sending `{"type":
"integer", "value": "0.75"}` for a health_score truncates to 0 or
errors. The spec introduces REAL columns (`health_score`, `duration_s`,
`build_time`, `test_time`, `flake_rate`, `queue_time`, `setup_time`,
`artifact_time`) that require the hrana `float` type.

Additionally, `null` values are sent as `{"type": "text", "value":
"null"}`, inserting the string `"null"` instead of SQL NULL. The spec
introduces many nullable columns (`queue_time`, `setup_time`,
`artifact_time`, `detect_time_ms`, `remedy`, `pattern_matched`, etc.).

Fix the type mapping in `tursoExecuteRaw`:

```javascript
args: (s.args || []).map(a => ({
  type: a === null || a === undefined ? 'null'
      : typeof a === 'number' ? (Number.isInteger(a) ? 'integer' : 'float')
      : 'text',
  value: a === null || a === undefined ? null : String(a)
}))
```

### Flush handler

Rewrite `handleFlush` for the new schema:

1. BEGIN transaction
2. DELETE existing data for this run_id (idempotent re-flush)
3. INSERT into `builds` with all fields including timing and health_score
4. INSERT into `phases` with level, failure_class, timing
5. INSERT into `test_results` for each phase's test results
6. INSERT into `heal_events` with detailed fields
7. UPSERT `flaky_tests`: for each flaky test_result, increment counters
8. COMMIT

All statements are batched into a single Turso pipeline request (the
existing pattern). Statement count per flush: ~5 base + phases +
test_results + heal_events + flaky_upserts. For a casehub-all build
(72 phases, ~90K tests capped to 500/phase): ~36,000 statements max
in one pipeline call. Turso pipeline limit is 1000 statements per
batch — need to chunk.

**Chunking**: Turso's HTTP pipeline API creates one connection per
request — multiple requests cannot share a transaction. Split the flush
into independent segments, ordered by importance:

1. Core data: BEGIN + DELETE FROM builds/phases/test_results/heal_events WHERE run_id = ? + INSERT builds + INSERT phases + COMMIT
2. Test results: BEGIN + INSERT test_results (all phases) + COMMIT
3. Heal + flaky: BEGIN + INSERT heal_events + UPSERT flaky_tests (flaky tests only, not all tests) + COMMIT

Segment 1's DELETE covers all per-run tables (`builds`, `phases`,
`test_results`, `heal_events`) for the given run_id, ensuring
idempotent re-flush. `flaky_tests` is excluded — it is a materialized
aggregate keyed by `test_name` with no `run_id` column, so it cannot
be un-aggregated per run. On re-flush, flaky test increments from the
original flush are not rolled back, causing minor count inflation.
This is acceptable for a rare operation.

Each segment is an independent transaction. If segment 2 fails, build
and phase data is still stored. If segment 3 fails, test results are
still stored. This is acceptable — supplementary data can be retried
on the next flush.

**Re-flush data-loss tradeoff:** If a re-flush's segment 1 succeeds
(deleting old test_results) but segment 2 fails (not inserting new
test_results), test result data is lost for that run_id. This is
accepted: re-flush is rare (manual retry or idempotent replay), and
the next successful flush restores all data.

**Flaky UPSERT scope**: Only tests with `is_flaky = 1` are UPSERTed
into `flaky_tests` — not all test results. For a build with 90K tests,
typically <100 are flaky, keeping segment 3 small.

**Segment sizing**: Each segment must stay under Turso's pipeline limit.
Core data: ~5 + phases (~72) = ~77 statements. Test results: capped at
500/phase × 72 phases = 36K max — split into sub-batches of 900
statements, each in its own pipeline call (no transaction wrapping for
sub-batches; individual INSERT failures are tolerable).

### Query handlers

**tursoQuery type coercion**: The existing `tursoQuery` hardcodes
column names for `parseInt`/`parseFloat` coercion (`index.js:181-193`).
Replace with a hybrid approach: use the hrana response's `decltype`
metadata for table columns (auto-maintained as schema evolves), with
fallback sets for computed columns (`COUNT(*)`, `SUM(CASE WHEN ...)`,
etc.) where `decltype` is null:

```javascript
const COMPUTED_INT_COLS = new Set([
  'phase_count', 'total', 'repaired', 'retry_success'
]);
const COMPUTED_FLOAT_COLS = new Set([
  'repair_rate', 'retry_success_rate', 'flake_rate'
]);

const cols = result.cols.map(c => ({ name: c.name, type: c.decltype }));
return result.rows.map(row =>
  Object.fromEntries(cols.map((col, i) => {
    const val = row[i]?.value;
    if (val === null || val === undefined) return [col.name, null];
    if (col.type === 'INTEGER') return [col.name, parseInt(val)];
    if (col.type === 'REAL') return [col.name, parseFloat(val)];
    if (COMPUTED_INT_COLS.has(col.name)) return [col.name, parseInt(val)];
    if (COMPUTED_FLOAT_COLS.has(col.name)) return [col.name, parseFloat(val)];
    return [col.name, val];
  }))
);
```

`decltype` is "the declared type of the column in the CREATE TABLE
statement" — it is non-null for table columns and null for computed
expressions. Table columns (`health_score`, `total_flaky`,
`build_time`, `test_time`, `flake_count`) are automatically coerced
via `decltype`. Computed columns (`phase_count` from `COUNT(*)`,
`repair_rate` from `CAST()/COUNT(*)`, etc.) require the fallback
sets. The fallback sets are small and stable — they only change when
query aliases for computed expressions change, not when table columns
are added.

**`/storage/builds`**: Updated column names (`commit` not `commit_sha`),
add `failure_class`, `health_score`, `total_flaky`, `build_time`,
`test_time` to the SELECT.

**`/storage/flaky-tests`**: Read directly from the `flaky_tests` table
instead of computing from `test_failures` JOIN `builds`. Filter by
`last_seen >= since`. Compute `flake_rate` at query time:
`CAST(flake_count AS REAL) / (SELECT COUNT(DISTINCT run_id) FROM builds
WHERE started >= ?)`. Response field names change: `flake_count`
replaces `occurrences`, `flake_rate` replaces `failure_rate`.

**`/storage/heal-stats`**: Updated column names (`error_class` not
`class`). Otherwise same aggregation logic.

### Archival handling

Turso archives databases after 10 days of inactivity. The Worker
detects this and auto-unarchives.

**Integration**: Rename the existing `tursoExecute` to
`tursoExecuteRaw` (direct pipeline call, used only within the
unarchive retry loop itself). The new `tursoExecute` wraps it with
unarchive handling. ALL call sites — `ensureTables`, `handleFlush`,
`tursoQuery` — call `tursoExecute` and automatically get unarchive
handling.

This is critical because every request path hits `ensureTables`
before any data operation (`index.js:48,100,113,128`). If
`ensureTables` called `tursoExecuteRaw` directly, the archived error
would throw before `tursoExecute` is ever reached — making the
unarchive code dead code. Cloudflare Workers are single-threaded
(no concurrent execution within an isolate), and the Turso unarchive
API is idempotent, so there is no race condition risk.

```javascript
async function tursoExecute(env, stmts) {
  try {
    return await tursoExecuteRaw(env, stmts);
  } catch (e) {
    if (isArchivedError(e)) {
      await unarchiveDatabase(env);
      return await tursoExecuteRaw(env, stmts);
    }
    throw e;
  }
}

function isArchivedError(e) {
  return e.message && (
    e.message.includes('archived') ||
    e.message.includes('ARCHIVED')
  );
}

async function unarchiveDatabase(env) {
  const resp = await fetch(
    `https://api.turso.tech/v1/organizations/${env.TURSO_ORG}/databases/${env.TURSO_DB_NAME}/unarchive`,
    {
      method: 'POST',
      headers: { 'Authorization': `Bearer ${env.TURSO_PLATFORM_TOKEN}` },
    }
  );
  if (!resp.ok) {
    throw new Error(`Unarchive failed: ${resp.status}`);
  }
  // Wait for database to become available with exponential backoff
  // (2s, 4s, 8s, 16s = 30s total). fetch() and setTimeout() are I/O
  // waits that do not count against the Worker's CPU time limit.
  for (let i = 0; i < 4; i++) {
    await new Promise(r => setTimeout(r, 2000 * Math.pow(2, i)));
    try {
      await tursoExecuteRaw(env, [{ sql: 'SELECT 1' }]);
      return;
    } catch (_) {}
  }
  throw new Error('Database did not become available after unarchive');
}
```

New Worker env vars (set via `wrangler secret put`):
- `TURSO_ORG` — Turso organization name
- `TURSO_DB_NAME` — database name (not the full URL)
- `TURSO_PLATFORM_TOKEN` — Turso Platform API token (distinct from DB auth token)

### CORS and error handling

No changes — existing CORS headers and error handling are sufficient.

## Configuration

No changes to `overunity.yaml` schema or `read-config.py`. The new
Worker env vars are infrastructure secrets, not consumer config.

Updated `wrangler.toml`:

```toml
[vars]
TURSO_URL = "libsql://YOUR-DB.turso.io"
TURSO_ORG = "your-org"
TURSO_DB_NAME = "your-db-name"
# Secrets (set via wrangler secret put):
#   TURSO_AUTH_TOKEN    — Turso database auth token
#   TURSO_PLATFORM_TOKEN — Turso Platform API token (for unarchive)
#   WRITE_TOKEN         — overunity storage write auth token
```

## Testing

### Unit tests (test-ci-scripts.py)

New tests for `assemble-storage-payload.py` enrichment:
- Timing breakdown extraction from phase data
- Failure class aggregation
- Health score computation
- Test results pass-through
- Heal events mapping from self_healing
- Cap at 500 test results per phase

### Provider tests

Each provider's `provider_parse_stats` test with sample log output
containing test result lines. Verify `test_results` array structure.

### Worker tests

Manual verification via `curl` against a deployed Worker:
- Flush with enriched payload → verify all tables populated
- Query endpoints return correct shapes
- Archival: deploy, wait, verify unarchive works (manual only)

## Files Changed

| File | Change |
|------|--------|
| `scripts/providers/maven/provider.sh` | Extend `provider_parse_stats` to emit `test_results` |
| `scripts/providers/npm/provider.sh` | Same |
| `scripts/providers/gradle/provider.sh` | Same |
| `scripts/providers/rust/provider.sh` | Same |
| `scripts/providers/dotnet/provider.sh` | Same |
| `scripts/providers/custom/provider.sh` | Same (no-op, documents marker format) |
| `scripts/providers/INTERFACE.md` | Document `test_results` in parse_stats output |
| `scripts/assemble-storage-payload.py` | Enrich with timing, failure_class, test_results, heal_events, health_score |
| `scripts/backends/turso/worker/src/index.js` | New schema, enriched flush, chunked pipeline, archival handling |
| `scripts/backends/turso/worker/wrangler.toml` | Add archival env vars |
| `scripts/backends/storage/INTERFACE.md` | Update flush payload schema with new fields; update query return schemas: builds adds `failure_class`, `health_score`, `total_flaky`, `build_time`, `test_time`; flaky-tests changes from computed join to materialized table read (`flake_count` replaces `occurrences`, `flake_rate` computed at query time); heal-stats renames `class` to `error_class` |
| `tests/test-ci-scripts.py` | Tests for payload enrichment |
| `tests/fixtures/sample-progress.json` | Update fixture to match runtime data structure (top-level stats, remove stale `stats.heal_events`) |

## References

- `scripts/backends/storage/INTERFACE.md` — storage SPI (issue #20)
- `scripts/backends/turso/worker/src/index.js` — existing Worker implementation
- `scripts/providers/INTERFACE.md:56` — provider_parse_stats spec
- `scripts/providers/maven/provider.sh:223` — Maven test timing regex
- `scripts/update-progress.sh:134` — timing_breakdown parsing
- `scripts/run-with-progress.sh:394` — TIMING_BREAKDOWN marker emission
- `scripts/assemble-storage-payload.py` — current payload assembler
- Issue #21 — Turso backend schema and requirements
- Issue #20 — storage backend interface (dependency, completed)
