# Blog Index

| File | Date | Title |
|------|------|-------|
| [2026-11-29-mdp01-build-mode-and-backlog.md](2026-11-29-mdp01-build-mode-and-backlog.md) | 2026-11-29 | Redesigned test_mode→build_mode as clean 2×2, designed test-only mode with hybrid cache, prioritised 20-issue backlog |
| [2026-11-29-mdp02-generate-slices-unbricked.md](2026-11-29-mdp02-generate-slices-unbricked.md) | 2026-11-29 | Removed hardcoded casehub references from generate-slices.py — now config-driven via overunity.yaml |
| [2026-11-30-mdp01-generics-audit-and-kv-split.md](2026-11-30-mdp01-generics-audit-and-kv-split.md) | 2026-11-30 | Generics audit (4 issues) + KV split restoring events within write budget |
| [2026-11-30-mdp02-four-cache-and-wiring-fixes.md](2026-11-30-mdp02-four-cache-and-wiring-fixes.md) | 2026-11-30 | Four CI fixes from casehub-all comparison: 429 cascade prevention, warm cache contamination, pipe-to-while subshell bug, and timing data wiring for slice rebalancing |
| [2026-11-30-mdp03-publish-abstraction.md](2026-11-30-mdp03-publish-abstraction.md) | 2026-11-30 | Moved Maven-specific publish logic into provider functions, added snapshotVersions to metadata |
| [2026-11-30-mdp04-docs-single-source.md](2026-11-30-mdp04-docs-single-source.md) | 2026-11-30 | Documentation single-source: 6 factual errors fixed, README stripped to links, website docs auto-generated from markdown |
| [2026-11-30-mdp05-build-file-contract.md](2026-11-30-mdp05-build-file-contract.md) | 2026-11-30 | Provider-agnostic consumer contract — build-file replaces pom, two-phase warm-cache, all 6 providers enforce build_file arg |
| [2026-11-30-mdp06-four-scripts-one-spi.md](2026-11-30-mdp06-four-scripts-one-spi.md) | 2026-11-30 | Four new SPI functions complete provider extraction — slicing, verification, module discovery all go through the provider interface |
| [2026-11-30-mdp07-storage-backend-interface.md](2026-11-30-mdp07-storage-backend-interface.md) | 2026-11-30 | Storage backend interface — fourth pluggable extension point for build intelligence persistence via Turso |
| [2026-12-01-mdp01-turso-backend.md](2026-12-01-mdp01-turso-backend.md) | 2026-12-01 | Turso storage backend — 5-table schema, chunked flush, archival handling, provider test_results, health_score |
| [2026-12-01-mdp02-split-tracker-reunified.md](2026-12-01-mdp02-split-tracker-reunified.md) | 2026-12-01 | Discovered and resolved a split issue tracker between mdproctor/overunity and casehubio/overunity — migrated 9 issues, ported stranded code fixes, fixed POM scanner and hero card |
| [2026-12-01-mdp03-debounce-phase-transitions.md](2026-12-01-mdp03-debounce-phase-transitions.md) | 2026-12-01 | Client-side debounce skips in_progress writes for fast phases — 144 HTTP calls per build drops to 52 |
| [2026-12-01-mdp04-hero-card-redesign.md](2026-12-01-mdp04-hero-card-redesign.md) | 2026-12-01 | Hero card redesign — 9 cards in 3 themed rows replace the full-viewport splash |
| [2026-12-01-mdp05-pom-scan-false-positives.md](2026-12-01-mdp05-pom-scan-false-positives.md) | 2026-12-01 | Fix 333 false positives in POM scanner — groupId filtering and collision detection |
| [2026-12-01-mdp06-cache-and-dispatch-design.md](2026-12-01-mdp06-cache-and-dispatch-design.md) | 2026-12-01 | Cohesive cache architecture and topology-aware dispatch design — designing 4 issues together to avoid rework |
| [2026-12-02-mdp07-kv-budget-and-dead-code.md](2026-12-02-mdp07-kv-budget-and-dead-code.md) | 2026-12-02 | KV budget trimming: history to R2, phase update dead code cleanup, batch endpoint design |
| [2026-12-02-mdp08-phase-batching.md](2026-12-02-mdp08-phase-batching.md) | 2026-12-02 | Client-side phase batching — collapsed N Worker invocations per level to one, removed dead code paths, finished epic #69 |
| [2026-12-03-mdp09-cancelled-build-recovery.md](2026-12-03-mdp09-cancelled-build-recovery.md) | 2026-12-03 | Cancelled builds lost all storage, dashboard, and counter data — fixed by removing cancellation guards from finalize and adding cancelled as a third conclusion value |
| [2026-12-03-mdp10-pr-annotations.md](2026-12-03-mdp10-pr-annotations.md) | 2026-12-03 | PR annotations — enriched comments and Check Runs from build data on pull requests |
| [2026-12-03-mdp11-heal-telemetry-and-panel.md](2026-12-03-mdp11-heal-telemetry-and-panel.md) | 2026-12-03 | Structured heal telemetry records and dashboard effectiveness panel |
| [2026-12-03-mdp04-one-number-for-ci-health.md](2026-12-03-mdp04-one-number-for-ci-health.md) | 2026-12-03 | Composite CI health metric (0-100) over a rolling window — formula, degradation, trend display |
| [2026-12-04-mdp01-declarative-healing-rules.md](2026-12-04-mdp01-declarative-healing-rules.md) | 2026-12-04 | Declarative healing rule engine replacing 200 lines of if/grep blocks with tab-delimited rules and a two-phase evaluation loop |
| [2026-12-04-mdp02-otel-semantic-conventions.md](2026-12-04-mdp02-otel-semantic-conventions.md) | 2026-12-04 | OTel CI/CD semantic convention attributes added to events, dashboard, and storage — interoperable with Grafana/Datadog/Elastic |
| [2026-12-04-mdp03-maven-mirror-eliminates-429s.md](2026-12-04-mdp03-maven-mirror-eliminates-429s.md) | 2026-12-04 | R2-backed Maven Central caching mirror eliminates 429 rate-limit failures — zero consumer config |
| [2026-12-06-mdp01-federated-dashboard-views.md](2026-12-06-mdp01-federated-dashboard-views.md) | 2026-12-06 | Federated dashboard: one static HTML page aggregates builds from multiple Cloudflare Workers across orgs, with comparative analytics |
| [2026-12-06-mdp02-cross-level-dep-detection.md](2026-12-06-mdp02-cross-level-dep-detection.md) | 2026-12-06 | Auto-detect cross-level Maven module dependencies — pre-computed artifact maps replace manual pipeline.yaml exclusions |
| [2026-12-06-mdp03-perf-parity-setup-overhead.md](2026-12-06-mdp03-perf-parity-setup-overhead.md) | 2026-12-06 | Found and fixed 13 min of redundant setup per CI level job — base module rebuild, triple JAR validation, unnecessary submodule init |
| [2026-12-06-mdp04-backend-tck-suites.md](2026-12-06-mdp04-backend-tck-suites.md) | 2026-12-06 | TCK conformance suites for all 6 backend types — 3 levels (existence, shape, semantics) across 16 implementations |
| [2026-12-07-mdp01-flaky-test-detection.md](2026-12-07-mdp01-flaky-test-detection.md) | 2026-12-07 | Provider-agnostic flaky test rerun — one config line, five providers, free alternative to BuildPulse |
| [2026-12-07-mdp02-heal-feedback-loop.md](2026-12-07-mdp02-heal-feedback-loop.md) | 2026-12-07 | Healing feedback loop: dashboard warnings and build-time annotations when remedies are chronically ineffective |
| [2026-12-07-mdp03-heal-trends-and-events.md](2026-12-07-mdp03-heal-trends-and-events.md) | 2026-12-07 | Per-class daily repair_rate trends with sparklines, plus heal.degradation event emission across all backends |
| [2026-12-07-mdp04-fleet-index-page.md](2026-12-07-mdp04-fleet-index-page.md) | 2026-12-07 | Fleet health card for federated sources landing — breakdown, alerts, topology badges, rankings column |
| [2026-12-07-mdp05-dora-and-flaky-panels.md](2026-12-07-mdp05-dora-and-flaky-panels.md) | 2026-12-07 | DORA-lite metrics and flaky test tracker — two dashboard panels from the same Worker/storage/dashboard pattern |
| [2026-12-08-mdp01-management-console-design.md](2026-12-08-mdp01-management-console-design.md) | 2026-12-08 | Designed the overunity management console — visual pipeline builder on casehub pages gravity grid, three-layer model, auto-suggest, slices/splices, extension awareness |
| [2026-12-09-mdp01-schema-driven-config.md](2026-12-09-mdp01-schema-driven-config.md) | 2026-12-09 | Schema-driven backend config replaces hard-coded wizard forms with JSON Schema composition and deploy providers |
| [2026-12-09-MP01-file-output-tiers.md](2026-12-09-MP01-file-output-tiers.md) | 2026-12-09 | Three-tier file output for the wizard — FS Access API, zip download, copy-paste |
