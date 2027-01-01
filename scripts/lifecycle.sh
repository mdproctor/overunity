#!/usr/bin/env bash
# Lifecycle event bus for build phases.
#
# Events are emitted at build boundaries. Callbacks in lifecycle-callbacks.sh
# handle dashboard updates, telemetry, and progress reporting — keeping the
# build flow clean of observer-specific logic.
#
# Usage:
#   source "$SCRIPTS_PATH/lifecycle.sh"
#   lifecycle_emit "level_start" "$LEVEL" "$REPOS"
#   lifecycle_emit "level_end" "$LEVEL"

lifecycle_emit() {
  local event="$1"
  shift
  local callback_file="${SCRIPTS_PATH}/lifecycle-callbacks.sh"
  if [ -f "$callback_file" ]; then
    source "$callback_file"
    local fn="on_${event}"
    if declare -f "$fn" > /dev/null 2>&1; then
      "$fn" "$@" || true
    fi
  fi
}
