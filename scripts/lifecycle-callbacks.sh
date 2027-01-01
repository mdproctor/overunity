#!/usr/bin/env bash
# Lifecycle callbacks — dashboard progress reporting.
#
# Called by lifecycle_emit at build phase boundaries. All dashboard-specific
# logic lives here, keeping build-level.sh free of observer concerns.

on_level_start() {
  local level="$1"
  local repos="$2"
  local build_mode="${OVERUNITY_BUILD_MODE:-compile}"
  if [ "$build_mode" = "test" ] && [ "${BUILD_MODE:-}" != "dry" ]; then
    BATCH="["
    FIRST=true
    for repo in $repos; do
      if [ "$FIRST" = true ]; then FIRST=false; else BATCH="$BATCH,"; fi
      BATCH="$BATCH{\"name\":\"$repo\",\"test_status\":\"in_progress\",\"test_started\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"}"
    done
    BATCH="$BATCH]"
    bash "$SCRIPTS_PATH/update-progress.sh" phase-batch "$BATCH" 2>/dev/null || true
  fi
}

on_level_end() {
  local level="$1"
  local file_count=0
  BATCH="["
  FIRST=true
  for f in /tmp/phase-result-*.json; do
    [ -f "$f" ] || continue
    file_count=$((file_count + 1))
    if [ "$FIRST" = true ]; then FIRST=false; else BATCH="$BATCH,"; fi
    BATCH="$BATCH$(cat "$f")"
  done
  BATCH="$BATCH]"
  echo "::notice::[deferred] found $file_count phase result files, batch=${#BATCH} bytes"
  if [ "$BATCH" != "[]" ]; then
    if bash "$SCRIPTS_PATH/update-progress.sh" phase-batch "$BATCH"; then
      echo "::notice::[deferred] batch update sent"
      sleep 15
      if bash "$SCRIPTS_PATH/update-progress.sh" phase-batch "$BATCH"; then
        echo "::notice::[deferred] self-heal resend complete"
      else
        echo "::warning::[deferred] self-heal resend failed — data may be incomplete"
      fi
    else
      echo "::error::[deferred] batch dashboard update failed — phase data may be missing from the dashboard"
    fi
  else
    echo "::notice::[deferred] no deferred results to send"
  fi
}
