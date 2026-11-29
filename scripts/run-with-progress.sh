#!/bin/bash
# Run a build command with dashboard updates and self-healing.
#
# Usage:
#   run-with-progress.sh <phase-name> <build-command...>             Sequential
#   run-with-progress.sh --parallel <phase-name> <build-command...>  Parallel-safe
#
# ══════════════════════════════════════════════════════════════════════
# SELF-HEALING REGISTRY
# ══════════════════════════════════════════════════════════════════════
#
# Philosophy: only compilation errors and test failures are real.
# Everything else is infrastructure — diagnose it, fix it, retry.
#
# The build FIRST checks for code failures (compilation, tests).
# If found → fail immediately, human must fix.
# If NOT found → it's infrastructure. Diagnose the class, repair
# surgically (delete only what's broken), retry once.
#
# To add a new self-healing rule:
#   1. Add a grep pattern to the infrastructure section in run_with_healing()
#   2. Add the targeted repair (delete only what's broken)
#   3. Document it here with the same format
#   4. If it's a code failure that should NOT retry, add it to the
#      code-failure detection block instead
#
# ── Corrupt JARs ──────────────────────────────────────────────────
#   Cause:   Artifact transfer between GitHub Actions jobs truncates
#            the JAR (upload-artifact/download-artifact race, or
#            network interruption during Maven download).
#   Detect:  Maven output contains:
#              "Unexpected end of ZLIB input stream"
#              "invalid LOC header"
#              "zip END header not found"
#              "error reading /path/to/file.jar"
#   Repair:  Delete the specific corrupt JAR file from ~/.m2/repository.
#   Retry:   Maven re-downloads the clean copy from the warm cache
#            or remote repository.
#
# ── CDN Resolution Failures ───────────────────────────────────────
#   Cause:   Maven Central CDN returns 404/503 for artifacts that
#            exist. Maven caches the failure in .lastUpdated marker
#            files and won't retry until the update interval elapses.
#   Detect:  Maven output contains:
#              "Could not find artifact"
#              "could not be resolved"
#              "Plugin not found in any plugin repository"
#   Repair:  Delete all .lastUpdated files from ~/.m2/repository.
#            This clears the "don't retry" markers.
#   Retry:   Maven re-checks all repositories. With -U in MVN_COMMON,
#            SNAPSHOT metadata is also refreshed.
#
# ── Corrupt Jandex Indexes ────────────────────────────────────────
#   Cause:   Parallel Maven builds (-T 1C) can write partial Jandex
#            index files. Quarkus reads the truncated index and fails.
#   Detect:  Maven output contains:
#              "Corrupt Jandex"
#              "IllegalArgumentException" near "jandex"
#   Repair:  Delete all jandex.idx files from the artifact cache.
#   Retry:   Maven regenerates the index during the next build.
#
# ── Network / Runner Failures ─────────────────────────────────────
#   Cause:   GitHub Actions runner loses network, DNS fails, or the
#            runner is preempted mid-build.
#   Detect:  Maven output contains:
#              "Connection reset" / "Connection refused"
#              "UnknownHostException" / "SocketTimeoutException"
#              "NoRouteToHostException" / "EOFException"
#   Repair:  Clear .lastUpdated markers (same as CDN failures).
#   Retry:   Network is usually back within seconds on a new attempt.
#
# ── Out of Memory ─────────────────────────────────────────────────
#   Cause:   Large reactor builds exhaust JVM heap or system memory.
#   Detect:  Maven output contains:
#              "OutOfMemoryError" / "GC overhead limit"
#              "Java heap space" / "Cannot allocate memory"
#   Repair:  Delete target/ dirs to free disk (which relieves swap).
#   Retry:   Second attempt has more free memory from cleanup.
#
# ── Disk Space ────────────────────────────────────────────────────
#   Cause:   Artifact cache + build output fills the runner disk.
#   Detect:  Maven output contains:
#              "No space left on device" / "Disk quota exceeded"
#   Repair:  Delete target/ dirs and temp provisioning files.
#   Retry:   Freed space allows the build to continue.
#
# ── Lock Contention ───────────────────────────────────────────────
#   Cause:   Parallel builds or stale processes leave lock files.
#   Detect:  Maven output contains:
#              "OverlappingFileLockException"
#              "Could not acquire lock"
#              "locked by another process"
#   Repair:  Delete .lock files from ~/.m2/repository.
#   Retry:   Clean locks allow normal file access.
#
# ── TLS / Certificate ────────────────────────────────────────────
#   Cause:   Expired or unreachable certificate authority, or runner
#            has stale CA bundle.
#   Detect:  "PKIX path", "SSLHandshakeException", "certificate"
#            errors in build output.
#   Repair:  Clear cached SSL sessions (keytool if available).
#   Retry:   Fresh TLS handshake usually succeeds.
#
# ── Rate Limiting ─────────────────────────────────────────────────
#   Cause:   Maven Central, npm registry, or other dependency source
#            returns HTTP 429.
#   Detect:  "429", "Too Many Requests", "rate limit" in output.
#   Repair:  Clear .lastUpdated markers so Maven retries.
#   Retry:   Second attempt after repair delay usually succeeds.
#
# ── GitHub API Throttling ─────────────────────────────────────────
#   Cause:   Too many GitHub API calls from the workflow or actions.
#   Detect:  "API rate limit exceeded" in output.
#   Repair:  None — just retry after the rate limit window.
#   Retry:   Usually succeeds on the next attempt.
#
# ── Docker / Container ───────────────────────────────────────────
#   Cause:   Docker daemon issues, stale containers, image pull
#            failures on the runner.
#   Detect:  "docker: Error", "OCI runtime", "container" errors.
#   Repair:  Prune stopped containers and dangling images.
#   Retry:   Clean Docker state usually resolves.
#
# ── Runner Preemption ─────────────────────────────────────────────
#   Cause:   GitHub Actions runner receives a shutdown signal mid-build.
#   Detect:  "The runner has received a shutdown signal" in output.
#   Repair:  None — GitHub re-queues the job automatically.
#   Note:    Detected and logged for telemetry; no retry attempted.
#
# ── Git Corruption ────────────────────────────────────────────────
#   Cause:   Partial checkout, interrupted clone, or corrupted pack
#            files on the runner.
#   Detect:  "fatal: bad object", "index file corrupt", "broken link"
#            in git output.
#   Repair:  Delete .git/index, re-run git checkout.
#   Retry:   Fresh checkout resolves corruption.
#
# ══════════════════════════════════════════════════════════════════════

set -euo pipefail

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE_PATH="${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}"
ARTIFACT_GROUP="${OVERUNITY_ARTIFACT_GROUP:-}"

MODE="phase"
if [ "${1:-}" = "--parallel" ]; then
  MODE="phase-file"
  shift
fi

PHASE="$1"
shift
LOGFILE="/tmp/phase-$(echo "$PHASE" | tr ' :+/()' '------').log"

# Ensure final update fires even if the script crashes
cleanup() {
  local code=$?
  if [ "$code" -ne 0 ] && [ -z "${FINAL_SENT:-}" ]; then
    bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" failure "$LOGFILE" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
  fi
}
trap cleanup EXIT

# Signal start (won't overwrite existing started timestamp)
PHASE_START=$(date +%s)
bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" in_progress 2>&1 || echo "::warning::Dashboard update failed for $PHASE"

# Run command with self-healing.
#
# Logic: if the build fails, classify the failure.
#   CODE FAILURE (compilation/test) → fail immediately, human must fix
#   INFRASTRUCTURE FAILURE (everything else) → diagnose, repair, retry
#
run_with_healing() {
  "$@" 2>&1 | tee "$LOGFILE"
  EXIT_CODE=${PIPESTATUS[0]}
  [ "$EXIT_CODE" -eq 0 ] && return 0

  # ── Corrupt JARs masquerading as compilation errors ───────────────
  # ZipException in a dependency JAR causes "cannot access" compilation
  # errors. Check for this BEFORE the code-failure classification so
  # corrupt JARs are treated as infrastructure, not code failures.
  if grep -qE "ZipException|zip END header not found|invalid LOC header" "$LOGFILE" 2>/dev/null; then
    echo "::warning::[$PHASE] Corrupt JAR detected — treating as infrastructure failure"
  else
    # ── Code failures — these are real, don't retry ──────────────────
    CODE_FAILURE_PATTERN="${PROVIDER_CODE_FAILURE_PATTERNS:-COMPILATION ERROR}"
    if grep -qE "$CODE_FAILURE_PATTERN" "$LOGFILE" 2>/dev/null &&
       grep -qE "cannot find symbol|does not exist|is not abstract|cannot access|incompatible types" "$LOGFILE" 2>/dev/null; then
      echo "::error::[$PHASE] Compilation failure — code fix required"
      echo "[FAILURE_CLASS] code_failure" >> "$LOGFILE"
      return $EXIT_CODE
    fi
  fi
  TEST_FAILURE_PATTERN="${PROVIDER_TEST_FAILURE_PATTERNS:-Tests run:.*Failures: [1-9]|Tests run:.*Errors: [1-9]}"
  if grep -qE "$TEST_FAILURE_PATTERN" "$LOGFILE" 2>/dev/null; then
    echo "::error::[$PHASE] Test failure — code fix required"
    echo "[FAILURE_CLASS] test_failure" >> "$LOGFILE"
    return $EXIT_CODE
  fi

  # ── Stale cache in test-only mode ─────────────────────────────────
  if [ "${TEST_ONLY:-}" = "true" ]; then
    if grep -qE "ZipException|zip END header not found|ClassNotFoundException|NoClassDefFoundError" "$LOGFILE" 2>/dev/null; then
      echo "::error::[$PHASE] Corrupt or missing artifact in test-only mode — cache may be stale. Run a compile build."
      echo "[FAILURE_CLASS] stale_cache" >> "$LOGFILE"
      return $EXIT_CODE
    fi
  fi

  # ── Timeout detection ────────────────────────────────────────────
  if grep -qE "TimeoutException|timed out|Build timed out|deadline exceeded" "$LOGFILE" 2>/dev/null; then
    echo "::error::[$PHASE] Build timed out"
    echo "[FAILURE_CLASS] timeout" >> "$LOGFILE"
    return $EXIT_CODE
  fi

  # ── Infrastructure failures — diagnose, repair, retry ────────────
  echo "::warning::[$PHASE] Infrastructure failure detected — diagnosing"
  HEAL_CLASSES=""

  # Corrupt JARs (truncated artifact transfer)
  if grep -qE "Unexpected end of ZLIB|error reading.*\.jar|invalid LOC header|zip END header not found" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}corrupt_jar,"
    echo "  → Corrupt JAR — purging damaged artifacts"
    grep -oE '/[^ ]*\.jar' "$LOGFILE" | sort -u | while read -r jar; do
      [ -f "$jar" ] && echo "    rm $jar" && rm -f "$jar"
    done
  fi

  # Cached resolution failures (CDN flakiness)
  if grep -qE "Could not find artifact|could not be resolved|Plugin not found|Non-resolvable" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}cdn_resolution,"
    echo "  → Resolution failure — clearing .lastUpdated markers"
    find "$CACHE_PATH" -name "*.lastUpdated" -delete 2>/dev/null || true
  fi

  # Maven/Quarkus specific — harmless no-op for non-Maven builds (grep won't match)
  if grep -qE "Corrupt Jandex|IllegalArgumentException.*jandex" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}corrupt_jandex,"
    echo "  → Corrupt Jandex index — purging"
    if [ -n "$ARTIFACT_GROUP" ]; then
      find "$CACHE_PATH/$ARTIFACT_GROUP" -name "jandex.idx" -delete 2>/dev/null || true
    else
      find "$CACHE_PATH" -name "jandex.idx" -delete 2>/dev/null || true
    fi
  fi

  # Network / runner failures
  if grep -qE "Connection reset|Connection refused|UnknownHostException|SocketTimeoutException|NoRouteToHostException|EOFException.*HTTP" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}network,"
    echo "  → Network failure — clearing cached connection errors"
    find "$CACHE_PATH" -name "*.lastUpdated" -delete 2>/dev/null || true
  fi

  # Out of memory
  if grep -qE "OutOfMemoryError|GC overhead limit|Java heap space|Cannot allocate memory" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}oom,"
    echo "  → OOM — clearing target dirs to free disk, retrying with more memory"
    find . -maxdepth 3 -name target -type d -exec rm -rf {} + 2>/dev/null || true
  fi

  # Disk space
  if grep -qE "No space left on device|Disk quota exceeded" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}disk_full,"
    echo "  → Disk full — purging target dirs and temp files"
    find . -maxdepth 3 -name target -type d -exec rm -rf {} + 2>/dev/null || true
    rm -rf /tmp/.provisioning-* 2>/dev/null || true
  fi

  # Stale lock files
  if grep -qE "OverlappingFileLockException|Could not acquire lock|locked by another process" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}lock_contention,"
    echo "  → Lock contention — clearing lock files"
    find "$CACHE_PATH" -name "*.lock" -delete 2>/dev/null || true
  fi

  # TLS / certificate failures
  if grep -qE "PKIX path|SSLHandshakeException|SSLException|certificate verify failed|unable to find valid certification" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}tls_certificate,"
    echo "  → TLS/certificate failure — clearing cached SSL state"
    find "$CACHE_PATH" -name "*.lastUpdated" -delete 2>/dev/null || true
  fi

  # Rate limiting (HTTP 429)
  if grep -qE "status code: 429|Too Many Requests|rate limit exceeded" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}rate_limited,"
    echo "  → Rate limited — clearing resolution markers, retrying"
    find "$CACHE_PATH" -name "*.lastUpdated" -delete 2>/dev/null || true
  fi

  # GitHub API throttling
  if grep -qE "API rate limit exceeded|GraphQL rate limit" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}github_api_throttle,"
    echo "  → GitHub API throttled — retrying"
  fi

  # Docker / container failures
  if grep -qE "docker: Error|OCI runtime|Cannot connect to the Docker daemon|error pulling image" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}docker_failure,"
    echo "  → Docker failure — pruning containers and images"
    docker container prune -f 2>/dev/null || true
    docker image prune -f 2>/dev/null || true
  fi

  # Runner preemption (detect only — GitHub re-queues automatically)
  if grep -qE "The runner has received a shutdown signal|Runner is shutting down" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}runner_preemption,"
    echo "  → Runner preempted — will be re-queued by GitHub"
  fi

  # Git corruption
  if grep -qE "fatal: bad object|index file corrupt|broken link from|unable to read tree" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}git_corruption,"
    echo "  → Git corruption — resetting index"
    rm -f .git/index 2>/dev/null || true
    git checkout -- . 2>/dev/null || true
  fi

  HEAL_CLASSES="${HEAL_CLASSES%,}"

  if [ -z "$HEAL_CLASSES" ]; then
    echo "::warning::[$PHASE] No infrastructure pattern matched — unknown failure"
    echo "[FAILURE_CLASS] unknown" >> "$LOGFILE"
    echo "[HEAL] phase=$PHASE classes=none" >> "$LOGFILE"
    return $EXIT_CODE
  fi

  echo "[HEAL] phase=$PHASE classes=$HEAL_CLASSES" >> "$LOGFILE"
  echo "::notice::[$PHASE] Repair complete (healed: $HEAL_CLASSES) — retrying build"
  "$@" 2>&1 | tee "$LOGFILE"
  EXIT_CODE=${PIPESTATUS[0]}

  if [ "$EXIT_CODE" -eq 0 ]; then
    echo "[FAILURE_CLASS] infra_healed" >> "$LOGFILE"
    echo "[HEAL_RESULT] success classes=$HEAL_CLASSES" >> "$LOGFILE"
  else
    echo "[FAILURE_CLASS] infra_failure" >> "$LOGFILE"
    echo "[HEAL_RESULT] failure classes=$HEAL_CLASSES" >> "$LOGFILE"
  fi

  return $EXIT_CODE
}

# Announce build mode — visible in GitHub Actions step output so observers
# can tell at a glance whether this phase is running tests, compiling only,
# or doing a dry run. Without this, you have to dig into MVN_COMMON flags.
if [ "${DRY_RUN:-}" = "true" ]; then
  DISPLAY_MODE="dry-run"
elif [ "${TEST_ONLY:-}" = "true" ]; then
  DISPLAY_MODE="test-only"
elif echo "${MVN_COMMON:-} $*" | grep -q "DskipTests"; then
  DISPLAY_MODE="compile-only"
else
  DISPLAY_MODE="compile+test"
fi
echo "::notice::[$PHASE] mode=$DISPLAY_MODE"

# Dry run — skip build entirely, just validate pipeline structure
if [ "$DISPLAY_MODE" = "dry-run" ]; then
  echo "dry run: $PHASE — skipped" | tee "$LOGFILE"
  FINAL_SENT=1
  bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" success "$LOGFILE" 2>&1 || true
  exit 0
fi

# Pre-flight: verify required artifacts from prior levels
# SKIP_VERIFY=true for L0 (prepare) — no upstream artifacts to verify
if [ "${SKIP_VERIFY:-}" != "true" ] && [ -f "$SCRIPTS_DIR/verify-artifacts.sh" ] && [ -d "$PHASE" ]; then
  bash "$SCRIPTS_DIR/verify-artifacts.sh" "$PHASE" 2>&1 | tail -5
fi

# Pre-flight cache validation — catch corrupt artifacts before the build hits them
if [ -f "$SCRIPTS_DIR/validate-cache.sh" ]; then
  bash "$SCRIPTS_DIR/validate-cache.sh" --heal 2>&1 | tail -3
fi

set +e
run_with_healing "$@"
set -e

# Count lines of code per file type (repo dir = phase name)
# Must not fail the build — wrapped in set +e
set +e
if [ -d "$PHASE" ]; then
  _loc_count() { find "$@" 2>/dev/null | xargs wc -l 2>/dev/null | tail -1 | awk '{print $1+0}'; }
  JAVA_SRC=$(_loc_count "$PHASE" -name "*.java" -not -path "*/test/*" -not -path "*/target/*")
  JAVA_TEST=$(_loc_count "$PHASE" -name "*.java" -path "*/test/*" -not -path "*/target/*")
  YAML_LOC=$(_loc_count "$PHASE" \( -name "*.yaml" -o -name "*.yml" \) -not -path "*/target/*")
  JSON_LOC=$(_loc_count "$PHASE" -name "*.json" -not -path "*/target/*" -not -path "*/node_modules/*" -not -path "*/.yarn/*")
  TS_LOC=$(_loc_count "$PHASE" \( -name "*.ts" -o -name "*.tsx" \) -not -path "*/target/*" -not -path "*/node_modules/*" -not -path "*/.yarn/*" -not -path "*/dist/*")
  XML_LOC=$(_loc_count "$PHASE" -name "pom.xml")
  echo "[LOC] java_src=${JAVA_SRC:-0} java_test=${JAVA_TEST:-0} yaml=${YAML_LOC:-0} json=${JSON_LOC:-0} ts=${TS_LOC:-0} xml=${XML_LOC:-0}" >> "$LOGFILE"
fi
set -e

# Final update with stats
PHASE_ELAPSED=$(( $(date +%s) - PHASE_START ))
echo "[TIMING] phase=$PHASE elapsed=${PHASE_ELAPSED}s" >> "$LOGFILE"
if [ "$DISPLAY_MODE" = "compile+test" ]; then
  echo "[TIMING_BREAKDOWN] build_time=$PHASE_ELAPSED test_time=0" >> "$LOGFILE"
elif [ "$DISPLAY_MODE" = "compile-only" ]; then
  echo "[TIMING_BREAKDOWN] build_time=$PHASE_ELAPSED test_time=0" >> "$LOGFILE"
elif [ "$DISPLAY_MODE" = "test-only" ]; then
  echo "[TIMING_BREAKDOWN] build_time=0 test_time=$PHASE_ELAPSED" >> "$LOGFILE"
fi
echo "::notice::[$PHASE] completed in ${PHASE_ELAPSED}s (exit=$EXIT_CODE)"
FINAL_SENT=1
if [ "$EXIT_CODE" -eq 0 ]; then
  bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" success "$LOGFILE" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
else
  bash "$SCRIPTS_DIR/update-progress.sh" "$MODE" "$PHASE" failure "$LOGFILE" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
fi

exit $EXIT_CODE
