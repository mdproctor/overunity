#!/usr/bin/env bash
# Cloudflare KV events backend.
#
# Events are embedded in the `current` KV key by the Worker on phase
# merges and init/finalize writes. This backend queries the Worker's
# /events endpoint, which reads from current.events[].
#
# The dashboard Worker (backends/dashboard/cloudflare/worker/) must be
# deployed for this backend to work. Events are capped at 50 per build.
#
# Required env:
#   CI_DASHBOARD_URL — Worker URL

events_emit() {
  # Events are embedded server-side by the Worker in current.events[].
  # Client-side emit is a no-op.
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
