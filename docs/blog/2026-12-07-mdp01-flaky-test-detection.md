---
layout: post
title: "Flaky test detection — free BuildPulse"
date: 2026-12-07
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [self-healing, testing, providers]
---

# Flaky test detection — free BuildPulse

BuildPulse charges $119/month to tell you which test failures are flaky. Overunity now does it for free, across five build providers, with a single config line.

The mechanism is simple: when a test fails, rerun just the failed tests. If they pass on retry, the build is green and the test names are recorded as flaky. A test that fails twice is broken, not flaky — one rerun is all you get.

```yaml
build:
  flaky-detection: true
```

## Where it lives

The rerun logic slots into `run_with_healing()` in `run-with-progress.sh` — the same function that handles infrastructure self-healing (corrupt JARs, CDN failures, OOM). The existing flow already distinguishes code failures (compilation) from test failures from infrastructure failures. I added a fourth path: test failure with flaky detection enabled → extract failed test names → rerun → classify.

![Flaky test rerun flow](images/flaky-test-rerun-flow.svg)

The extraction reuses `provider_parse_stats()`, which every provider already implements. It returns structured JSON with individual test names, classes, and statuses. A Python one-liner filters to `status: "failed"` and writes the names to a temp file. No new parser needed.

## Provider precision matters

Each test framework has its own syntax for running specific tests, and getting it wrong silently runs the wrong tests or no tests at all.

| Provider | Rerun command | The trap |
|----------|--------------|----------|
| Maven | `-Dtest=Class#method` | Test names from parse_stats use `.` as the method separator; Surefire needs `#` |
| npm | `--testNamePattern "escaped"` | Test names are human-readable ("should handle (edge cases)") — unescaped parens are regex syntax errors |
| Gradle | `--tests "Class.method"` | Needs one `--tests` flag per test — a single concatenated arg silently matches nothing |
| Rust | `cargo test --exact name` | Without `--exact`, `test_conn` also runs `test_conn_timeout` |
| dotnet | `FullyQualifiedName=Test` | `~` (contains) matches `Test1`, `Test10`, `Test123` — must use `=` for exact |

Each provider's `provider_rerun_failed_tests_cmd` handles its own conversion. The function reads test names from a file (one per line) and returns a command string — consistent with how `provider_build_cmd` and `provider_test_cmd` already work.

## The config chain that wasn't

Claude caught a showstopper during code review: the `flaky-detection` config key was flowing from `read-config.py` through to `build-level.yml`, but `reactor.yml` never declared it as an output of the `read-config` job. GitHub Actions silently drops undeclared outputs. The env var in the build step resolved to an empty string, the shell check never matched, and the feature was permanently disabled.

Every other config key — 33 of them — has an explicit output declaration. This one didn't because it was added to the Python config dict but not to the YAML outputs block. A missing line in a 1150-line workflow file.

## Telemetry

Flaky reruns integrate with the existing healing telemetry pipeline rather than creating a parallel path. A successful rerun writes three markers to the build log:

- `[FAILURE_CLASS] flaky_test` — the standard classification marker
- `[FLAKY_TESTS] TestA,TestB` — individual test identities
- `[HEAL_EVENT] {...}` — structured JSON for the storage backend

The OTel semantic conventions map `flaky_test` to `task.run.result: 'success'` — the build is green. The storage payload zeroes out `tests_failed` and moves the count to `tests_flaky`. A dashboard panel showing test failures won't count flaky-but-green builds as failures.

The test identity data feeds into the flaky test tracker (#26) — that's the downstream consumer that will correlate which tests flake across builds. This issue just gets the data flowing.
