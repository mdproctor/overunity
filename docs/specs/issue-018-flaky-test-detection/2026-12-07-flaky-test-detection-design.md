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
4. Runs the rerun command, capturing output to
   `/tmp/rerun-$PHASE.log` via `tee`
5. If rerun passes → write `[FAILURE_CLASS] flaky_test` and
   `[FLAKY_TESTS] test1,test2` to `$LOGFILE`, set `EXIT_CODE=0`,
   return 0
6. If rerun fails → original `test_failure` classification, exit non-zero

The rerun output is captured to a separate log so the original failure
log is preserved for diagnostics. `provider_parse_stats` is called on
the rerun log to update stats (zeroing `tests_failed`, incrementing
`tests_flaky`). Temp files (`/tmp/failed-tests-$PHASE.txt`,
`/tmp/rerun-$PHASE.log`) are cleaned up in the existing `cleanup` trap.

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
      FAILED_TESTS_FILE="/tmp/failed-tests-$PHASE.txt"
      extract_failed_tests "$LOGFILE" "$FAILED_TESTS_FILE"
      if [ -s "$FAILED_TESTS_FILE" ]; then
        RERUN_CMD=$(provider_rerun_failed_tests_cmd \
          "$OVERUNITY_REPO" "$OVERUNITY_BUILD_FILE" "$FAILED_TESTS_FILE")
        RERUN_LOG="/tmp/rerun-$PHASE.log"
        eval "$RERUN_CMD" 2>&1 | tee "$RERUN_LOG"
        RERUN_EXIT=${PIPESTATUS[0]}
        if [ "$RERUN_EXIT" -eq 0 ]; then
          FLAKY_NAMES=$(paste -sd, "$FAILED_TESTS_FILE")
          echo "[FAILURE_CLASS] flaky_test" >> "$LOGFILE"
          echo "[FLAKY_TESTS] $FLAKY_NAMES" >> "$LOGFILE"
          EXIT_CODE=0
          return 0
        fi
      fi
    fi
    echo "[FAILURE_CLASS] test_failure" >> "$LOGFILE"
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

| Provider | Rerun command | Precision |
|----------|--------------|-----------|
| Maven | `mvn test -f $build_file -Dtest=$class#method` | Surefire `-Dtest` accepts `Class#method` format; no `-pl` needed — Surefire filters to named tests across all modules |
| npm | `npx jest --testNamePattern "$escaped_pattern"` | Regex-escape test names (parentheses, brackets, etc.) before joining with `\|` |
| Gradle | `gradle test --tests "Class.method" --tests "Class2.method2"` | One `--tests` flag per test — Gradle does not accept multiple tests in a single flag |
| Rust | `cargo test --exact test_name1 test_name2` | `--exact` prevents substring matching (`test_conn` matching `test_conn_timeout`) |
| dotnet | `dotnet test --filter "FullyQualifiedName=Test1\|FullyQualifiedName=Test2"` | `=` for exact match, not `~` (contains) which matches unrelated tests |

For Maven, test identifiers from parse_stats are
`com.example.FooTest.testBar` — the rerun command converts to
Surefire format `com.example.FooTest#testBar`. Surefire's `-Dtest`
flag handles cross-module filtering — no `-pl` is needed because
only the named tests execute regardless of how many modules are in
the reactor.

For npm, test names are human-readable descriptions (e.g. "should
handle (edge cases)"). The provider must regex-escape metacharacters
before constructing `--testNamePattern`.

### Configuration

```yaml
# overunity.yaml
build:
  flaky-detection: true  # default: false
```

Config propagation chain (all required):

1. **`read-config.py`** — `resolve_config()` adds
   `'flaky-detection': str(build.get('flaky-detection', False))` to
   the output dict (under `build:`, alongside `provider`, `java-version`)
2. **`reactor.yml` read-config job** — outputs `flaky-detection` so it
   flows into `config_json` for downstream jobs
3. **`build-level.yml` Build step env block** — adds
   `OVERUNITY_FLAKY_DETECTION: ${{ steps.config.outputs.flaky-detection }}`
4. **`build-level.sh`** — `OVERUNITY_FLAKY_DETECTION` is inherited by
   `run-with-progress.sh` from the shell environment (no explicit export
   needed — it's set in the GitHub Actions env block)

**Surefire interaction:** Consumers using Surefire's
`rerunFailingTestsCount` should disable it when enabling
`flaky-detection` to avoid redundant retries (Surefire retries N times,
then overunity retries once more). Document this in
`docs/configuration.md`.

### Telemetry

When a flaky rerun succeeds, all markers are appended to `$LOGFILE`
(consistent with every other failure class path):

```
[FAILURE_CLASS] flaky_test
[FLAKY_TESTS] com.example.FooTest.testBar,com.example.BazTest.testQux
[HEAL_EVENT] {"error_class":"flaky_test","remedy":"rerun_failed_tests","outcome":"success","tests":["com.example.FooTest.testBar"]}
```

The `[HEAL_EVENT]` integrates with the existing healing telemetry
pipeline (`emit_heal_attempt()`, `update-progress.sh`, storage
backend), satisfying issue #18 requirement 4 ("record the test name in
healing telemetry").

**Consumers that must be updated:**

- **`update-progress.sh`** — parse `[FLAKY_TESTS]` marker, add
  `flaky_test` to the OTel semantic conventions map as
  `task.run.result: 'success'` (not `'failure'`), add `flaky_test` to
  the `task.type` classification check
- **`assemble-storage-payload.py`** — when `failure_class` is
  `flaky_test`, set `tests_failed=0` and `tests_flaky=N` in the
  storage payload (from the rerun's parse_stats output, not the
  original failure's)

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
  detection (see §Insertion point for pseudocode)
- New helper `extract_failed_tests()`: calls `provider_parse_stats`,
  writes failed test names to file
- Telemetry: `[FAILURE_CLASS] flaky_test`, `[FLAKY_TESTS] ...`,
  `[HEAL_EVENT] ...` appended to `$LOGFILE`
- Temp file cleanup in `cleanup` trap: remove
  `/tmp/failed-tests-$PHASE.txt` and `/tmp/rerun-$PHASE.log`

### `scripts/build-level.sh`

- Export `OVERUNITY_REPO="$repo"` and `OVERUNITY_BUILD_FILE="$BF"`
  before calling `run-with-progress.sh` in the per-repo loop

### `scripts/read-config.py`

- Add `flaky-detection` config key under `build:` (boolean, default
  false)
- Output as `flaky-detection` in job outputs

### `.github/workflows/build-level.yml`

- Add `OVERUNITY_FLAKY_DETECTION: ${{ steps.config.outputs.flaky-detection }}`
  to the Build step's `env:` block

### `scripts/update-progress.sh`

- Parse `[FLAKY_TESTS]` marker from logfile
- Add `flaky_test` to OTel semantic conventions map:
  `'flaky_test': 'success'`
- Update `task.type` classification to match `flaky_test`

### `scripts/assemble-storage-payload.py`

- When `failure_class` is `flaky_test`, set `tests_failed=0` and
  populate `tests_flaky` count from the flaky test names

### `scripts/providers/INTERFACE.md`

- Document `provider_rerun_failed_tests_cmd` as optional function
- Specify contract: reads test names from file, returns command string
- Note precision requirements per provider (regex escaping, exact
  matching, multi-flag syntax)

### `scripts/providers/maven/provider.sh`

- Add `provider_rerun_failed_tests_cmd(repo, build_file, failed_tests_file)`
- Convert `com.example.FooTest.testBar` → Surefire format
  `com.example.FooTest#testBar`
- Command: `mvn test -f $build_file -Dtest=$tests $BUILD_FLAGS`

### `scripts/providers/npm/provider.sh`

- Add `provider_rerun_failed_tests_cmd`
- Regex-escape test name metacharacters before constructing pattern
- Command: `npx jest --testNamePattern "$escaped_pattern"`

### `scripts/providers/gradle/provider.sh`

- Add `provider_rerun_failed_tests_cmd`
- One `--tests` flag per test
- Command: `gradle test --tests "Class1.method1" --tests "Class2.method2"`

### `scripts/providers/rust/provider.sh`

- Add `provider_rerun_failed_tests_cmd`
- Use `--exact` for precise matching
- Command: `cargo test --exact $test_names`

### `scripts/providers/dotnet/provider.sh`

- Add `provider_rerun_failed_tests_cmd`
- Use `=` (exact) not `~` (contains) operator
- Command: `dotnet test --filter "FullyQualifiedName=Test1|..."`

### `docs/configuration.md`

- Document `flaky-detection` config key
- Note Surefire `rerunFailingTestsCount` interaction — recommend
  disabling native rerun when enabling overunity flaky detection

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
  `[FLAKY_TESTS]` telemetry. Separate issue. The `[FLAKY_TESTS]`
  marker and `[HEAL_EVENT]` data are written to the log and consumed
  by `update-progress.sh` / storage in this spec; the dashboard UI
  for cross-build correlation is #26's scope.
- **Multi-attempt reruns** — single rerun is sufficient. A test that
  fails twice is broken.
- **Provider-native rerun mechanisms** (Surefire rerunFailingTestsCount)
  — the orchestration-level rerun replaces these for consistency.
  Consumers should disable native rerun when enabling `flaky-detection`
  (documented in `docs/configuration.md`).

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
