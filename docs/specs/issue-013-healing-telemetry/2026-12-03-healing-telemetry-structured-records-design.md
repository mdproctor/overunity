# Healing Telemetry — Structured Records

**Issue:** mdproctor/overunity#13
**Branch:** issue-013-healing-telemetry
**Date:** 2026-12-03

## Problem

Self-healing events are logged as `[HEAL]` text lines but never
aggregated or persisted as structured data. We can't answer: "How often
does corrupt_jar happen? What's our heal success rate? What's MTTR?"

## Design

Emit one structured JSON record per error class per heal attempt. The
records flow through the existing log-marker → parse → phase-data →
storage pipeline with no new coordination mechanisms.

### Record Schema

Each detected error class produces a `[HEAL_EVENT]` log marker:

```json
{
  "error_class": "corrupt_jar",
  "detected": true,
  "pattern_matched": "Unexpected end of ZLIB",
  "remedy": "delete_corrupt_jars",
  "remedy_attempted": true,
  "detection_ms": 12,
  "repair_ms": 340,
  "phase": "level3-payments",
  "run_id": "12345"
}
```

After retry, one `[HEAL_ATTEMPT]` summary captures the shared outcome:

```json
{
  "retry_outcome": "success",
  "classes": ["corrupt_jar", "cdn_resolution"],
  "phase": "level3-payments",
  "run_id": "12345"
}
```

### Four Measurable Categories

| Category | Fields |
|----------|--------|
| Detected + healed | `detected=true`, `remedy_attempted=true`, `retry_outcome=success` |
| Detected + remedy failed | `detected=true`, `remedy_attempted=true`, `retry_outcome=failure` |
| Detected + no remedy | `detected=true`, `remedy_attempted=false` |
| Not detected | `detected=false` (unknown failure — no HEAL_EVENT emitted, only `[FAILURE_CLASS] unknown`) |

Category 4 is the absence of records for a failed build. It is already
captured by `failure_class=unknown` in phase data.

### Timing

Coarse timing with two measurements per heal attempt:

- `detection_ms` — wall-clock time for the entire grep-chain classification
- `repair_ms` — wall-clock time for all repair actions (including provider_heal)

Timing uses millisecond-resolution bash arithmetic. On GitHub Actions
(Linux), `date +%s%3N` provides epoch milliseconds directly. All
classes in one attempt share the same timing values since detection
and repair are sequential over all classes.

### Multi-Class Heals

When multiple error classes are detected in one failure (e.g. corrupt_jar
AND cdn_resolution), one `[HEAL_EVENT]` is emitted per class, all sharing
the same `detection_ms` and `repair_ms`. The `[HEAL_ATTEMPT]` summary
carries one `retry_outcome` for the group. `parse_build_stats` merges the
retry outcome into each event record when assembling `heal_events`.

### Remedy Mapping

Each error class maps to a named remedy:

| Error Class | Remedy | Has Repair Action |
|-------------|--------|-------------------|
| `corrupt_jar` | `delete_corrupt_jars` | yes |
| `cdn_resolution` | `clear_resolution_cache` | yes (via provider_heal) |
| `network` | `clear_resolution_cache` | yes (via provider_heal) |
| `oom` | `purge_target_dirs` | yes |
| `disk_full` | `purge_target_and_temp` | yes |
| `lock_contention` | `delete_lock_files` | yes (via provider_heal) |
| `tls_certificate` | `clear_ssl_sessions` | yes |
| `rate_limited` | `clear_resolution_cache` | yes (via provider_heal) |
| `github_api_throttle` | `retry_only` | no |
| `docker_failure` | `prune_docker` | yes |
| `runner_preemption` | `none` | no |
| `git_corruption` | `reset_git_index` | yes |

Classes with no repair action get `remedy_attempted=false`. Provider-
contributed classes (from `provider_heal`) get `remedy=provider_heal`
and `remedy_attempted=true`.

## Changes by File

### `scripts/run-with-progress.sh`

In `run_with_healing()`:

1. **Before grep chain** (after line 233): capture `DETECT_START_MS`
2. **After grep chain, before repairs** (after line 326): capture
   `DETECT_END_MS` / `REPAIR_START_MS`
3. **After all repairs including provider_heal** (after line 326):
   capture `REPAIR_END_MS`
4. **Emit records**: for each class in `HEAL_CLASSES`, emit
   `[HEAL_EVENT] {json}` with the class-specific pattern and remedy,
   shared timing
5. **After retry**: emit `[HEAL_ATTEMPT] {json}` with retry outcome
6. **Keep existing markers**: `[HEAL]`, `[HEAL_RESULT]`,
   `[FAILURE_CLASS]` stay for backward compatibility

The pattern_matched field captures the first grep pattern that matched
for each class (the diagnostic string from the grep -qE call).

Implementation structure — a remedy lookup table and an emit function:

```bash
heal_remedy() {
  case "$1" in
    corrupt_jar) echo "delete_corrupt_jars" ;;
    cdn_resolution|network|rate_limited) echo "clear_resolution_cache" ;;
    oom) echo "purge_target_dirs" ;;
    disk_full) echo "purge_target_and_temp" ;;
    lock_contention) echo "delete_lock_files" ;;
    tls_certificate) echo "clear_ssl_sessions" ;;
    docker_failure) echo "prune_docker" ;;
    git_corruption) echo "reset_git_index" ;;
    runner_preemption|github_api_throttle) echo "retry_only" ;;
    *) echo "provider_heal" ;;
  esac
}

heal_has_repair() {
  case "$1" in
    runner_preemption|github_api_throttle) return 1 ;;
    *) return 0 ;;
  esac
}
```

### `scripts/update-progress.sh`

In `parse_build_stats()`, add parsing for the new markers:

```python
# Parse [HEAL_EVENT] JSON lines
heal_events = []
for m in re.finditer(r'\[HEAL_EVENT\]\s+({.*})', log):
    try:
        heal_events.append(json.loads(m.group(1)))
    except json.JSONDecodeError:
        pass

# Parse [HEAL_ATTEMPT] for retry outcome
attempt_match = re.search(r'\[HEAL_ATTEMPT\]\s+({.*})', log)
if attempt_match:
    try:
        attempt = json.loads(attempt_match.group(1))
        retry_outcome = attempt.get('retry_outcome', 'unknown')
        for evt in heal_events:
            evt['retry_outcome'] = retry_outcome
    except json.JSONDecodeError:
        pass

if heal_events:
    stats['heal_events'] = heal_events
```

### `scripts/assemble-storage-payload.py`

Replace the current `self_healing` → `heal_events` reconstruction
(lines 98-110) with direct passthrough:

```python
phase_heal_events = p.get('heal_events', [])
all_heal_events.extend(phase_heal_events)
```

Keep the existing `self_healing` parsing as fallback for builds that
ran before this change (backward compat during rollout).

### `tests/test-ci-scripts.py`

Add test cases:

1. **Single-class heal**: mock a logfile with corrupt_jar markers,
   verify `[HEAL_EVENT]` and `[HEAL_ATTEMPT]` are parsed into
   `heal_events` with correct fields
2. **Multi-class heal**: mock logfile with corrupt_jar + cdn_resolution,
   verify two events share timing and retry outcome
3. **No-remedy class**: runner_preemption produces
   `remedy_attempted=false`
4. **Provider-contributed class**: extra class from provider_heal gets
   `remedy=provider_heal`
5. **Backward compat**: old-format logs (no HEAL_EVENT markers) still
   produce heal_events via the fallback path

## Backward Compatibility

- Existing `[HEAL]`, `[HEAL_RESULT]`, `[FAILURE_CLASS]` markers are
  preserved alongside the new `[HEAL_EVENT]` and `[HEAL_ATTEMPT]`
  markers
- `assemble-storage-payload.py` falls back to reconstructing from
  `self_healing` when `heal_events` is absent in phase data
- The storage interface schema already anticipates `heal_events` with
  these fields (INTERFACE.md documents `pattern_matched`,
  `detect_time_ms`, `repair_time_ms` as null placeholders)

## Out of Scope

- Per-pattern timing (individual grep call timing) — D1
- Per-class retry (restructuring the repair loop) — D3
- Dashboard visualization of heal events — #24
- OpenTelemetry spans — #33
- Provider healing hooks — #17

## References

- scripts/run-with-progress.sh:188-348 — run_with_healing function
- scripts/update-progress.sh:76-141 — parse_build_stats
- scripts/assemble-storage-payload.py:44-110 — heal_events assembly
- backends/storage/INTERFACE.md:67-78 — heal_events schema
- docs/self-healing.md — self-healing architecture
- mdproctor/overunity#12 — failure taxonomy (closed, foundation)
- mdproctor/overunity#24 — self-healing effectiveness panel (blocked by this)
- mdproctor/overunity#25 — build health score (blocked by this)
