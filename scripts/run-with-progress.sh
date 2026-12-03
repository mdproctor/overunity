#!/bin/bash
# Run a build command with dashboard updates and self-healing.
#
# Usage:
#   run-with-progress.sh <phase-name> <build-command...>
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
#   GENERIC (all providers): add to run_with_healing() in this file
#   PROVIDER-SPECIFIC: implement provider_heal() in the provider
#   See providers/INTERFACE.md for the provider_heal contract.
#
#   1. Add a grep pattern to the infrastructure section in run_with_healing()
#   2. Add the targeted repair (generic) or delegate to provider_heal()
#   3. Document it here with the same format
#   4. If it's a code failure that should NOT retry, add it to the
#      code-failure detection block instead
#
# ── Corrupt Archives ──────────────────────────────────────────────
#   Cause:   Artifact transfer between GitHub Actions jobs truncates
#            the archive (upload-artifact/download-artifact race, or
#            network interruption during dependency download).
#   Detect:  Build output contains:
#              "Unexpected end of ZLIB input stream"
#              "invalid LOC header"
#              "zip END header not found"
#              "error reading /path/to/file.jar"
#   Repair:  Delete the specific corrupt file from the cache.
#   Retry:   Provider re-downloads the clean copy.
#
# ── CDN Resolution Failures ───────────────────────────────────────
#   Cause:   Package registry CDN returns 404/503 for artifacts that
#            exist. The package manager caches the failure and won't
#            retry until its update interval elapses.
#   Detect:  Build output contains resolution failure messages.
#   Repair:  Delegated to provider_heal() — each provider clears its
#            own resolution cache (e.g. Maven .lastUpdated markers).
#   Retry:   Provider re-checks all repositories.
#
# ── Corrupt Jandex Indexes (Maven/Quarkus) ────────────────────────
#   Handled entirely by providers/maven/provider.sh:provider_heal().
#   See that file for detection patterns and repair logic.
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
#   Repair:  Delete .lock files from the provider cache directory.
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
CACHE_PATH="${OVERUNITY_CACHE_PATH:?cache-path not set — check provider config in overunity.yaml}"
ARTIFACT_GROUP="${OVERUNITY_ARTIFACT_GROUP:-}"

# Source provider for healing and pattern functions
if [ -n "${OVERUNITY_BUILD_PROVIDER:-}" ] && [ -f "$SCRIPTS_DIR/providers/$OVERUNITY_BUILD_PROVIDER/provider.sh" ]; then
  source "$SCRIPTS_DIR/providers/$OVERUNITY_BUILD_PROVIDER/provider.sh"
fi

DEFER_RESULT=false
if [ "${1:-}" = "--defer-result" ]; then
  DEFER_RESULT=true
  shift
fi

PHASE="$1"
shift
LOGFILE="/tmp/phase-$(echo "$PHASE" | tr ' :+/()' '------').log"

# Ensure final update fires even if the script crashes
cleanup() {
  local code=$?
  if [ -n "${DEBOUNCE_PID:-}" ]; then
    kill "$DEBOUNCE_PID" 2>/dev/null || true
    wait "$DEBOUNCE_PID" 2>/dev/null || true
  fi
  if [ "$code" -ne 0 ] && [ -z "${FINAL_SENT:-}" ]; then
    bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" failure "$LOGFILE" "${PHASE_START_ISO:-}" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
  fi
}
trap cleanup EXIT

PHASE_START=$(date +%s)
PHASE_START_ISO=$(date -u +%Y-%m-%dT%H:%M:%SZ)
DEBOUNCE_SECONDS="${OVERUNITY_PHASE_DEBOUNCE:-3}"

if [ "$DEBOUNCE_SECONDS" -gt 0 ] 2>/dev/null; then
  {
    sleep "$DEBOUNCE_SECONDS"
    bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" in_progress "" "$PHASE_START_ISO" 2>&1 || true
  } &
  DEBOUNCE_PID=$!
else
  bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" in_progress 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
  DEBOUNCE_PID=""
fi

# ── Heal telemetry helpers ──────────────────────────────────────────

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

heal_pattern() {
  case "$1" in
    corrupt_jar) grep -oE "Unexpected end of ZLIB|error reading.*\.jar|invalid LOC header|zip END header not found" "$2" 2>/dev/null | head -1 ;;
    cdn_resolution) grep -oE "Could not find artifact|could not be resolved|Plugin not found|Non-resolvable" "$2" 2>/dev/null | head -1 ;;
    network) grep -oE "Connection reset|Connection refused|UnknownHostException|SocketTimeoutException" "$2" 2>/dev/null | head -1 ;;
    oom) grep -oE "OutOfMemoryError|GC overhead limit|Java heap space|Cannot allocate memory" "$2" 2>/dev/null | head -1 ;;
    disk_full) grep -oE "No space left on device|Disk quota exceeded" "$2" 2>/dev/null | head -1 ;;
    lock_contention) grep -oE "OverlappingFileLockException|Could not acquire lock|locked by another process" "$2" 2>/dev/null | head -1 ;;
    tls_certificate) grep -oE "PKIX path|SSLHandshakeException|certificate verify failed" "$2" 2>/dev/null | head -1 ;;
    rate_limited) grep -oE "status code: 429|Too Many Requests|rate limit exceeded" "$2" 2>/dev/null | head -1 ;;
    github_api_throttle) grep -oE "API rate limit exceeded|GraphQL rate limit" "$2" 2>/dev/null | head -1 ;;
    docker_failure) grep -oE "docker: Error|OCI runtime|Cannot connect to the Docker daemon" "$2" 2>/dev/null | head -1 ;;
    runner_preemption) grep -oE "The runner has received a shutdown signal|Runner is shutting down" "$2" 2>/dev/null | head -1 ;;
    git_corruption) grep -oE "fatal: bad object|index file corrupt|broken link from" "$2" 2>/dev/null | head -1 ;;
    *) echo "provider" ;;
  esac
}

emit_heal_events() {
  local classes="$1" detect_ms="$2" repair_ms="$3" logfile="$4" phase="$5" run_id="$6" pattern_source="$7"
  local IFS=','
  for cls in $classes; do
    [ -z "$cls" ] && continue
    local pattern
    pattern=$(heal_pattern "$cls" "${pattern_source:-$logfile}")
    local remedy
    remedy=$(heal_remedy "$cls")
    local attempted=true
    if ! heal_has_repair "$cls"; then
      attempted=false
    fi
    local safe_pattern
    safe_pattern=$(echo "$pattern" | sed 's/\\/\\\\/g; s/"/\\"/g')
    echo "[HEAL_EVENT] {\"error_class\":\"$cls\",\"detected\":true,\"pattern_matched\":\"$safe_pattern\",\"remedy\":\"$remedy\",\"remedy_attempted\":$attempted,\"detection_ms\":$detect_ms,\"repair_ms\":$repair_ms,\"phase\":\"$phase\",\"run_id\":\"$run_id\"}" >> "$logfile"
  done
}

emit_heal_attempt() {
  local outcome="$1" classes="$2" logfile="$3" phase="$4" run_id="$5"
  [ -z "$classes" ] && return
  local classes_json
  classes_json=$(echo "$classes" | sed 's/,/","/g')
  echo "[HEAL_ATTEMPT] {\"retry_outcome\":\"$outcome\",\"classes\":[\"$classes_json\"],\"phase\":\"$phase\",\"run_id\":\"$run_id\"}" >> "$logfile"
}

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
    CODE_FAILURE_PATTERN="$(type -t provider_code_failure_patterns >/dev/null 2>&1 && provider_code_failure_patterns || echo 'COMPILATION ERROR')"
    if grep -qE "$CODE_FAILURE_PATTERN" "$LOGFILE" 2>/dev/null &&
       grep -qE "cannot find symbol|does not exist|is not abstract|cannot access|incompatible types" "$LOGFILE" 2>/dev/null; then
      echo "::error::[$PHASE] Compilation failure — code fix required"
      echo "[FAILURE_CLASS] code_failure" >> "$LOGFILE"
      return $EXIT_CODE
    fi
  fi
  TEST_FAILURE_PATTERN="$(type -t provider_test_failure_patterns >/dev/null 2>&1 && provider_test_failure_patterns || echo 'Tests run:.*Failures: [1-9]|Tests run:.*Errors: [1-9]')"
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
  HEAL_START_MS=$(date +%s%3N 2>/dev/null || echo 0)
  HEAL_LOGFILE="${LOGFILE}.heal"
  cp "$LOGFILE" "$HEAL_LOGFILE" 2>/dev/null || true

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
    echo "  → Resolution failure detected"
  fi

  # Network / runner failures
  if grep -qE "Connection reset|Connection refused|UnknownHostException|SocketTimeoutException|NoRouteToHostException|EOFException.*HTTP" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}network,"
    echo "  → Network failure detected"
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
    echo "  → Lock contention detected"
  fi

  # TLS / certificate failures
  if grep -qE "PKIX path|SSLHandshakeException|SSLException|certificate verify failed|unable to find valid certification" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}tls_certificate,"
    echo "  → TLS/certificate failure detected"
  fi

  # Rate limiting (HTTP 429)
  if grep -qE "status code: 429|Too Many Requests|rate limit exceeded" "$LOGFILE" 2>/dev/null; then
    HEAL_CLASSES="${HEAL_CLASSES}rate_limited,"
    echo "  → Rate limited — retrying"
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

  # Provider-specific healing (detection + repair)
  if type -t provider_heal >/dev/null 2>&1; then
    EXTRA=$(provider_heal "$HEAL_CLASSES" "$LOGFILE" "$CACHE_PATH" "$ARTIFACT_GROUP")
    if [ -n "$EXTRA" ]; then
      HEAL_CLASSES="${HEAL_CLASSES}${EXTRA},"
    fi
  fi

  HEAL_CLASSES="${HEAL_CLASSES%,}"
  HEAL_END_MS=$(date +%s%3N 2>/dev/null || echo 0)
  HEAL_ELAPSED=$(( HEAL_END_MS - HEAL_START_MS ))

  if [ -z "$HEAL_CLASSES" ]; then
    echo "::warning::[$PHASE] No infrastructure pattern matched — unknown failure"
    echo "[FAILURE_CLASS] unknown" >> "$LOGFILE"
    echo "[HEAL] phase=$PHASE classes=none" >> "$LOGFILE"
    rm -f "$HEAL_LOGFILE" 2>/dev/null || true
    return $EXIT_CODE
  fi

  echo "[HEAL] phase=$PHASE classes=$HEAL_CLASSES" >> "$LOGFILE"
  echo "::notice::[$PHASE] Repair complete (healed: $HEAL_CLASSES) — retrying build"
  "$@" 2>&1 | tee "$LOGFILE"
  EXIT_CODE=${PIPESTATUS[0]}

  emit_heal_events "$HEAL_CLASSES" "0" "$HEAL_ELAPSED" "$LOGFILE" "$PHASE" "${GITHUB_RUN_ID:-0}" "$HEAL_LOGFILE"
  rm -f "$HEAL_LOGFILE" 2>/dev/null || true
  if [ "$EXIT_CODE" -eq 0 ]; then
    echo "[FAILURE_CLASS] infra_healed" >> "$LOGFILE"
    echo "[HEAL_RESULT] success classes=$HEAL_CLASSES" >> "$LOGFILE"
    emit_heal_attempt "success" "$HEAL_CLASSES" "$LOGFILE" "$PHASE" "${GITHUB_RUN_ID:-0}"
  else
    echo "[FAILURE_CLASS] infra_failure" >> "$LOGFILE"
    echo "[HEAL_RESULT] failure classes=$HEAL_CLASSES" >> "$LOGFILE"
    emit_heal_attempt "failure" "$HEAL_CLASSES" "$LOGFILE" "$PHASE" "${GITHUB_RUN_ID:-0}"
  fi

  return $EXIT_CODE
}

# Announce build mode — visible in GitHub Actions step output so observers
# can tell at a glance whether this phase is running tests, compiling only,
# or doing a dry run. Without this, you have to dig into build flags.
if [ "${DRY_RUN:-}" = "true" ]; then
  DISPLAY_MODE="dry-run"
elif [ "${TEST_ONLY:-}" = "true" ]; then
  DISPLAY_MODE="test-only"
elif _SKIP_FLAG="$(type -t provider_skip_tests_flag >/dev/null 2>&1 && provider_skip_tests_flag || echo '-DskipTests')"; [ "${SKIP_TESTS:-}" = "true" ] || { [ -n "$_SKIP_FLAG" ] && echo "$*" | grep -qF "$_SKIP_FLAG"; }; then
  DISPLAY_MODE="compile-only"
else
  DISPLAY_MODE="compile+test"
fi
echo "::notice::[$PHASE] mode=$DISPLAY_MODE"

# Dry run — skip build entirely, just validate pipeline structure
if [ "$DISPLAY_MODE" = "dry-run" ]; then
  echo "dry run: $PHASE — skipped" | tee "$LOGFILE"
  if [ -n "${DEBOUNCE_PID:-}" ]; then
    kill "$DEBOUNCE_PID" 2>/dev/null || true
    wait "$DEBOUNCE_PID" 2>/dev/null || true
  fi
  FINAL_SENT=1
  bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" success "$LOGFILE" "$PHASE_START_ISO" 2>&1 || true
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
  BUILD_FILE_NAME="$(type -t provider_build_file >/dev/null 2>&1 && provider_build_file || echo '')"
  XML_LOC=$(_loc_count "$PHASE" -name "$BUILD_FILE_NAME")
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

if [ -n "${DEBOUNCE_PID:-}" ]; then
  if kill "$DEBOUNCE_PID" 2>/dev/null; then
    wait "$DEBOUNCE_PID" 2>/dev/null || true
  else
    wait "$DEBOUNCE_PID" 2>/dev/null || true
  fi
fi

FINAL_SENT=1
if [ "$DEFER_RESULT" = "true" ]; then
  SAFE_PHASE="$(echo "$PHASE" | tr ' :+/()' '------' | tr '[:upper:]' '[:lower:]')"
  PHASE_STATUS="success"
  if [ "$EXIT_CODE" -ne 0 ]; then PHASE_STATUS="failure"; fi
  PHASE_DATA=$(bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" "$PHASE_STATUS" "$LOGFILE" "$PHASE_START_ISO" --dry-run 2>/dev/null || echo "{\"name\":\"$PHASE\",\"status\":\"$PHASE_STATUS\"}")
  echo "$PHASE_DATA" > "/tmp/phase-result-${SAFE_PHASE}.json"
else
  if [ "$EXIT_CODE" -eq 0 ]; then
    bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" success "$LOGFILE" "$PHASE_START_ISO" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
  else
    bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" failure "$LOGFILE" "$PHASE_START_ISO" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
  fi
fi

exit $EXIT_CODE
