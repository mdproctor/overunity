# Flaky Test Tracker — Design Spec

**Issue:** #26
**Date:** 2026-12-07
**Branch:** issue-26-flaky-test-tracker

## Summary

Extend the existing `/storage/flaky-tests` endpoint with cross-build
flakiness scoring, per-test history sparklines, and quarantine
recommendations. Add a dedicated dashboard panel with a sortable table.

No new tables or schema changes — computed at query time from the
existing `test_results` and `flaky_tests` tables.

## Extended Endpoint

Extend `GET /storage/flaky-tests?window_days=30`.

### Response Schema

```json
[{
  "test_name": "com.example.FooTest.testBar",
  "test_class": "com.example.FooTest",
  "flake_count": 8,
  "appearances": 45,
  "flake_rate": 0.178,
  "flakiness_score": 8.0,
  "last_seen": "2026-12-06T14:00:00Z",
  "quarantine": true,
  "history": [0, 0, 1, 0, 0, 1, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0]
}]
```

### New Fields

| Field | Type | Computation |
|-------|------|-------------|
| `appearances` | integer | Count of builds where test appeared (from `test_results`) |
| `flake_rate` | float | `flake_count / appearances` |
| `flakiness_score` | float | `flake_rate × appearances` (ranking metric) |
| `quarantine` | boolean | `true` if `flake_rate > 0.20` |
| `history` | int[] | Array of 0/1 for last 20 builds (0=passed/absent, 1=flaky), most recent last |

### Existing Fields (retained)

| Field | Change |
|-------|--------|
| `test_name` | No change |
| `test_class` | No change |
| `flake_count` | No change — still from `flaky_tests` table |
| `last_seen` | No change |

### Ordering Change

Previous: `ORDER BY flake_count DESC`
New: `ORDER BY flakiness_score DESC`

This ensures tests that are both frequently flaky and frequently run
rank highest — the "engineering cost" metric from the issue.

### SQL Strategy

Two queries in `handleQueryFlakyTests()`:

**Query 1 — Flaky test list with appearances:**

```sql
SELECT ft.test_name, ft.test_class, ft.flake_count, ft.last_seen,
       COUNT(DISTINCT tr.run_id) as appearances
FROM flaky_tests ft
LEFT JOIN test_results tr ON ft.test_name = tr.test_name
  AND tr.run_id IN (SELECT run_id FROM builds WHERE started >= ?)
WHERE ft.last_seen >= ?
GROUP BY ft.test_name
ORDER BY (CAST(ft.flake_count AS REAL) / NULLIF(COUNT(DISTINCT tr.run_id), 0))
         * COUNT(DISTINCT tr.run_id) DESC
LIMIT 50
```

This computes `appearances` from `test_results` and orders by
`flakiness_score = flake_rate × appearances = flake_count` (which
simplifies, but the explicit computation in JS makes the response
fields transparent).

**Query 2 — Per-test history (for each test in the result):**

```sql
SELECT tr.test_name, b.run_id, b.started, tr.is_flaky
FROM test_results tr
JOIN builds b ON tr.run_id = b.run_id
WHERE tr.test_name IN (?, ?, ...)
  AND b.started >= ?
ORDER BY b.started ASC
```

The Worker groups results by `test_name` and builds the `history` array:
for each of the last 20 distinct builds (by `started` order), emit 1 if
`is_flaky = 1`, else 0.

### Edge Cases

- **Test with 0 appearances in window:** `flake_rate` = 0, excluded from
  results (the `WHERE last_seen >= ?` filter already handles this).
- **Test appearing in >20 builds:** `history` array is capped to the most
  recent 20 entries.
- **Test with flake_count but no test_results:** `appearances` = 0 from
  the LEFT JOIN. `flake_rate` computed as `flake_count / max(appearances, 1)`
  to avoid division by zero.
- **No flaky tests:** returns empty array (unchanged behavior).

## Dashboard Panel

A new "Flaky Tests" card positioned after the DORA Metrics card, before
the Self-Healing card.

### Layout

```
┌───────────────────────────────────────────────────────────┐
│ FLAKY TESTS                                               │
│                                                           │
│  Test                        Rate   Count  History        │
│  ─────────────────────────── ────── ────── ──────────     │
│  ⚠ FooTest.testBar           17.8%    8   ░░█░░█░█░░░█░  │
│  ⚠ BazTest.testQux           22.2%    6   ░█░░█░░░█░░░░  │
│    WidgetTest.testRender       8.5%    4   ░░░░█░░░░░█░░  │
│                                                           │
│  ⚠ = quarantine recommended (>20% flake rate)             │
└───────────────────────────────────────────────────────────┘
```

### Table Columns

| Column | Content |
|--------|---------|
| Test | Short test name (class.method), truncated with ellipsis |
| Rate | Flake rate as percentage |
| Count | Total flake count in window |
| History | 20-cell sparkline bar (canvas) |

### Features

- **Sortable columns:** click header to sort by rate, count, or last seen.
  Default sort: by flakiness_score (server-side ordering).
- **Quarantine flag:** ⚠ icon before test name when `quarantine: true`.
  Yellow color to match existing warning styling.
- **History sparkline:** 20-cell inline canvas. Each cell is a small bar —
  filled yellow for flaky (1), dim/empty for passed (0). Same sizing as
  heal sparklines (40×14 or similar).
- **Hidden when empty:** card hidden when no flaky tests exist
  (same pattern as health gauge card).
- **Test name display:** show `className.methodName` truncated to fit.
  Full name in title tooltip.

### CSS Classes

```css
.flaky-card — card container (display: none by default)
.flaky-table — table element
.flaky-table th — sortable header
.flaky-table td — cell
.flaky-warn — quarantine ⚠ icon
.flaky-history — sparkline canvas
```

### Data Source

The dashboard already fetches `/storage/flaky-tests` indirectly through
the existing flaky chart data. However, the extended endpoint returns
richer data. The new panel will make its own fetch call in `refresh()`,
parallel to the existing fetches.

The existing flaky trend chart in the Trends section is unaffected — it
uses per-build `total_flaky` from the build history, not the
`/storage/flaky-tests` endpoint.

## Storage Interface

Update `INTERFACE.md` return schema documentation for
`storage_query_flaky_tests` to reflect the new fields. No function
signature change — `window_days` parameter is unchanged.

## What This Does NOT Include

- No new Turso tables or schema changes
- No flush payload changes
- No test quarantine mechanism (future work — would skip quarantined tests)
- No per-repo filtering
- No alerting or notifications when a test crosses the quarantine threshold
- No test deduplication across renames (test identity is by `test_name`)

## Files Changed

| File | Change |
|------|--------|
| `scripts/backends/turso/worker/src/index.js` | Extend `handleQueryFlakyTests()` with history, score, quarantine |
| `scripts/backends/dashboard/cloudflare/index.html` | New Flaky Tests card with sortable table |
| `scripts/backends/storage/INTERFACE.md` | Update return schema documentation |
| `tests/test-ci-scripts.py` | Tests for flakiness score computation |

## References

- Issue #26 — Flaky test tracker requirement
- Issue #18 — Flaky test detection (closed, provides rerun mechanism)
- Issue #21 — Turso backend (closed, provides storage layer)
- `scripts/backends/turso/worker/src/index.js:159-169` — existing `handleQueryFlakyTests()`
- `scripts/backends/turso/worker/src/index.js:383` — `test_results` table schema
- `scripts/backends/turso/worker/src/index.js:385` — `flaky_tests` table schema
- `scripts/backends/storage/INTERFACE.md:119-121` — existing query return schema
- `scripts/backends/dashboard/cloudflare/index.html:1267-1272` — existing flaky trend chart
- DORA-lite design — same session, shared dashboard patterns
