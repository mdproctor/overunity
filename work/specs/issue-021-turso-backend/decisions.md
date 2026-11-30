# Decisions — Turso Backend (#21)

## D1: Scope

**Choice:** Full schema + payload enrichment
**Alternatives:**
- Evolve what exists — only populate fields the payload already carries. Leaves gaps.
- Full schema only — creates NULL columns with no data flowing into them.
**Rationale:** The dashboard progress data already contains timing breakdowns, failure classes, and test error details that the current Worker ignores. Enriching the payload closes the gap between what's available and what's stored.
**Trade-offs:** Wider scope — touches providers, payload assembler, Worker, and backend.sh.
**Sources:** `scripts/update-progress.sh:134` (timing_breakdown), `scripts/providers/maven/provider.sh:223` (test timings), issue #21 schema
**Exploration:** quick
**Status:** captured

## D2: Test data storage

**Choice:** Full test_results with per-test data from log parsing
**Alternatives:**
- Failures only — store only failed tests (what test_errors provides today). Simpler but loses pass/duration data.
- Schema for all, populate failures — creates the table but only fills failures. NULL columns.
**Rationale:** Per-test results (pass/fail, duration) enable flaky detection, slow test identification, and regression tracking — the core value proposition of storage.
**Trade-offs:** Requires extending provider_parse_stats in all 6 providers. Log parsing accuracy varies by provider — some may only capture failures.
**Sources:** `scripts/providers/maven/provider.sh:223` (Time elapsed regex already captures all test lines), `scripts/providers/INTERFACE.md:56` (test_errors spec)
**Exploration:** quick
**Status:** captured

## D3: Archival handling

**Choice:** Worker-side auto-unarchive
**Alternatives:**
- Backend.sh-side — shell detects archival errors and calls Turso API. Requires Turso API token in runner environment.
- Scheduled keepalive — GitHub Action pings Worker periodically. Adds infrastructure.
**Rationale:** Transparent to callers. The Worker already handles Turso HTTP errors; adding unarchive retry is a natural extension. No new secrets needed in consumer repos.
**Trade-offs:** First request after archival has ~30s latency for unarchive. Acceptable for a background storage flush.
**Sources:** Turso docs on database archival, issue #21 "Handle Turso archival: if DB is archived (10-day inactivity), auto-unarchive via API"
**Exploration:** quick
**Status:** captured

## D4: Schema migration approach

**Choice:** Replace in place (drop and recreate)
**Alternatives:**
- New tables alongside old ones — non-destructive but adds complexity.
- Version-stamped schema with migrations — future-proofs but premature for pre-production.
**Rationale:** Pre-production system with no data to preserve. `ensureTables` currently uses CREATE IF NOT EXISTS, which won't update existing tables. A clean schema avoids accumulating migration debt.
**Trade-offs:** Would lose data if ever run against a production database. Acceptable since deployment is to a fresh Turso DB.
**Sources:** `scripts/backends/turso/worker/src/index.js:137` (ensureTables)
**Exploration:** quick
**Status:** captured
