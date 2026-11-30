#!/usr/bin/env bash
# Turso storage backend — curls the shared Turso Worker.
#
# Required env:
#   OVERUNITY_STORAGE_URL   — Worker URL (e.g. https://storage.myorg.workers.dev)
#   OVERUNITY_STORAGE_TOKEN — write auth token

storage_flush() {
  local body="$1"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X POST "${url}/storage/flush" \
    -H "Authorization: Bearer ${OVERUNITY_STORAGE_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile" > /dev/null || true
  rm -f "$tmpfile"
}

storage_query_builds() {
  local since="$1" limit="${2:-50}"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/storage/builds?since=${since}&limit=${limit}" 2>/dev/null || echo '[]'
}

storage_query_flaky_tests() {
  local window_days="$1"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/storage/flaky-tests?window_days=${window_days}" 2>/dev/null || echo '[]'
}

storage_query_heal_stats() {
  local window_days="$1"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/storage/heal-stats?window_days=${window_days}" 2>/dev/null || echo '[]'
}
