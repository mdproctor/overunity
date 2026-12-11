# Work Notes: #116 — Phase-update deferred batches not reaching Worker

## Session 2026-12-11: Diagnostics and metric fix

### What was done

1. **Extensive root cause analysis** — traced the full deferred batch path
   end-to-end: `run-with-progress.sh --defer-result` → `/tmp/phase-result-*.json`
   → `cleanup_deferred` EXIT trap → `update-progress.sh phase-batch` →
   `dashboard_write_phases` → Worker `/phases` handler. Confirmed the dry-run
   path works correctly locally.

2. **Added diagnostic logging to `cleanup_deferred`** in `build-level.sh` —
   now logs file count, batch size, and call result via `::notice::`.
   Previously had zero CI-visible output on any code path.

3. **Fixed `dashboard_write_phases`** in cloudflare backend — replaced
   `curl -sf` (silences HTTP errors) with `curl -s` + explicit HTTP status
   check. Now reports actual HTTP code on failure.

4. **Fixed Worker `trackMetric` placement** — moved `trackMetric(current,
   'http_requests')` before the `if (current?.phases)` guard in both batch
   and single-phase handlers. Previously, requests arriving when `current`
   was null/missing phases were invisible to metrics.

5. **5 new tests** — 3 in test-ci-scripts.py (cleanup_deferred logging,
   dashboard_write_phases HTTP status, dry-run JSON compatibility), 2 in
   test-kv-budget.mjs (trackMetric ordering for both handlers).

6. **Code review** — dispatched independent reviewer, one Important finding
   (single-phase handler test gap) fixed.

7. **Diary entry** written.

8. **casehub-all fix** — dashboard title "Overunity CI" → "CaseHub CI" on
   branch `wip/fix-dashboard-title` in casehub-all. HANDOFF updated in
   casehub-all workspace.

### What is NOT done

The actual root cause is still unknown. The diagnostics will reveal it on
the next CI build. Hypotheses in priority order:

1. **Files don't exist when trap fires** — the `::notice::` will show
   `found 0 phase result files` if this is the case
2. **HTTP error from Worker** — the new status check will show the actual
   HTTP code (e.g. 409 stale_run)
3. **Worker receives request but `current?.phases` is falsy** — the
   `trackMetric` fix means this will now show in metrics even if the merge
   is skipped

### Next steps

1. Land this branch on main (`work end` when ready)
2. Push overunity main to trigger CI on casehub-all
3. Check CI logs for the new `[deferred]` diagnostic lines
4. The diagnostic output will point directly to which layer failed
5. Fix the actual root cause based on evidence

### Commits on this branch

```
07552793 test(#116): add trackMetric ordering test for single-phase handler
39ddcb16 fix(#116): move trackMetric before guard in single-phase handler too
c051483c fix(#116): add diagnostics to deferred batch path + fix Worker metric blind spot
548972bc docs(#116): diary entry — deferred batch diagnostics
```

### Cross-repo changes

- casehub-all branch `wip/fix-dashboard-title`: `a5c1258 fix: dashboard title`
- casehub-all workspace HANDOFF updated
