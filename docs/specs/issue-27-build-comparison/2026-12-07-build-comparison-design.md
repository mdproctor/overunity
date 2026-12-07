# Build Comparison — Side-by-Side Diff of Two Builds

**Issue:** #27
**Date:** 2026-12-07
**Branch:** issue-27-build-comparison

## Problem

When CI goes red, the first question is "what changed?" Currently
requires manually inspecting two builds separately. Build comparison
is a diagnostic tool for root cause isolation — not exploratory.

Primary use cases:
1. "Did I break it?" — Compare failing build with last green
2. "Is it getting worse?" — Duration creep visible side-by-side
3. "Was this flaky or real?" — Compare two runs of the same commit

## Design

### Backend: Build Detail Endpoint

One new Turso Worker route:

```
GET /storage/build/:run_id
```

Returns the full build record by joining `builds`, `phases`,
`test_results`, and `heal_events` tables:

```json
{
  "run_id": 12345,
  "repo": "myorg/myrepo",
  "commit": "abc1234",
  "branch": "main",
  "started": "2026-12-07T10:00:00Z",
  "finished": "2026-12-07T10:45:00Z",
  "duration_s": 2700,
  "conclusion": "success",
  "build_mode": "full",
  "total_tests": 5000,
  "total_failed": 2,
  "total_flaky": 1,
  "total_heals": 1,
  "build_time": 180,
  "test_time": 180,
  "phases": [
    {
      "name": "platform",
      "level": 0,
      "status": "success",
      "duration_s": 120,
      "tests_run": 500,
      "tests_failed": 0,
      "tests_flaky": 0,
      "build_time": 60,
      "test_time": 60,
      "failed_tests": ["com.example.FooTest.testBar"],
      "flaky_tests": ["com.example.BazTest.testQux"]
    }
  ],
  "heal_events": [
    {
      "phase": "engine",
      "error_class": "corrupt_jar",
      "remedy_attempted": 1,
      "remedy_succeeded": 1
    }
  ]
}
```

`failed_tests` and `flaky_tests` are derived from `test_results`
where `status = 'failed'` or `is_flaky = 1` for that phase. This
avoids returning the full test_results table (can be thousands of
rows) while giving comparison the data it needs.

Returns 404 if run_id not found.

### Frontend: Comparison View

All diff logic is client-side. The dashboard fetches two builds via
the detail endpoint and computes deltas in JS.

#### Entry Points

Three ways to enter comparison:

1. **"Compare with last green"** — button on red builds in history.
   Automatically selects the most recent green build as the baseline.
2. **"Compare with previous"** — button on any build in history.
   Selects the chronologically previous build.
3. **Swap either side** — once in comparison view, click either
   build header to pick a different build from history.

#### Comparison Dimensions

Computed client-side from two full build payloads:

| Dimension | Computation |
|-----------|-------------|
| Phase duration deltas | B.duration_s - A.duration_s per phase, absolute + % |
| Test regressions | Tests failed in B but not in A (per phase) |
| Resolved failures | Tests failed in A but not in B (per phase) |
| Phase status flips | Phases that changed conclusion (green→red, red→green) |
| Heal event diff | Error classes in B not present in A |
| Flaky test changes | Flaky tests in B not in A, and vice versa |
| Total duration delta | Overall wall-clock change |
| Test count delta | Total tests run change |

#### Layout

Two-column layout within the existing dashboard page (not a separate
page). Build A (baseline) on the left, Build B (target) on the right.

Each column shows:
- Build header (run ID, commit, date, conclusion badge)
- Phase pipeline visualisation (reusing existing `renderPipe`)
- Summary stats (duration, tests, heals)

Between the columns, delta annotations:
- Green for improvements (faster, fewer failures)
- Red for regressions (slower, new failures)
- Neutral for no change

Below the columns:
- Test regressions table (new failures, with phase)
- Resolved failures table
- Heal event diff

#### Closing the View

A close/back button returns to the normal dashboard view. No URL
state needed — comparison is a transient overlay.

### Storage Backend Interface

No change to `INTERFACE.md`. The detail endpoint is Turso-specific
(it queries relational tables). The `none` backend returns 404 for
this route, which the dashboard handles by disabling comparison
buttons when storage is not configured.

## Scope Exclusions

- Artifact size comparison (not tracked in schema)
- Comparison across different repos
- Persisted comparison links / shareable URLs
- Server-side diff computation

## References

- Storage INTERFACE.md — flush payload schema, query schemas
- Turso Worker `src/index.js` — existing query patterns
- Dashboard `index.html` — history rendering, `renderPipe`, uPlot charts
- #14 (timing breakdown) — closed, phase timing available
- #21 (Turso backend) — closed, storage queries available
