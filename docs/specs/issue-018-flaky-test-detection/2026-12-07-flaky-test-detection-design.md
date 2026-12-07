# Flaky test detection — provider-agnostic rerun-on-failure

**Issue:** #18
**Branch:** issue-018-flaky-test-detection
**Date:** 2026-12-07

## Problem

Flaky test detection currently depends on Maven Surefire's
`rerunFailingTestsCount`. Other providers have no flaky detection.
BuildPulse charges $119/month for this — offering it free in overunity
is a differentiator.

A test failure today immediately fails the build (`[FAILURE_CLASS]
test_failure`, exit non-zero). There is no distinction between a
genuinely broken test and one that fails intermittently due to timing,
concurrency, or external service flakiness.

## Design

### Core mechanism

Insert a flaky rerun step into `run_with_healing()` in
`run-with-progress.sh`. When a test failure is detected and
`flaky-detection: true` is set in `overunity.yaml`, the system:

1. Calls `provider_parse_stats(logfile)` to extract failed test names
   from the build log
2. Writes failed test identifiers to `/tmp/failed-tests-$PHASE.txt`
   (one per line)
3. Calls `provider_rerun_failed_tests_cmd(repo, build_file,
   failed_tests_file)` to get a provider-specific rerun command
4. Runs the rerun command (plain eval — not through self-healing)
5. If rerun passes → `[FAILURE_CLASS] flaky_test`, exit 0
6. If rerun fails → original `test_failure` classification, exit non-zero

This mirrors the existing infrastructure retry pattern (lines 448-449)
where a failed build is retried once after repair. Single rerun attempt
— a test that fails twice in a row is broken, not flaky.

### Insertion point

In `run_with_healing()` (run-with-progress.sh), between the
test-failure detection block (line 412-416) and the `return $EXIT_CODE`:

```
Current:
  if grep -qE "$TEST_FAILURE_PATTERN" "$LOGFILE"; then
    echo "[FAILURE_CLASS] test_failure"
    return $EXIT_CODE
  fi

New:
  if grep -qE "$TEST_FAILURE_PATTERN" "$LOGFILE"; then
    if [ "${OVERUNITY_FLAKY_DETECTION:-}" = "true" ] &&
       type -t provider_rerun_failed_tests_cmd >/dev/null 2>&1; then
      # extract failed tests, rerun, classify
      ...
      if rerun passes: return 0
    fi
    echo "[FAILURE_CLASS] test_failure"
    return $EXIT_CODE
  fi
```

### Context passing

`run_with_healing()` needs `repo` and `build_file` to construct the
rerun command. These are passed via environment variables, consistent
with the existing `OVERUNITY_*` pattern:

- `OVERUNITY_REPO` — set by `build-level.sh` in the per-repo loop
- `OVERUNITY_BUILD_FILE` — set by `build-level.sh` after build file
  resolution

### Failed test extraction

`provider_parse_stats` already returns structured `test_results` with
individual test names, classes, and status for all 5 providers. The
flaky rerun logic:

1. Calls `provider_parse_stats "$LOGFILE"` and captures the JSON output
2. Extracts entries with `status: "failed"` using Python
3. Writes `test_name` values to `/tmp/failed-tests-$PHASE.txt`

If no failed tests can be extracted (empty test_results, parse failure),
the rerun is skipped and the original test_failure classification stands.

### Provider rerun commands

New optional provider function:
`provider_rerun_failed_tests_cmd(repo, build_file, failed_tests_file)`

Returns a command string that runs only the tests listed in
`failed_tests_file` (one test identifier per line).

| Provider | Rerun command |
|----------|--------------|
| Maven | `mvn test -f $build_file -pl $module -Dtest=$class#method` |
| npm | `npx jest --testNamePattern "test1\|test2"` |
| Gradle | `gradle test --tests "Class.method"` |
| Rust | `cargo test test_name1 test_name2` |
| dotnet | `dotnet test --filter "FullyQualifiedName~Test1\|..."` |

For Maven, test identifiers from parse_stats are
`com.example.FooTest.testBar` — the rerun command needs to convert to
Surefire format `com.example.FooTest#testBar`.

### Configuration

```yaml
# overunity.yaml
flaky-detection: true  # default: false
```

`read-config.py` outputs `flaky-detection` → `OVERUNITY_FLAKY_DETECTION`
environment variable, passed through reactor.yml via `config_json`.

### Telemetry

When a flaky rerun succeeds:

```
[FAILURE_CLASS] flaky_test
[FLAKY_TESTS] com.example.FooTest.testBar,com.example.BazTest.testQux
```

The `[FLAKY_TESTS]` marker records individual test identities for
cross-build correlation in the flaky test tracker (#26). The
`provider_parse_stats` output for the rerun is NOT recorded separately
— only the original failure's test names matter for tracking.

When a flaky rerun fails, the original markers stand:
```
[FAILURE_CLASS] test_failure
```

### Exit code

Successful flaky rerun → exit 0. The build is green. Flaky tests are
logged for telemetry but do not block CI. This matches industry standard
(BuildPulse, Surefire rerun, Bazel `--flaky_test_attempts`).

### Graceful degradation

- Provider doesn't implement `provider_rerun_failed_tests_cmd` →
  flaky detection silently skipped, original test_failure behavior
- `provider_parse_stats` returns no test_results or no failed tests →
  rerun skipped
- `flaky-detection` not set in config → feature disabled (default)
- Rerun command itself fails to execute → original test_failure

## Changes by file

### `scripts/run-with-progress.sh`

- `run_with_healing()`: insert flaky rerun block after test failure
  detection
- New helper `extract_failed_tests()`: calls `provider_parse_stats`,
  writes failed test names to file
- New telemetry: `[FAILURE_CLASS] flaky_test`, `[FLAKY_TESTS] ...`

### `scripts/build-level.sh`

- Export `OVERUNITY_REPO="$repo"` and `OVERUNITY_BUILD_FILE="$BF"`
  before calling `run-with-progress.sh` in the per-repo loop

### `scripts/read-config.py`

- Add `flaky-detection` config key (boolean, default false)
- Output as `flaky-detection` in job outputs

### `scripts/providers/INTERFACE.md`

- Document `provider_rerun_failed_tests_cmd` as optional function
- Specify contract: reads test names from file, returns command string

### `scripts/providers/maven/provider.sh`

- Add `provider_rerun_failed_tests_cmd(repo, build_file, failed_tests_file)`
- Convert `com.example.FooTest.testBar` → Surefire format
  `com.example.FooTest#testBar`
- Command: `mvn test -f $build_file -Dtest=$tests $BUILD_FLAGS`

### `scripts/providers/npm/provider.sh`

- Add `provider_rerun_failed_tests_cmd`
- Command: `npx jest --testNamePattern "$pattern"`

### `scripts/providers/gradle/provider.sh`

- Add `provider_rerun_failed_tests_cmd`
- Command: `gradle test --tests "$tests"`

### `scripts/providers/rust/provider.sh`

- Add `provider_rerun_failed_tests_cmd`
- Command: `cargo test $test_names`

### `scripts/providers/dotnet/provider.sh`

- Add `provider_rerun_failed_tests_cmd`
- Command: `dotnet test --filter "$filter"`

## Testing

1. Unit tests for each provider's `provider_rerun_failed_tests_cmd`:
   given a failed-tests file, verify correct command string
2. Unit tests for `extract_failed_tests`: given a mock logfile with
   known test failures, verify correct test names written to file
3. Integration test: mock `run_with_healing` flow — first run returns
   test failure, rerun returns success → verify exit 0 and
   `[FAILURE_CLASS] flaky_test` in log
4. Integration test: first run returns test failure, rerun also fails →
   verify exit non-zero and `[FAILURE_CLASS] test_failure`
5. Edge cases: no failed tests extractable, provider doesn't implement
   rerun function, flaky-detection disabled in config
6. Existing test suite must continue to pass: `python3 tests/test-ci-scripts.py`

## Scope exclusions

- **Flaky test tracker dashboard** (#26) — downstream consumer of
  `[FLAKY_TESTS]` telemetry. Separate issue.
- **Healing effectiveness feedback** (#19) — the flaky rerun is logged
  as a distinct failure class, not as a heal event. No changes to
  healing telemetry.
- **Multi-attempt reruns** — single rerun is sufficient. A test that
  fails twice is broken.
- **Provider-native rerun mechanisms** (Surefire rerunFailingTestsCount)
  — the orchestration-level rerun replaces these for consistency.

## References

- scripts/run-with-progress.sh:391-469 — run_with_healing() flow
- scripts/run-with-progress.sh:412-416 — test failure detection
- scripts/providers/INTERFACE.md — provider function contracts
- scripts/providers/maven/provider.sh:199-306 — Maven parse_stats
- scripts/providers/npm/provider.sh:83-129 — npm parse_stats
- scripts/providers/gradle/provider.sh — Gradle parse_stats
- scripts/providers/rust/provider.sh — Rust parse_stats
- scripts/providers/dotnet/provider.sh — dotnet parse_stats
- scripts/build-level.sh:189-209 — per-repo build loop
- scripts/read-config.py — config parser
- GitHub issue #12 — failure taxonomy (closed, dependency)
- GitHub issue #15 — provider stats parsing (closed, dependency)
- GitHub issue #26 — flaky test tracker (downstream)
