## D1: Schema awareness

**Choice:** Schema-aware interface — INTERFACE.md defines the JSON schema per function
**Alternatives:**
- Opaque blobs — simpler interface but Turso can't optimize queries without knowing the shape
- Hybrid (opaque writes, typed queries) — inconsistent contract
**Rationale:** Backends like Turso can create proper typed columns/tables. KV backends ignore the schema and store blobs. The interface documents what producers send and what consumers receive.
**Trade-offs:** More upfront design work for the interface. Schema changes require interface version bumps.
**Sources:** Existing INTERFACE.md files for dashboard/publish/events
**Exploration:** quick
**Status:** captured

## D2: Infrastructure — shared Turso Worker

**Choice:** Shared Worker at `backends/turso/worker/` with route-based endpoint separation (`/storage/...` vs `/dashboard/...`). Storage routes land first; dashboard routes added when the follow-on Turso dashboard issue lands.
**Alternatives:**
- Separate Worker per backend — duplicates auth config, connection setup, schema management when both backends share the same Turso DB
- Extend dashboard Cloudflare Worker — couples Turso to Cloudflare, different infrastructure
- Direct shell-to-Turso — SQL in bash is brittle, auth token exposed
**Rationale:** D9 says the follow-on Turso dashboard backend will share the same DB. Two Workers hitting one DB is wasteful. A shared Worker with route separation follows the precedent of the Cloudflare dashboard Worker (which already serves dashboard CRUD, event embedding, and GitHub API proxy). Single deployment, single auth config, single schema migration path.
**Trade-offs:** Worker grows as more backends use Turso. Route separation must be clean to avoid coupling.
**Depends on:** D9 (shared-DB intent drives shared-Worker design)
**Sources:** `backends/dashboard/cloudflare/worker/src/index.js` (serves multiple concerns), R1-01 decision review finding
**Exploration:** quick → revised after decision review
**Status:** revised

## D3: Write timing — batch at build completion

**Choice:** All writes batch at build completion via a single HTTP call
**Alternatives:**
- Heal events real-time, rest batched — 1 + N calls per build, more complexity
- Phase-level batching — data available sooner but more HTTP calls, mid-build overhead
- Event-driven persistence via webhook subscription — decouples from finalize but adds complexity
**Rationale:** Zero mid-build overhead. Single HTTP call to Worker, Worker does batch INSERT into Turso. Matches the issue's description.
**Trade-offs:** Cancelled builds lose all data (finalize runs with `!cancelled()` condition). Acceptable for v1 — a future iteration can add a `storage_flush` step with `if: always()` or event-driven writes.
**Sources:** Issue #20 description, R1-03 decision review finding
**Exploration:** quick
**Status:** captured

## D4: Drop KV backend — turso + none only

**Choice:** Two backends only: `turso` (full capability) and `none` (no persistence). No KV backend.
**Alternatives:**
- KV backend storing latest build — duplicates data the dashboard already has, unclear where to store (same namespace = coupling, different namespace = more infra), adds complexity without meaningful value
**Rationale:** The dashboard already exposes current-build data. A KV storage backend that can only store the latest build and can't answer cross-build queries provides almost no incremental value over `none`. Simpler to have a clean binary: either you set up Turso and get full history, or you don't and get no persistence.
**Trade-offs:** No middle ground between full Turso and nothing. Users who want basic storage without Turso have no option.
**Sources:** R1-05 decision review finding
**Exploration:** quick → revised after decision review
**Status:** revised

## D5: Test result granularity — failed/flaky only, aggregates for rest

**Choice:** Store individual test results for failing and flaky tests only. Store per-module aggregates (tests_run, tests_failed, tests_skipped) for the rest.
**Alternatives:**
- All 90K individual tests — current pipeline doesn't produce this data, volume (~5.4 GB/month) blows Turso free tier, Worker CPU can't handle 13.5 MB batch inserts
- Module-level aggregates only — loses flaky detection capability
**Rationale:** Flaky detection needs individual failing test names across builds. Passing tests don't contribute to flaky analysis. `provider_parse_stats` already extracts `test_errors` and `tests_flaky` — no new data extraction pipeline needed. Volume stays ~100x smaller than full individual results.
**Trade-offs:** Can't detect tests that are slow but not failing. Can't compute per-test pass rates. These are lower-priority analytics that could be added later with explicit Surefire XML parsing.
**Sources:** `provider_parse_stats` in providers/maven/provider.sh, Turso free tier (5 GB), R1-02 decision review finding
**Exploration:** quick → revised after decision review
**Status:** revised

## D6: DORA metrics — downstream utility, not in interface

**Choice:** Remove `storage_query_dora` from the storage interface. Provide a utility script that computes DORA approximations from `query_builds` data.
**Alternatives:**
- DORA in the interface — leaky abstraction (DORA is about deployments, not builds), KV can't implement it, violates Liskov substitution
**Rationale:** The storage interface should be data-oriented (store/query). DORA computation is analytics that belongs in the consumer layer. `query_builds(since, limit)` returns the data from which DORA approximations can be computed. A utility script keeps the interface clean and backends simple.
**Trade-offs:** Consumer must call two things (query + compute) instead of one. Acceptable — DORA is a reporting feature, not a hot path.
**Depends on:** D1 (schema-aware query_builds returns enough data for DORA computation)
**Sources:** R1-04 decision review finding
**Exploration:** quick → revised after decision review
**Status:** revised

## D7: Separation of concerns — interface independence, infrastructure sharing

**Choice:** Storage has an independent interface. Backends may share infrastructure with other backends (e.g., a shared Turso DB, a shared Worker) but must not require any specific other backend type to be configured.
**Alternatives:**
- Couple storage to dashboard — ties storage lifecycle to dashboard choice
- Full independence (no shared infra) — impractical given D2/D9's shared Worker and DB
**Rationale:** Dashboard = current state, storage = history. Different time horizons, different query patterns. The Cloudflare platform already has this pattern: the events backend is architecturally coupled to the dashboard Worker (events_emit is a no-op, events are embedded server-side) but has an independent interface. Interface independence with infrastructure sharing is the honest description.
**Trade-offs:** Shared infrastructure creates deployment coupling — updating the Worker affects both backends.
**Sources:** Events/dashboard coupling precedent, R1-07 decision review finding
**Exploration:** quick → revised after decision review
**Status:** revised

## D8: Write interface — single flush, separate queries

**Choice:** One write function: `storage_flush(run_id, build_data_json)` that sends the complete build payload to the Worker. Three query functions: `storage_query_builds`, `storage_query_flaky_tests`, `storage_query_heal_stats`. Total: 4 interface functions.
**Alternatives:**
- 4 separate write functions (store_build, store_phase, store_heal_event, store_test_result) — misleading if they're all called in one batch at finalize. Implies they might be called at different times.
- Single flush + DORA query (5 functions) — DORA removed per D6
**Rationale:** D3 says everything batches at completion. Having 4 write functions that are always called together from one place is unnecessary indirection. A single flush function honestly reflects the actual call pattern. The Worker decomposes the payload into tables internally.
**Trade-offs:** If write timing changes in the future (e.g., phase-level storage), the interface needs a new function. Acceptable — YAGNI.
**Depends on:** D3 (batch-at-completion drives single-flush design)
**Sources:** R1-08 decision review finding
**Exploration:** quick → revised after decision review
**Status:** revised

## D9: Turso dashboard backend — follow-on issue

**Choice:** Turso dashboard backend (`backends/dashboard/turso/`) is out of scope for #20. Filed as a separate issue. When it lands, it adds dashboard routes to the shared Turso Worker (D2) rather than deploying a new Worker.
**Alternatives:**
- Include in #20 — delivers the full "Turso-only" story but doubles the scope
**Rationale:** Issue #20 is already M-sized work (storage interface + turso/none backends + Worker). The Turso dashboard backend can share the same Turso DB (different tables) and the same Worker (different routes) once both exist. Designing storage first informs the dashboard backend's data model.
**Trade-offs:** Turso-only users need two issues landed before they can drop Cloudflare entirely.
**Depends on:** D2 (shared Worker design anticipates dashboard routes), D7 (interface independence)
**Sources:** Discussion about separation of concerns and Turso-only deployment
**Exploration:** quick
**Status:** captured
