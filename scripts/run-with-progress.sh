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
#   GENERIC (all providers): add to universal_healing_rules()
#   PROVIDER-SPECIFIC: add to provider_healing_rules() in the provider
#   See providers/INTERFACE.md for the provider_healing_rules contract.
#
#   Format: class<TAB>pattern<TAB>remedy<TAB>description
#   Empty pattern = class-reactive (contributes remedy when class activated)
#   Empty remedy = detect-only (no repair, just retry)
#
#   If it's a code failure that should NOT retry, add it to the
#   pre-classification block in run_with_healing() instead.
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
#   Repair:  Universal clear_resolution_cache calls provider_clear_resolution_cache.
#            Providers add class-reactive rules (e.g. Maven clears .lastUpdated).
#   Retry:   Provider re-checks all repositories.
#
# ── Corrupt Jandex Indexes (Maven/Quarkus) ────────────────────────
#   Handled by Maven's provider_healing_rules() — a provider-specific
#   detection + repair rule (corrupt_jandex class).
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

SAFE_PHASE_SLUG=""
extract_failed_tests() {
  local logfile="$1"
  local output_file="$2"
  local stats_json
  stats_json=$(provider_parse_stats "$logfile" 2>/dev/null || echo '{}')
  python3 -c "
import json, sys
try:
    stats = json.loads(sys.stdin.read())
    failed = [t['test_name'] for t in stats.get('test_results', []) if t.get('status') == 'failed']
    if failed:
        with open('$output_file', 'w') as f:
            f.write('\n'.join(failed) + '\n')
except Exception:
    pass
" <<< "$stats_json"
}

DEFER_RESULT=false
if [ "${1:-}" = "--defer-result" ]; then
  DEFER_RESULT=true
  shift
fi

PHASE="$1"
shift
SAFE_PHASE_SLUG="$(echo "$PHASE" | tr ' :+/()' '------')"
LOGFILE="/tmp/phase-${SAFE_PHASE_SLUG}.log"

# Ensure final update fires even if the script crashes
cleanup() {
  local code=$?
  rm -f "/tmp/failed-tests-${SAFE_PHASE_SLUG}.txt" "/tmp/rerun-${SAFE_PHASE_SLUG}.log"
  if [ "$code" -ne 0 ] && [ -z "${FINAL_SENT:-}" ]; then
    bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" failure "$LOGFILE" "${PHASE_START_ISO:-}" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
  fi
}
trap cleanup EXIT

PHASE_START=$(date +%s)
PHASE_START_ISO=$(date -u +%Y-%m-%dT%H:%M:%SZ)
# in_progress is inferred server-side by the Worker's inferInProgress()
# from the phase level field. No HTTP signal needed — saves 31 requests/build.

# ── Heal telemetry ─────────────────────────────────────────────────

emit_heal_attempt() {
  local outcome="$1" classes="$2" logfile="$3" phase="$4" run_id="$5"
  [ -z "$classes" ] && return
  local classes_json
  classes_json=$(echo "$classes" | sed 's/,/","/g')
  echo "[HEAL_ATTEMPT] {\"retry_outcome\":\"$outcome\",\"classes\":[\"$classes_json\"],\"phase\":\"$phase\",\"run_id\":\"$run_id\"}" >> "$logfile"
}

# ── Universal remedy functions ──────────────────────────────────────
# Each extracts its repair logic from the former if/grep blocks.
# Signature: remedy_fn logfile cache_path artifact_group

delete_corrupt_jars() {
  local logfile="$1"
  grep -oE '/[^ ]*\.jar' "$logfile" | sort -u | while read -r jar; do
    [ -f "$jar" ] && echo "    rm $jar" && rm -f "$jar"
  done
}

clear_resolution_cache() {
  local logfile="$1" cache_path="$2"
  if type -t provider_clear_resolution_cache >/dev/null 2>&1; then
    OVERUNITY_CACHE_PATH="$cache_path" provider_clear_resolution_cache
  fi
}

purge_target_dirs() {
  find . -maxdepth 3 -name target -type d -exec rm -rf {} + 2>/dev/null || true
}

purge_target_and_temp() {
  find . -maxdepth 3 -name target -type d -exec rm -rf {} + 2>/dev/null || true
  rm -rf /tmp/.provisioning-* 2>/dev/null || true
}

delete_lock_files() {
  local logfile="$1" cache_path="$2"
  find "$cache_path" -name "*.lock" -delete 2>/dev/null || true
}

clear_ssl_sessions() {
  if command -v keytool >/dev/null 2>&1; then
    keytool -delete -alias expired_cert 2>/dev/null || true
  fi
}

prune_docker() {
  docker container prune -f 2>/dev/null || true
  docker image prune -f 2>/dev/null || true
}

reset_git_index() {
  rm -f .git/index 2>/dev/null || true
  git checkout -- . 2>/dev/null || true
}

# ── Declarative healing rules ───────────────────────────────────────
# Format: class<TAB>pattern<TAB>remedy<TAB>description
# - pattern: extended grep pattern (empty = class-reactive rule)
# - remedy: shell function name (empty = detect-only, no repair)

universal_healing_rules() {
  printf 'corrupt_jar\tUnexpected end of ZLIB|error reading.*\\.jar|invalid LOC header|zip END header not found\tdelete_corrupt_jars\tPurge damaged JAR artifacts\n'
  printf 'cdn_resolution\tCould not find artifact|could not be resolved|Plugin not found|Non-resolvable\tclear_resolution_cache\tClear cached resolution failures\n'
  printf 'network\tConnection reset|Connection refused|UnknownHostException|SocketTimeoutException|NoRouteToHostException|EOFException.*HTTP\tclear_resolution_cache\tClear cached resolution failures\n'
  printf 'oom\tOutOfMemoryError|GC overhead limit|Java heap space|Cannot allocate memory\tpurge_target_dirs\tClear target dirs to free memory\n'
  printf 'disk_full\tNo space left on device|Disk quota exceeded\tpurge_target_and_temp\tPurge target dirs and temp files\n'
  printf 'lock_contention\tOverlappingFileLockException|Could not acquire lock|locked by another process\tdelete_lock_files\tDelete stale lock files\n'
  printf 'tls_certificate\tPKIX path|SSLHandshakeException|SSLException|certificate verify failed|unable to find valid certification\tclear_ssl_sessions\tClear cached SSL sessions\n'
  printf 'rate_limited\tstatus code: 429|Too Many Requests|rate limit exceeded\tclear_resolution_cache\tClear resolution cache on rate limit\n'
  printf 'github_api_throttle\tAPI rate limit exceeded|GraphQL rate limit\t\tDetect GitHub API throttle (no universal repair)\n'
  printf 'docker_failure\tdocker: Error|OCI runtime|Cannot connect to the Docker daemon|error pulling image\tprune_docker\tPrune containers and images\n'
  printf 'runner_preemption\tThe runner has received a shutdown signal|Runner is shutting down\t\tDetect runner preemption (no repair)\n'
  printf 'git_corruption\tfatal: bad object|index file corrupt|broken link from|unable to read tree\treset_git_index\tReset git index and checkout\n'
}

# ── Two-phase evaluation loop ──────────────────────────────────────
# Phase 1: match patterns, accumulate classes
# Phase 2: sweep all rules for class-reactive remedies, execute them
# Sets HEAL_CLASSES and HEAL_ELAPSED for the caller.

evaluate_healing_rules() {
  local logfile="$1" cache_path="$2" artifact_group="$3"
  local all_rules matched_classes=""

  local heal_start_ms
  heal_start_ms=$(date +%s000 2>/dev/null || echo 0)

  all_rules="$(universal_healing_rules)"
  if type -t provider_healing_rules >/dev/null 2>&1; then
    all_rules="$all_rules
$(provider_healing_rules)"
  fi

  # Phase 1: pattern matching (cut preserves empty fields between tabs)
  while read -r line; do
    [ -z "$line" ] && continue
    local cls pattern
    cls=$(printf '%s' "$line" | cut -f1)
    pattern=$(printf '%s' "$line" | cut -f2)
    [ -z "$cls" ] && continue
    [ -z "$pattern" ] && continue
    if grep -qE "$pattern" "$logfile" 2>/dev/null; then
      case ",$matched_classes," in
        *",$cls,"*) ;;
        *) matched_classes="${matched_classes:+$matched_classes,}$cls" ;;
      esac
    fi
  done <<< "$all_rules"

  # Phase 2: class-reactive remedy collection
  local remedies_to_run=""
  if [ -n "$matched_classes" ]; then
    local IFS_SAVE="$IFS"
    IFS=','
    for cls in $matched_classes; do
      while read -r line; do
        [ -z "$line" ] && continue
        local rule_cls remedy
        rule_cls=$(printf '%s' "$line" | cut -f1)
        remedy=$(printf '%s' "$line" | cut -f3)
        [ "$rule_cls" != "$cls" ] && continue
        [ -z "$remedy" ] && continue
        case ",$remedies_to_run," in
          *",$remedy,"*) ;;
          *) remedies_to_run="${remedies_to_run:+$remedies_to_run,}$remedy" ;;
        esac
      done <<< "$all_rules"
    done
    IFS="$IFS_SAVE"
  fi

  # Execute remedies
  if [ -n "$remedies_to_run" ]; then
    local IFS_SAVE="$IFS"
    IFS=','
    for remedy_fn in $remedies_to_run; do
      if type -t "$remedy_fn" >/dev/null 2>&1; then
        echo "  → Running $remedy_fn"
        "$remedy_fn" "$logfile" "$cache_path" "$artifact_group"
      else
        echo "::warning::Remedy function $remedy_fn not defined — skipping"
      fi
    done
    IFS="$IFS_SAVE"
  fi

  local heal_end_ms
  heal_end_ms=$(date +%s000 2>/dev/null || echo 0)

  # Export for caller
  HEAL_CLASSES="$matched_classes"
  HEAL_ELAPSED=$(( heal_end_ms - heal_start_ms ))
  HEAL_RULES="$all_rules"

  # Build telemetry to a temp file — the caller appends it after retry
  # (retry's tee truncates the logfile, so writing here would be lost)
  HEAL_EVENTS_FILE="${logfile}.events"
  rm -f "$HEAL_EVENTS_FILE" 2>/dev/null || true

  if [ -n "$matched_classes" ]; then
    local heal_logfile="${logfile}.heal"
    cp "$logfile" "$heal_logfile" 2>/dev/null || true

    local IFS_SAVE="$IFS"
    IFS=','
    for cls in $matched_classes; do
      local pattern="" remedy="" attempted=true
      while read -r line; do
        [ -z "$line" ] && continue
        local rule_cls rule_pattern rule_remedy
        rule_cls=$(printf '%s' "$line" | cut -f1)
        rule_pattern=$(printf '%s' "$line" | cut -f2)
        rule_remedy=$(printf '%s' "$line" | cut -f3)
        if [ "$rule_cls" = "$cls" ]; then
          [ -n "$rule_pattern" ] && [ -z "$pattern" ] && pattern="$rule_pattern"
          [ -n "$rule_remedy" ] && [ -z "$remedy" ] && remedy="$rule_remedy"
        fi
      done <<< "$all_rules"

      if [ -z "$remedy" ]; then
        attempted=false
        remedy="retry_only"
      fi

      local matched_text=""
      if [ -n "$pattern" ]; then
        matched_text=$(grep -oE "$pattern" "$heal_logfile" 2>/dev/null | head -1)
      fi
      local safe_text
      safe_text=$(echo "$matched_text" | sed 's/\\/\\\\/g; s/"/\\"/g')

      echo "[HEAL_EVENT] {\"error_class\":\"$cls\",\"detected\":true,\"pattern_matched\":\"$safe_text\",\"remedy\":\"$remedy\",\"remedy_attempted\":$attempted,\"detection_ms\":0,\"repair_ms\":$HEAL_ELAPSED,\"phase\":\"${PHASE:-unknown}\",\"run_id\":\"${GITHUB_RUN_ID:-0}\"}" >> "$HEAL_EVENTS_FILE"
    done
    IFS="$IFS_SAVE"

    rm -f "$heal_logfile" 2>/dev/null || true
  fi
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
    if [ "${OVERUNITY_FLAKY_DETECTION:-}" = "true" ] && type -t provider_rerun_failed_tests_cmd >/dev/null 2>&1; then
      FAILED_TESTS_FILE="/tmp/failed-tests-${SAFE_PHASE_SLUG}.txt"
      extract_failed_tests "$LOGFILE" "$FAILED_TESTS_FILE"
      if [ -s "$FAILED_TESTS_FILE" ]; then
        echo "::notice::[$PHASE] Flaky detection: rerunning $(wc -l < "$FAILED_TESTS_FILE" | tr -d ' ') failed test(s)"
        RERUN_CMD=$(provider_rerun_failed_tests_cmd "${OVERUNITY_REPO:-}" "${OVERUNITY_BUILD_FILE:-}" "$FAILED_TESTS_FILE")
        RERUN_LOG="/tmp/rerun-${SAFE_PHASE_SLUG}.log"
        eval "$RERUN_CMD" 2>&1 | tee "$RERUN_LOG"
        RERUN_EXIT=${PIPESTATUS[0]}
        if [ "$RERUN_EXIT" -eq 0 ]; then
          FLAKY_NAMES=$(paste -sd, "$FAILED_TESTS_FILE")
          echo "[FAILURE_CLASS] flaky_test" >> "$LOGFILE"
          echo "[FLAKY_TESTS] $FLAKY_NAMES" >> "$LOGFILE"
          FLAKY_ARRAY=$(python3 -c "import json,sys; print(json.dumps([l.strip() for l in open('$FAILED_TESTS_FILE') if l.strip()]))")
          echo "[HEAL_EVENT] {\"error_class\":\"flaky_test\",\"remedy\":\"rerun_failed_tests\",\"outcome\":\"success\",\"tests\":$FLAKY_ARRAY}" >> "$LOGFILE"
          echo "::notice::[$PHASE] Flaky tests detected — rerun passed ($FLAKY_NAMES)"
          EXIT_CODE=0
          return 0
        fi
        echo "::warning::[$PHASE] Flaky rerun also failed — marking as test_failure"
      fi
    fi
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

  evaluate_healing_rules "$LOGFILE" "$CACHE_PATH" "$ARTIFACT_GROUP"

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

  # Append HEAL_EVENT markers after retry (tee truncated the logfile)
  if [ -f "${HEAL_EVENTS_FILE:-}" ]; then
    cat "$HEAL_EVENTS_FILE" >> "$LOGFILE"
    rm -f "$HEAL_EVENTS_FILE"
  fi

  if [ "$EXIT_CODE" -eq 0 ]; then
    echo "[FAILURE_CLASS] infra_healed" >> "$LOGFILE"
    echo "[HEAL_RESULT] success classes=$HEAL_CLASSES" >> "$LOGFILE"
    emit_heal_attempt "success" "$HEAL_CLASSES" "$LOGFILE" "$PHASE" "${GITHUB_RUN_ID:-0}"
  else
    # Deterministic failure detection: if retry fails with identical error class,
    # the failure is structural (not transient). Flag it so dashboards and
    # auto-retry don't waste another cycle on the same root cause.
    RETRY_CLASSES=""
    if [ -n "$HEAL_RULES" ]; then
      while read -r line; do
        [ -z "$line" ] && continue
        local cls pattern
        cls=$(printf '%s' "$line" | cut -f1)
        pattern=$(printf '%s' "$line" | cut -f2)
        [ -z "$cls" ] || [ -z "$pattern" ] && continue
        if grep -qE "$pattern" "$LOGFILE" 2>/dev/null; then
          case ",$RETRY_CLASSES," in *",$cls,"*) ;; *) RETRY_CLASSES="${RETRY_CLASSES:+$RETRY_CLASSES,}$cls" ;; esac
        fi
      done <<< "$HEAL_RULES"
    fi
    if [ "$RETRY_CLASSES" = "$HEAL_CLASSES" ] && [ -n "$HEAL_CLASSES" ]; then
      echo "::error::[$PHASE] Deterministic failure — retry hit identical error ($HEAL_CLASSES). Not transient."
      echo "[HEAL_DETERMINISTIC] true classes=$HEAL_CLASSES" >> "$LOGFILE"
    fi
    echo "[FAILURE_CLASS] infra_failure" >> "$LOGFILE"
    echo "[HEAL_RESULT] failure classes=$HEAL_CLASSES" >> "$LOGFILE"
    emit_heal_attempt "failure" "$HEAL_CLASSES" "$LOGFILE" "$PHASE" "${GITHUB_RUN_ID:-0}"
    if [ "${OVERUNITY_HEAL_BUILD_WARNINGS:-false}" = "true" ] && [ -n "${OVERUNITY_STORAGE_URL:-}" ]; then
      heal_feedback_response=$(curl -sf --connect-timeout 3 --max-time 10 "${OVERUNITY_STORAGE_URL}/storage/heal-stats?window_days=${OVERUNITY_HEALTH_WINDOW:-7}&threshold=${OVERUNITY_HEAL_WARN_THRESHOLD:-0.7}&consec=${OVERUNITY_HEAL_CONSEC_FAILURES:-3}" 2>/dev/null || echo '[]')
      IFS_SAVE="$IFS"
      IFS=','
      for cls in $HEAL_CLASSES; do
        warning=$(echo "$heal_feedback_response" | python3 -c "import json,sys; cls=sys.argv[1]; data=json.load(sys.stdin)
for r in data:
  if r.get('error_class')==cls and r.get('warning'):
    print(r['warning'].get('suggestion','')); break" "$cls" 2>/dev/null)
        if [ -n "$warning" ]; then
          echo "::warning::[$PHASE] $cls healing effectiveness degraded — $warning"
        fi
      done
      IFS="$IFS_SAVE"
    fi
  fi

  return $EXIT_CODE
}

# Announce build mode — visible in GitHub Actions step output so observers
# can tell at a glance whether this phase is running tests, compiling only,
# or doing a dry run. Without this, you have to dig into build flags.
if [ "${DRY_RUN:-}" = "true" ]; then
  DISPLAY_MODE="dry-run"
elif [ "${OVERUNITY_TEST_ONLY:-}" = "true" ]; then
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
  JSON_LOC=$(_loc_count "$PHASE" -name "*.json" -not -name "package-lock.json" -not -path "*/target/*" -not -path "*/node_modules/*" -not -path "*/.yarn/*" -not -path "*/test-data/*" -not -path "*/testdata/*" -not -path "*/fixtures/*")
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
# Air-gap verification: scan log for HTTP downloads during build.
# OVERUNITY_AIRGAP (default: true) controls enforcement.
# true = fail on downloads, false = warn only.
if [ "$DISPLAY_MODE" != "dry-run" ] && [ "${OVERUNITY_TEST_ONLY:-}" != "true" ]; then
  DOWNLOAD_COUNT=$(grep -c "Downloading from" "$LOGFILE" 2>/dev/null || echo 0)
  if [ "$DOWNLOAD_COUNT" -gt 0 ]; then
    AIRGAP="${OVERUNITY_AIRGAP:-true}"
    if [ "$AIRGAP" = "true" ]; then
      echo "::error::[$PHASE] Air-gap violated: $DOWNLOAD_COUNT downloads detected. Warm cache is incomplete."
      grep "Downloading from" "$LOGFILE" 2>/dev/null | head -5
      echo "::error::[$PHASE] Fix: add missing deps to warm cache. Set airgap: false in overunity.yaml to downgrade to warning."
      EXIT_CODE=1
    else
      echo "::warning::[$PHASE] Air-gap: $DOWNLOAD_COUNT downloads detected (airgap: false — not enforced)"
    fi
  fi
fi
echo "::notice::[$PHASE] completed in ${PHASE_ELAPSED}s (exit=$EXIT_CODE)"

FINAL_SENT=1
if [ "$DEFER_RESULT" = "true" ]; then
  SAFE_PHASE="$(echo "$PHASE" | tr ' :+/()' '------' | tr '[:upper:]' '[:lower:]')"
  PHASE_STATUS="success"
  if [ "$EXIT_CODE" -ne 0 ]; then PHASE_STATUS="failure"; fi
  if [ "${TEST_ONLY:-}" = "true" ]; then
    FALLBACK="{\"name\":\"$PHASE\",\"test_status\":\"$PHASE_STATUS\"}"
  else
    FALLBACK="{\"name\":\"$PHASE\",\"status\":\"$PHASE_STATUS\"}"
  fi
  PHASE_DATA=$(bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" "$PHASE_STATUS" "$LOGFILE" "$PHASE_START_ISO" --dry-run 2>/dev/null || echo "$FALLBACK")
  echo "$PHASE_DATA" > "/tmp/phase-result-${SAFE_PHASE}.json"
else
  if [ "$EXIT_CODE" -eq 0 ]; then
    bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" success "$LOGFILE" "$PHASE_START_ISO" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
  else
    bash "$SCRIPTS_DIR/update-progress.sh" phase-update "$PHASE" failure "$LOGFILE" "$PHASE_START_ISO" 2>&1 || echo "::warning::Dashboard update failed for $PHASE"
  fi
fi

exit $EXIT_CODE
