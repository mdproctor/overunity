# Healing Effectiveness Feedback Loop — Design Spec

**Issue:** #19
**Branch:** issue-19-heal-feedback-loop
**Status:** M/High

## Problem

When a self-healing remedy fails (retry still fails after repair), there is
no learning. The same failing remedy runs again next time. The dashboard
shows per-class heal rates via color-coded bars but provides no actionable
guidance when a remedy is chronically ineffective.

## Solution

A feedback loop with two channels:

1. **Dashboard (always on):** The Worker evaluates heal effectiveness at
   query time. When a class is degraded, the dashboard shows a warning
   badge on that class's bar and a banner with an escalation suggestion.

2. **Build-time (opt-in):** After a heal failure, `run_with_healing()`
   queries the storage backend. If the class is below threshold, a
   `::warning::` annotation is emitted with the escalation suggestion.

## Architecture

```
Build time                          Storage              Dashboard
─────────                          ───────              ─────────
run_with_healing()                  Turso DB             index.html
  ├─ heal fails                    ┌──────────┐
  ├─ [opt-in] query /heal-stats ──►│heal_events│
  ├─ [opt-in] emit ::warning::     │  table    │
  │                                └──────────┘
  │                                      │
  │  assemble-storage-payload.py         │ /storage/heal-stats
  │   ├─ maps retry_outcome to           │   ?threshold=0.7
  │   │   remedy_succeeded               │   &consec=3
  │   └─ flush ──────────────────►       │   &window_days=7
  │                                      ▼
  │                              handleQueryHealStats()
  │                                ├─ rate per class
  │                                │   (remedy_attempted=1 only)
  │                                ├─ consecutive failures
  │                                │   (streak within window)
  │                                └─ warnings[] with suggestions
  │                                │   (from Worker constant map)
  │                                      │
  │                                      ▼
  │                              Dashboard JS
  │                                ├─ badge on degraded bars
  │                                └─ banner with suggestion
```

## Components

### 1. Data pipeline fix: remedy_succeeded mapping

The structured heal events pipeline has a pre-existing gap: `[HEAL_EVENT]`
markers (written by `run-with-progress.sh`) carry `remedy_attempted` but
not `remedy_succeeded`. The retry outcome is captured separately in
`[HEAL_ATTEMPT]` markers as `retry_outcome`. `update-progress.sh` merges
`retry_outcome` into each heal event, but `assemble-storage-payload.py`
passes the events through to the flush payload without mapping
`retry_outcome` to `remedy_succeeded`. The Worker inserts
`he.remedy_succeeded ?? 0` — always 0 for structured events.

**Fix:** In `assemble-storage-payload.py`, after extending `all_heal_events`
with phase heal events, map `retry_outcome` to `remedy_succeeded` on each
event:

```python
phase_heal_events = p.get('heal_events', [])
if phase_heal_events:
    for evt in phase_heal_events:
        if 'remedy_succeeded' not in evt and 'retry_outcome' in evt:
            evt['remedy_succeeded'] = 1 if evt['retry_outcome'] == 'success' else 0
    all_heal_events.extend(phase_heal_events)
```

This ensures the Worker receives correct `remedy_succeeded` values. The
existing health score computation already handles both fields (line 158),
so the mapping is backward compatible.

**Historical data note:** All `heal_events` rows written before this fix
have `remedy_succeeded = 0` regardless of actual outcome. Consecutive
failure metrics are accurate only for events processed after this pipeline
fix is deployed. The windowed queries (see §2) naturally age out incorrect
historical data as the analysis window slides forward.

### 2. Worker: extend /storage/heal-stats

The existing `handleQueryHealStats()` returns per-class `repair_rate` and
`retry_success_rate`. Extend it to accept threshold parameters and return
warnings with escalation suggestions.

**New query parameters:**
- `threshold` — rate threshold (default 0.7)
- `consec` — consecutive failure count (default 3)

The Worker's default `window_days` remains 30 (unchanged from current
behavior). The build-time query passes `window_days` explicitly from
the `OVERUNITY_HEALTH_WINDOW` config value.

**Rate query filter:** The existing query is extended with
`WHERE remedy_attempted = 1` to exclude detect-only classes
(`github_api_throttle`, `runner_preemption`) that have no remedy
and would otherwise always show 0% effectiveness.

**Consecutive failure detection:** Count actual consecutive failures from
the most recent event within the analysis window:

```sql
SELECT COUNT(*) FROM heal_events
WHERE error_class = ?
  AND remedy_attempted = 1
  AND remedy_succeeded = 0
  AND run_id IN (SELECT run_id FROM builds WHERE started >= ?)
  AND id > COALESCE(
    (SELECT MAX(id) FROM heal_events
     WHERE error_class = ?
       AND remedy_attempted = 1
       AND remedy_succeeded = 1
       AND run_id IN (SELECT run_id FROM builds WHERE started >= ?)),
    0
  )
```

Both the outer count and the inner "find most recent success" are
constrained to events within the analysis window (`since`). This ensures:

- Streaks don't include events from outside the analysis period
- The COALESCE fallback (0) is safe: if no success exists within the
  window, counting all in-window failures is correct behavior
- Historical `remedy_succeeded=0` data (from before the §1 pipeline fix)
  ages out naturally as the window slides forward

**Escalation suggestions:** The Worker maintains a constant mapping from
`error_class` to suggestion text, covering all known universal and
provider-specific rules:

```javascript
const ESCALATION_SUGGESTIONS = {
  corrupt_jar: 'Consider clearing your local Maven/Gradle cache',
  cdn_resolution: 'CDN may be down — check Maven Central status',
  network: 'Check GitHub Actions runner connectivity',
  oom: 'Consider increasing runner memory or reducing parallel forks',
  disk_full: 'Consider clearing build output directories or using a larger runner',
  lock_contention: 'Check for concurrent builds sharing the same workspace',
  tls_certificate: 'Check corporate proxy or runner TLS configuration',
  rate_limited: 'Reduce build concurrency or add API token rotation',
  docker_failure: 'Check Docker daemon health and available disk space',
  git_corruption: 'Consider a fresh clone of the repository',
  corrupt_jandex: 'Consider clearing Jandex indexes from your local cache',
};
```

This eliminates the need for escalation map transport through the pipeline.
The mapping is static and versioned with the Worker deployment. Adding a
new healing rule requires updating this constant (see Testing §6 for
divergence detection).

**Extended response:**

```json
[
  {
    "error_class": "corrupt_jar",
    "total": 12,
    "repaired": 11,
    "repair_rate": 0.917,
    "retry_success": 10,
    "retry_success_rate": 0.909,
    "consecutive_failures": 0,
    "warning": null
  },
  {
    "error_class": "network",
    "total": 8,
    "repaired": 4,
    "repair_rate": 0.5,
    "retry_success": 3,
    "retry_success_rate": 0.375,
    "consecutive_failures": 4,
    "warning": {
      "trigger": "rate",
      "suggestion": "Check GitHub Actions runner connectivity"
    }
  }
]
```

**Warning logic (in Worker):**

```
for each error_class (WHERE remedy_attempted = 1):
  1. compute rate = repaired / total over window
  2. compute consecutive_failures = count of in-window events after
     most recent in-window success
  3. if rate < threshold: warning.trigger = "rate"
     elif consecutive_failures >= consec: warning.trigger = "consecutive"
     else: warning = null
  4. if warning: attach suggestion from ESCALATION_SUGGESTIONS[error_class]
```

### 3. Configuration

New config section in `overunity.yaml`:

```yaml
healing:
  build-time-warnings: false     # enable build-time annotations (default: false)
  warn-threshold: 0.7            # rate below which to warn (default 0.7)
  consecutive-failures: 3        # consecutive failures to trigger (default 3)
```

Dashboard feedback (badges and banners) is always active when the heal
panel is visible — no configuration needed. `build-time-warnings` controls
whether `::warning::` annotations are emitted during builds.

The threshold and consecutive-failures config values are passed to the
Worker as query parameters in the **build-time** curl only. The dashboard
queries the Worker with its own defaults (`threshold=0.7`, `consec=3`)
because the config values exist as GitHub Actions env vars, which are not
available in the browser. If custom thresholds are needed for the
dashboard, they can be passed as Worker-level environment variables in a
future enhancement.

The window reuses `health.window` (default 7 days) for build-time queries.

**read-config.py** additions:

```python
healing = raw.get('healing', {})
# ...
'OVERUNITY_HEAL_BUILD_WARNINGS': str(healing.get('build-time-warnings', False)).lower(),
'OVERUNITY_HEAL_WARN_THRESHOLD': str(healing.get('warn-threshold', 0.7)),
'OVERUNITY_HEAL_CONSEC_FAILURES': str(healing.get('consecutive-failures', 3)),
```

### 4. Dashboard UI changes

**Warning badge on degraded bars:** When a class has a warning, append a
badge to its bar row:

```html
<span class="heal-warn-badge">⚠ 50%</span>
```

Yellow badge for `trigger: "rate"`, red badge for `trigger: "consecutive"`.

**Banner at top of heal panel:** When any class has a warning, show a
banner above the donut chart:

```html
<div class="heal-warn-banner">
  <div class="warn-icon">⚠</div>
  <div class="warn-text">
    <strong>network</strong> healing at 50% (threshold: 70%)
    — Check GitHub Actions runner connectivity
  </div>
</div>
```

Multiple warnings stack vertically. Each shows the class name, current
rate, threshold, and escalation suggestion.

The dashboard uses Worker-default threshold (0.7) and consecutive-failure
count (3). The `overunity.yaml` config values (`warn-threshold`,
`consecutive-failures`) affect build-time annotations only — see §3.

### 5. Build-time annotations (opt-in)

When `OVERUNITY_HEAL_BUILD_WARNINGS=true` and a heal attempt fails:

In `run_with_healing()`, after `emit_heal_attempt "failure"`:

```bash
if [ "${OVERUNITY_HEAL_BUILD_WARNINGS:-false}" = "true" ] && [ -n "${OVERUNITY_STORAGE_URL:-}" ]; then
  heal_feedback_response=$(curl -sf --connect-timeout 3 --max-time 10 "${OVERUNITY_STORAGE_URL}/storage/heal-stats?window_days=${OVERUNITY_HEALTH_WINDOW:-7}&threshold=${OVERUNITY_HEAL_WARN_THRESHOLD:-0.7}&consec=${OVERUNITY_HEAL_CONSEC_FAILURES:-3}" 2>/dev/null || echo '[]')
  IFS_SAVE="$IFS"
  IFS=','
  for cls in $HEAL_CLASSES; do
    warning=$(echo "$heal_feedback_response" | python3 -c "
import json,sys
cls=sys.argv[1]
data=json.load(sys.stdin)
for r in data:
  if r.get('error_class')==cls and r.get('warning'):
    print(r['warning'].get('suggestion',''))
    break
" "$cls" 2>/dev/null)
    if [ -n "$warning" ]; then
      echo "::warning::[$PHASE] $cls healing effectiveness degraded — $warning"
    fi
  done
  IFS="$IFS_SAVE"
fi
```

The `--connect-timeout 3 --max-time 10` ensures the build does not block
for minutes if the Worker is slow (Turso database unarchiving can take
15-30 seconds with exponential backoff). The build-time feedback is
advisory — a 10-second cap is generous. On timeout, the `|| echo '[]'`
fallback suppresses the annotation silently.

### 6. Degradation for storage:none

When `storage.backend: none`, the Worker is unavailable. The dashboard's
existing `aggregateHealStats()` function already computes stats from the
history array (populated from dashboard KV, not storage). Extend this
client-side aggregation to also compute rate-based warnings using the
same threshold logic. The warning shows the class name and computed rate:

```javascript
for (const [cls, data] of Object.entries(byClass)) {
  const rate = data.total > 0 ? data.succeeded / data.total : 1;
  if (rate < threshold) {
    warnings.push({
      error_class: cls,
      repair_rate: rate,
      warning: { trigger: 'rate', suggestion: null }
    });
  }
}
```

No escalation suggestions are available without the Worker, so the banner
shows the rate and class name without a suggestion. Build-time annotations
are not available without storage (the curl would fail silently and produce
no annotation).

**Limitation:** Consecutive failure warnings are not supported in the
storage:none path. The dashboard KV history stores per-build summary data,
not per-event ordering, so computing consecutive streaks client-side would
require event-level data that is not available. Rate-based warnings are
the only feedback channel for storage:none users.

## Deferred

### Temporal trends (Issue #19 requirement 4)

Requirement 4 ("Track remedy effectiveness rate per error class over time")
implies trend data — the ability to see whether a class's effectiveness is
improving or declining. The initial implementation provides current-window
aggregate rates. Temporal trends (a daily series analogous to the health
score's `daily` array) are deferred to a follow-up issue.

### Event emission (heal.degradation)

The initial spec proposed emitting `heal.degradation` events from dashboard
JavaScript. This is architecturally impossible — `events_emit` is a shell
function, and the cloudflare-kv events backend is a no-op for client-side
emission. Proper event emission requires integration with the build
pipeline's finalize flow (for webhook/github-artifacts backends) and the
dashboard Worker's KV write path (for cloudflare-kv). This is deferred to
a follow-up issue alongside temporal trends, as both features build on the
same foundation.

## Testing

1. **assemble-storage-payload.py:** Test `remedy_succeeded` mapping from
   `retry_outcome`. Verify events in the flush payload have correct
   `remedy_succeeded` values for both success and failure outcomes.

2. **Worker heal-stats:** Test the extended endpoint with threshold and
   consec parameters. Test consecutive-failure detection with various
   event sequences (all failures, interleaved successes, single success
   at head). Test that detect-only classes are excluded. Test that
   consecutive failure counts are bounded to the analysis window.

3. **Dashboard:** Manual verification of badge rendering, banner display.
   Test with mock heal-stats responses containing warnings. Test
   storage:none fallback with client-side warning computation.

4. **Build-time:** Test the curl + parse path in run-with-progress.sh
   with mock storage responses. Verify annotation format. Verify `$cls`
   is passed via `sys.argv[1]`, not shell interpolation. Verify curl
   timeouts are present. Test with multi-class `HEAL_CLASSES` values
   (e.g., `corrupt_jar,network`) to verify comma-separated iteration.

5. **Existing test suite:** Ensure the 65+ regression tests pass —
   assemble-storage-payload.py changes must be backward compatible.

6. **Escalation suggestion divergence:** Add a test to
   `tests/test-ci-scripts.py` that extracts error class names from
   `universal_healing_rules()` and all provider `provider_healing_rules()`
   functions, then compares against the `ESCALATION_SUGGESTIONS` keys in
   the Worker source. The test fails if any healing class with a remedy
   (non-detect-only, i.e. third field is non-empty) is missing from the
   Worker constant. This catches divergence at CI time before deployment.

## Files Changed

| File | Change |
|------|--------|
| `scripts/assemble-storage-payload.py` | Map `retry_outcome` to `remedy_succeeded` on heal events |
| `scripts/run-with-progress.sh` | Add build-time feedback query with curl timeouts |
| `scripts/read-config.py` | Add `healing.*` config parsing |
| `scripts/backends/turso/worker/src/index.js` | Extend heal-stats with threshold/consec params, windowed consecutive failure query, warning logic, escalation suggestions constant, remedy_attempted filter |
| `scripts/backends/dashboard/cloudflare/index.html` | Warning badges, banner, storage:none fallback warnings (rate-based only) |
| `scripts/backends/storage/INTERFACE.md` | Update `storage_query_heal_stats` with new params and response schema |
| `docs/configuration.md` | Document `healing` config section |
| `tests/test-ci-scripts.py` | Tests for remedy_succeeded mapping, new config, build-time feedback, escalation suggestion divergence detection |

## References

- `scripts/run-with-progress.sh:206-402` — existing heal telemetry and rules
- `scripts/assemble-storage-payload.py:134-160` — existing heal_events assembly and health score
- `scripts/backends/turso/worker/src/index.js:172-183` — existing heal-stats query
- `scripts/backends/turso/worker/src/index.js:355-363` — Turso unarchive retry with exponential backoff
- `scripts/backends/dashboard/cloudflare/index.html:915-1030` — existing heal panel
- `scripts/backends/storage/INTERFACE.md` — storage interface contract
- `scripts/providers/maven/provider.sh:183-185` — provider-specific healing rules
- `docs/configuration.md:155-165` — existing health config
- Issue #13 — healing telemetry (closed, provides data foundation)
- Issue #22 — worker write-budget (closed, provides storage infrastructure)
- Issue #24 — heal effectiveness panel (closed, provides dashboard UI foundation)
- Issue #107 — temporal trends follow-up
- Issue #108 — event emission follow-up
