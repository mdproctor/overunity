#!/usr/bin/env bash
# watch-events.sh — block until a matching CI event fires.
#
# Backend-agnostic: sources the configured events backend and calls
# events_query in a loop. Works with any backend that implements query.
#
# Usage:
#   bash scripts/watch-events.sh "build.*"                     # any build termination
#   bash scripts/watch-events.sh "phase.failure"               # any phase failure
#   bash scripts/watch-events.sh "phase.*:connectors"          # anything on connectors
#   bash scripts/watch-events.sh "build.success,build.failure" --poll=15
#
# Options:
#   --poll=N     Poll interval in seconds (default: 30)
#   --timeout=N  Max wait in seconds (default: 7200 = 2 hours)
#
# Output: JSON array of matching events (one line per event).
# Exit code: 0 = events found, 1 = timeout, 2 = error.

set -euo pipefail

FILTER="${1:?Usage: watch-events.sh FILTER [--poll=N] [--timeout=N]}"
POLL=30
TIMEOUT=7200

for arg in "${@:2}"; do
  case "$arg" in
    --poll=*) POLL="${arg#--poll=}" ;;
    --timeout=*) TIMEOUT="${arg#--timeout=}" ;;
  esac
done

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EVENTS_BACKEND="${OVERUNITY_EVENTS_BACKEND:-cloudflare-kv}"

# Source the events backend
BACKEND_SH="$SCRIPTS_DIR/backends/events/$EVENTS_BACKEND/backend.sh"
if [ ! -f "$BACKEND_SH" ]; then
  if [ -n "${CI_DASHBOARD_URL:-}" ]; then
    BACKEND_SH="$SCRIPTS_DIR/backends/events/cloudflare-kv/backend.sh"
  else
    echo "No events backend configured" >&2
    exit 2
  fi
fi
source "$BACKEND_SH"

SINCE=$(python3 -c "import time; print(int(time.time() * 1000))")
DEADLINE=$(($(date +%s) + TIMEOUT))

echo "Watching for: $FILTER (backend=$EVENTS_BACKEND, poll=${POLL}s, timeout=${TIMEOUT}s)" >&2

while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  RESPONSE=$(events_query "$SINCE" "$FILTER")
  COUNT=$(echo "$RESPONSE" | python3 -c "import json,sys; print(len(json.load(sys.stdin)))" 2>/dev/null || echo "0")

  if [ "$COUNT" -gt 0 ]; then
    echo "$RESPONSE" | python3 -c "
import json, sys
events = json.load(sys.stdin)
for e in events:
    print(json.dumps(e))
"
    exit 0
  fi

  sleep "$POLL"
done

echo "timeout after ${TIMEOUT}s waiting for: $FILTER" >&2
exit 1
