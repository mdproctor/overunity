---
layout: post
title: "From Log Lines to Heal Intelligence"
date: 2026-12-03
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [telemetry, self-healing, dashboard]
---

# From Log Lines to Heal Intelligence

Overunity's self-healing has been working since extraction — corrupt JARs, CDN flakiness, OOM, twelve error classes in total, all detected and repaired automatically. But we couldn't answer the simplest question about it: is it actually working?

The `[HEAL]` text markers told you *something* happened. They didn't tell you what matched, what was repaired, whether the repair succeeded, or how long it took. The dashboard showed a crude count chart — "3 healing events" — that couldn't distinguish a successful repair from a failed one.

Two issues closed today fixed both sides: structured telemetry (#13) and a dedicated effectiveness panel (#24).

## Structured records

The key design question was where to put the structured data. The codebase already has a pattern: every stat flows through log markers parsed by `parse_build_stats()`. Adding `[HEAL_EVENT]` and `[HEAL_ATTEMPT]` JSON markers follows the same path — emit to logfile, parse in `update-progress.sh`, flow through `assemble-storage-payload.py` into Turso.

Each heal attempt now produces one record per error class:

```json
{"error_class":"corrupt_jar","detected":true,
 "pattern_matched":"Unexpected end of ZLIB",
 "remedy":"delete_corrupt_jars","remedy_attempted":true,
 "detection_ms":0,"repair_ms":340,
 "phase":"engine","run_id":"12345"}
```

A subtlety that shaped the design: detection and repair are interleaved in the current code. Each `if grep` block both classifies and repairs inline. Separating `detection_ms` from `repair_ms` would have meant restructuring the heal loop — not worth it for coarse timing. So `detection_ms` is 0 (grep is sub-millisecond) and `repair_ms` captures the whole classify-and-repair span.

The retry `tee` clobbering the logfile was a real gotcha. The heal events get appended via `>>` between the first build attempt and the retry, but `tee "$LOGFILE"` on the retry overwrites everything. We save a copy of the first attempt's logfile for pattern lookup, then emit the structured records after the retry's `tee` — alongside the existing `[HEAL_RESULT]` markers.

![Heal telemetry data flow](images/heal-telemetry-data-flow.svg)

## The effectiveness panel

With structured data flowing, the dashboard panel was straightforward. An SVG donut chart for the three-way split (healed / failed / unknown), CSS bars for per-class breakdown, and three stats: total heals, mean repair time, undiagnosed count.

The data source decision was worth a moment. The Turso `/storage/heal-stats` endpoint gives server-side aggregation over full history, but it only exists when `storage: turso` is configured. Client-side aggregation from the 30-build history array costs nothing — the data is already in memory. We fetch both: Turso when available, client-side as fallback. Same pattern as the events endpoint.

The existing "Healing Activity" trend chart changed from a crude count to heal success rate percentage — coloured green above 80%, yellow above 50%, red below. A small change that makes the chart genuinely useful instead of decorative.

One thing I want to revisit: the donut is hand-drawn SVG arc math. It works, but as the dashboard adds more chart types, maintaining hand-drawn visuals will become friction. I filed #84 to evaluate whether casehub's `pages-viz` (which wraps ECharts) could replace uPlot and the hand-drawn elements with a unified charting layer. Not urgent — the current approach is fine for a CI dashboard — but the question is on the table.
