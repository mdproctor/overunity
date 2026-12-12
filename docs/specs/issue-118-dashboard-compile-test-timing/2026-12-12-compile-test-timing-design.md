# Dashboard: Compile/Test Timing Split — Design Spec

**Issue:** #118  
**Branch:** issue-118-dashboard-compile-test-timing  
**Date:** 2026-12-12

---

## Problem

The dashboard shows a single duration per phase card and per level. That number is
compile-job wall time. For builds with tests, this understates the actual work (tests
took much longer) and cannot honestly represent the pipeline because compile and test
jobs overlap in time when `test_timing: per-level`.

No single number accurately represents a level that runs compile in 1m30s and tests in
16m57s — the two are different jobs with different semantics. The dashboard should
present them separately.

---

## Data Model

Both timing values are already available per phase:

| Field | Meaning | Source |
|---|---|---|
| `duration_s` | Compile job elapsed time | `[TIMING] elapsed=Xs` in build log |
| `test_duration_s` | Test job elapsed time | Separate test-status update |

For single-job builds (`build_mode=full`), `run-with-progress.sh` emits
`[TIMING_BREAKDOWN] build_time=X test_time=Y` and `update-progress.sh` parses both
values into the phase record. For two-job builds (`test_timing: per-level` or `end`),
the test job calls the update endpoint directly with `test_duration_s`.

The UI uses the same two fields in both cases. Single-job vs two-job is a data-layer
concern, invisible to the rendering code.

---

## Design

### Pills

A pill row is added above the pipeline tree inside the Current Build and History cards.
Three mutually exclusive options:

```
[ Both ]  [ Compile ]  [ Test ]
```

- **Both** (default): split bar shown on each phase card and level label
- **Compile**: bar shows compile timing only (full bar, compile colour)
- **Test**: bar shows test timing only (full bar, test colour)

The pill selection persists across the current page load (no localStorage required).
It applies to all rendered pipeline trees on the page (current build + comparison view
+ history entries that expand).

### Split Bar — Phase Cards

Each phase card gains a vertical bar on its right edge. The bar fills the full card
height. Its split point is determined by:

```
compile_pct = duration_s / (duration_s + test_duration_s) * 100
test_pct    = 100 - compile_pct
```

The upper portion (compile_pct% tall) is rendered in the **compile colour** (blue,
`--blue: #3b82f6`). The lower portion (test_pct% tall) is rendered in the **test
colour** (purple, `--purple: #a855f7`). The timing value is centered in each portion
using `writing-mode: vertical-rl` text, font-size 7–8px, white.

**Pill = Compile:** bar fills 100% in compile colour; shows compile time only. Test
portion hidden.

**Pill = Test:** bar fills 100% in test colour; shows test time only. Compile portion
hidden.

**Edge cases:**
- `test_duration_s` is null (compile-only phase or no tests): bar is 100% compile
  colour. Test pill shows an empty or `—` bar for this phase.
- Both values null: no bar rendered.
- Either value is 0: bar collapses that portion to 0 height; the number is not rendered.

The bar is narrow enough not to crowd card content — approximately 18–22px wide,
positioned absolutely on the right edge of the card. The card's existing `position:
relative` supports this (already used by `.test-progress`).

The bar carries the timing numbers. The card body `dur` div (currently the main
timing display) is hidden whenever the bar is visible — the bar's centred numbers
are the primary timing display. When neither `duration_s` nor `test_duration_s` is
available, no bar is shown and the body `dur` falls back to `—` as today.

### Split Bar — Level Labels

Level labels (`.lvl-tag`, currently just "L0", "L1" etc., 22px wide, positioned
absolutely to the left of each level row) gain the same split-bar treatment.

For the level label the values are aggregated across all phases in the level:

```
level_compile_s = max(duration_s)     across phases with non-null duration_s
level_test_s    = max(test_duration_s) across phases with non-null test_duration_s
```

The label shows the level ID ("L0") and below it a small split bar (or the bar can
wrap the text, with the level ID overlaid). The same pill logic applies: Both shows
the split, Compile shows compile-only, Test shows test-only.

Because level labels are narrow (22px), the bar may be rendered as a small colour
block below the level ID text rather than a full-height bar — implementation may
adapt the presentation to fit the fixed-width label. The key constraint: the pill
filter and the compile/test colour coding must be consistent between cards and labels.

### Colours

| Element | Colour | Variable |
|---|---|---|
| Compile portion | Blue | `--blue: #3b82f6` |
| Test portion | Purple | `--purple: #a855f7` |

These are already defined in the CSS `:root`. No new variables needed.

---

## What Does Not Change

- **Pipeline tree layout**: levels, connectors, fans, card grid — unchanged
- **Card content**: name, module count, test count, LoC, self-healing badge — unchanged
- **Header duration**: overall build wall-clock is not affected by pill selection
- **Detail panel**: click-to-expand panel shows full timing breakdown as before
- **Status colours**: success/failure/in_progress/testing card colours — unchanged
- **History view**: the same pills apply when a history entry is expanded

---

## Build-Mode Handling

| Build mode | `duration_s` | `test_duration_s` | Bar behaviour |
|---|---|---|---|
| `full` (compile + test, single job) | compile portion | test portion | Split bar |
| `compile` (no tests) | total job time | null | 100% compile bar |
| `test` (from cache) | null | total job time | 100% test bar |
| `dry` | null | null | No bar |

---

## Implementation Scope

All changes are in `scripts/backends/dashboard/cloudflare/index.html` (single-file SPA).

Touched functions:
- `phaseBox(p, clickFn, run)` — add bar rendering, accept pill state
- `renderPipe(phases, id, clickFn, run)` — add pill row, pass state to phaseBox, compute level aggregates for lvl-tag
- CSS — add `.timing-bar`, `.timing-bar-compile`, `.timing-bar-test`, `.timing-pill` styles
- Global pill state variable — `let _timingPill = 'both'`

No changes to: worker, `update-progress.sh`, `build-level.sh`, any backend, any test.

---

## References

- `scripts/backends/dashboard/cloudflare/index.html:913` — `phaseBox` function (current timing display)
- `scripts/backends/dashboard/cloudflare/index.html:946` — `renderPipe` function (level rendering)
- `scripts/backends/dashboard/cloudflare/index.html:954` — `lvl` helper (level label)
- `scripts/backends/dashboard/cloudflare/worker/src/index.js:143` — `test_started`, `test_ended`, `test_duration_s` stored per phase
- `scripts/update-progress.sh:130` — `TIMING_BREAKDOWN` parsing for single-job builds
- `scripts/run-with-progress.sh:530–590` — `[TIMING_BREAKDOWN]` emission and stat parsing
- Issue #118 — problem statement and design exploration
