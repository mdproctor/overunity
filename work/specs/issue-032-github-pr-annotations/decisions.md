# Decisions — Issue #32: GitHub PR Annotations

## D1: PR context resolution

**Choice:** Hybrid auto-detect + optional input override
**Alternatives:**
- PR-only auto-detect — zero config but no escape hatch for unusual triggers
- Require pr_number input — flexible but adds config burden on every consumer
- Auto-discover PR from SHA — fragile, adds API calls, may find multiple/zero PRs
**Rationale:** Auto-detect from `github.event.pull_request.number` covers the common case (PR-triggered callers) with zero config. Optional `pr_number` input lets consumers with push-based triggers or other patterns opt in. When neither is available, fall back to `GITHUB_STEP_SUMMARY` only. Explicit input wins when both are present.
**Trade-offs:** Two code paths (PR available vs not). Consumers with push triggers must add the input to get annotations.
**Sources:** reactor.yml:1180 (finalize job), GitHub Actions reusable workflow docs
**Exploration:** quick
**Status:** captured

## D2: Comment idempotency

**Choice:** Hidden HTML marker per workflow run (`<!-- overunity-build:$run_id -->`)
**Alternatives:**
- Single marker per PR (`<!-- overunity-build -->`) — cleaner thread but loses history of prior build attempts
**Rationale:** Each workflow run gets its own comment. Re-runs of the same run update the existing comment; new runs add a new comment. This preserves build history on the PR — teams can see how the build evolved across pushes.
**Trade-offs:** Multiple comments accumulate on PRs with many pushes. Acceptable for active PRs; old comments become collapsed by GitHub anyway.
**Sources:** GitHub PR comment API, common CI bot patterns (Codecov, Renovate)
**Exploration:** quick
**Status:** captured

## D3: Historical data availability

**Choice:** Conditional sections — show health score delta and timing comparison when storage backend is configured; omit cleanly when storage is `none`
**Alternatives:**
- Always show with N/A fallback — makes capability visible but adds noise
- Require storage for annotations — too restrictive, test results and heal events are valuable without history
**Rationale:** Core annotations (test results, heal events, failure counts) are always available from the dashboard progress data. Historical comparisons require storage queries. Conditional sections keep the comment clean for consumers without storage while rewarding those who have it.
**Trade-offs:** Template logic must handle presence/absence of historical data. Comment structure varies by configuration.
**Sources:** scripts/backends/storage/INTERFACE.md (storage_query_builds, storage_query_flaky_tests)
**Exploration:** quick
**Status:** captured

## D4: Enriched status mechanism

**Choice:** GitHub Check Run annotations via the Checks API
**Alternatives:**
- Commit status description — simple but limited to 140 chars, no structured data
- PR comment only, no status enrichment — simpler but less discoverable
**Rationale:** Check Runs support markdown summaries (up to 65535 chars), per-file annotations that appear inline on the PR diff, and structured conclusion/status. Test failures can be annotated at the file+line level (when file info is available). The summary provides the "42 tests passed, 2 flaky, 1 infra healed" overview. Requires `checks: write` permission.
**Trade-offs:** Checks API is more complex than Status API. Requires GITHUB_TOKEN with `checks: write` — must be added to reactor.yml permissions.
**Sources:** GitHub Checks API docs, reactor.yml permissions block
**Exploration:** quick
**Status:** captured

## D5: Script architecture

**Choice:** Single `scripts/annotate-pr.sh` script
**Alternatives:**
- Backend extension (new annotations backend type) — follows pluggable pattern but YAGNI; PR annotations are GitHub-specific with no realistic second implementation
- Split scripts (separate comment and check run) — same data, more coordination overhead
**Rationale:** PR annotations are a single GitHub-specific feature. The data is already assembled by finalize. One script reads it, formats two outputs (PR comment + Check Run), and posts them. No new abstractions needed.
**Trade-offs:** Not pluggable — if annotations need to work outside GitHub (e.g., GitLab MR comments), this script would need refactoring. Acceptable risk given the product is a GitHub Actions tool.
**Sources:** scripts/update-progress.sh (similar single-script pattern), scripts/publish-packages.sh
**Exploration:** quick
**Status:** captured

## D6: Comment template structure

**Choice:** Collapsible `<details>` sections with always-visible header
**Alternatives:**
- Flat markdown — simpler template but long comments on builds with many failures
- Minimal + dashboard link — least noise but least useful without leaving GitHub
**Rationale:** Header shows pass/fail status, key stats (test count, flaky count, heals), and health score at a glance. Test failure details, heal events, timing comparison, and health delta are in collapsible `<details>` sections — one click to expand. Keeps the PR thread clean while full detail is immediately accessible.
**Trade-offs:** Template is more complex than flat markdown. `<details>` rendering varies slightly across GitHub mobile vs desktop.
**Sources:** GitHub markdown rendering, Codecov/Renovate PR comment patterns
**Exploration:** quick
**Status:** captured
