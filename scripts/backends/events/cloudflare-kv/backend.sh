#!/usr/bin/env bash
# Cloudflare KV events backend.
#
# Events are emitted by the dashboard Worker on state transitions (phase
# file writes and progress writes). This backend queries the Worker's
# /events endpoint. Emission happens server-side — the client calls
# events_emit as a no-op since the Worker handles it internally.
#
# The dashboard Worker (backends/dashboard/cloudflare/worker/) must be
# deployed for this backend to work. Events are stored in KV with a
# 24h TTL, capped at 500 entries.
#
# Required env:
#   CI_DASHBOARD_URL — Worker URL

events_emit() {
  # Events are emitted server-side by the Worker on PUT operations.
  # Client-side emit is a no-op — the event is already recorded
  # when update-progress.sh writes the phase file.
  :
}

events_query() {
  local since_ms="$1"
  local filter="$2"
  local url="${CI_DASHBOARD_URL:-}"
  if [ -z "$url" ]; then
    echo '[]'
    return
  fi
  curl -sf "${url}/events?since=${since_ms}&filter=${filter}" 2>/dev/null || echo '[]'
}
