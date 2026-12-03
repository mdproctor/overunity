# Design: GitHub PR Annotations

**Issue:** #32 — GitHub PR annotations — enriched status checks and comments
**Branch:** `issue-032-github-pr-annotations`
**Date:** 2026-12-03

## Overview

Add PR-visible build feedback to reactor.yml: a structured PR comment
with test results, self-healing events, and health metrics, plus a
GitHub Check Run with per-file failure annotations. Both are posted
from the finalize job using data already assembled by the build pipeline.

## PR Context Resolution

Reactor is a reusable workflow (`workflow_call`). It does not control the
caller's trigger. PR context availability depends on the caller:

1. **Auto-detect:** Read `github.event.pull_request.number` — available
   when the caller triggers on `pull_request`
2. **Input override:** New optional `pr_number` input on `workflow_call`.
   Consumers with push-based triggers pass the PR number explicitly.
   Explicit input takes precedence when both are present.
3. **Fallback:** When neither is available, the annotation script is a
   no-op. Build data still goes to `GITHUB_STEP_SUMMARY` (existing
   behavior) and storage (if configured).

The resolved PR number is passed to the annotation script as an
environment variable.

## Permissions

reactor.yml's `permissions:` block must add:

```yaml
permissions:
  contents: write
  packages: read
  actions: write
  pull-requests: write   # NEW — for PR comments
  checks: write          # NEW — for Check Run annotations
```

Consumers using the reusable workflow inherit these permissions via
`workflow_call`. Consumers with restrictive top-level `permissions:`
in their own workflow must also grant these permissions.

## New Script: `scripts/annotate-pr.sh`

Single script sourced from `.overunity/scripts/`. Called from the
finalize job after storage flush and dashboard finalization.

### Inputs (environment variables)

| Variable | Source | Required |
|----------|--------|----------|
| `PR_NUMBER` | Resolved by finalize step | Yes (script no-ops if empty) |
| `STORAGE_PAYLOAD` | Path to assembled storage payload JSON | Yes |
| `GITHUB_TOKEN` | Workflow secret | Yes |
| `GITHUB_REPOSITORY` | Actions context | Yes (automatic) |
| `GITHUB_RUN_ID` | Actions context | Yes (automatic) |
| `GITHUB_SHA` | Actions context | Yes (automatic) |
| `OVERUNITY_STORAGE_BACKEND` | From read-config | No (enables historical sections) |
| `CI_DASHBOARD_URL` | From read-config | No (enables dashboard link) |

### Script Flow

```
1. Exit early if PR_NUMBER is empty
2. Read storage payload JSON
3. If storage backend != 'none':
     Query storage_query_builds for last green build on base branch
     Query storage_query_flaky_tests for flaky test history
4. Render PR comment markdown (see Template below)
5. Search for existing comment with marker <!-- overunity-build:$GITHUB_RUN_ID -->
   - Found: update via gh pr comment --edit
   - Not found: create via gh pr comment --body
6. Create/update Check Run via GitHub Checks API (see Check Run below)
```

### Error Handling

- API failures (gh, curl) are logged but do not fail the finalize job.
  The annotation script uses `set +e` for API calls and reports
  warnings via `echo "::warning::"`.
- Missing storage payload: skip annotation entirely with a warning.
- Storage query failures: skip historical sections, post core sections.

## PR Comment Template

### Always-visible header

```markdown
<!-- overunity-build:$RUN_ID -->
## Overunity Build — ✅ Passed / ❌ Failed

**Tests:** 42 passed, 2 failed, 1 flaky | **Healed:** 1 infra issue
**Health:** 0.92 (↑0.03 vs main) | **Duration:** 4m 32s (↓12s vs last green)

[View dashboard →](dashboard-url)
```

When no storage backend: omit the delta values (`↑0.03`, `↓12s`).
When no dashboard: omit the link.

### Collapsible sections

#### Test Failures (when `total_failed > 0`)

```markdown
<details>
<summary>❌ 2 test failures</summary>

| Phase | Test | Flaky? |
|-------|------|--------|
| Level 3 — core-engine | com.example.FooTest#testBar | 🔁 Yes |
| Level 5 — api-gateway | com.example.BazTest#testQux | No |

</details>
```

#### Flaky Tests (when `total_flaky > 0` and storage available)

```markdown
<details>
<summary>🔁 1 flaky test (historical)</summary>

| Test | Flake rate (30d) | Last 5 runs |
|------|------------------|-------------|
| com.example.FooTest#testBar | 23% | ✅❌✅❌✅ |

</details>
```

#### Self-Healing Events (when `total_heals > 0`)

```markdown
<details>
<summary>🔧 1 infrastructure issue self-healed</summary>

| Phase | Error Class | Outcome |
|-------|-------------|---------|
| Level 2 — data-layer | corrupt_jar | ✅ Healed |

</details>
```

#### Build Timing (when storage available for comparison)

```markdown
<details>
<summary>⏱️ Timing breakdown</summary>

| Metric | This build | Last green | Delta |
|--------|-----------|------------|-------|
| Total | 4m 32s | 4m 44s | ↓12s |
| Build | 2m 10s | 2m 15s | ↓5s |
| Test | 2m 22s | 2m 29s | ↓7s |

</details>
```

### Section Visibility Rules

| Section | Condition |
|---------|-----------|
| Header (always) | Always shown |
| Test Failures | `total_failed > 0` |
| Flaky Tests | `total_flaky > 0` AND storage backend configured |
| Self-Healing | `total_heals > 0` |
| Timing | Storage backend configured AND last green build found |
| Health Delta | Storage backend configured AND baseline health found |

On a clean green build with no flaky tests and no heals, the comment
is just the header — two lines of stats plus the dashboard link.

## Check Run

Created via the GitHub Checks API (`POST /repos/{owner}/{repo}/check-runs`).

### Check Run Fields

| Field | Value |
|-------|-------|
| `name` | `Overunity Build` |
| `head_sha` | `$GITHUB_SHA` |
| `status` | `completed` |
| `conclusion` | `success` / `failure` / `cancelled` (from storage payload) |
| `output.title` | `42 tests passed, 2 flaky, 1 infra healed` (compact summary) |
| `output.summary` | Same markdown as PR comment (minus the HTML marker) |
| `output.annotations` | Per-test-failure annotations (see below) |

### Annotations

For each test failure in the storage payload, create an annotation:

```json
{
  "path": "<test file path if available, else repo name>",
  "start_line": 1,
  "end_line": 1,
  "annotation_level": "failure",
  "message": "Test failed: com.example.FooTest#testBar",
  "title": "Test Failure — Level 3 (core-engine)"
}
```

Test file paths are not currently in the storage payload (only test
names). Phase 1: use the repo name from the phase as the `path`.
Future enhancement (when test-to-file mapping is available): use
actual file paths for inline diff annotations.

### Idempotency

Check Runs are identified by `name` + `head_sha`. The Checks API
supports `POST` to create and `PATCH` to update. The script lists
existing check runs for the SHA, finds one with matching name, and
updates it on re-run.

## Reactor.yml Changes

### New input

```yaml
workflow_call:
  inputs:
    pr_number:
      description: "PR number for annotations (auto-detected from PR triggers, manual override for push triggers)"
      type: string
      default: ''
```

### Finalize job additions

After the "Build summary" step and before "Auto-retry":

```yaml
- name: Resolve PR number
  id: pr
  run: |
    PR="${{ inputs.pr_number }}"
    if [ -z "$PR" ]; then
      PR="${{ github.event.pull_request.number }}"
    fi
    echo "number=$PR" >> "$GITHUB_OUTPUT"

- name: Annotate PR
  if: steps.pr.outputs.number != ''
  env:
    PR_NUMBER: ${{ steps.pr.outputs.number }}
    STORAGE_PAYLOAD: /tmp/storage-payload.json
    OVERUNITY_STORAGE_BACKEND: ${{ needs.read-config.outputs.storage-backend }}
  run: bash .overunity/scripts/annotate-pr.sh
  continue-on-error: true
```

`continue-on-error: true` ensures annotation failures never fail the
build.

## Testing

- Unit tests in `tests/test-annotate-pr.py`: mock `gh` and `curl`,
  verify comment markdown generation for each scenario (all green,
  failures, flaky, heals, no storage, no dashboard)
- Fixture: extend `tests/fixtures/` with sample storage payloads for
  each scenario
- Integration: manual test on a PR in the overunity repo itself

## Scope Boundaries

**In scope:**
- PR comment with test results, heal events, health metrics
- Check Run with summary and per-failure annotations
- Conditional historical sections (storage-dependent)
- Comment idempotency (update on re-run)
- Graceful degradation (no PR, no storage, no dashboard)

**Out of scope:**
- Per-file line-level annotations (requires test-to-file mapping, future work)
- Detailed healing telemetry (#13 not yet landed — use available heal_events data)
- Slack/email notifications (separate feature)
- Comment cleanup on PR close

## References

- reactor.yml:1180-1437 — finalize job (current implementation)
- reactor.yml:119-122 — current permissions block
- scripts/assemble-storage-payload.py — storage payload schema
- scripts/backends/storage/INTERFACE.md — storage query functions
- scripts/backends/dashboard/INTERFACE.md — dashboard read functions
- scripts/update-progress.sh — dashboard progress reporting
- Issue #12 (failure taxonomy) — closed, provides structured failure types
- Issue #13 (healing telemetry) — open, limits available heal detail
