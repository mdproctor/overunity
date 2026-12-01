#!/usr/bin/env bash
# Upstash counter backend — curls the counter Worker.
#
# Required env:
#   OVERUNITY_COUNTER_URL   — Worker URL (e.g. https://counter.myorg.workers.dev)
#   OVERUNITY_COUNTER_TOKEN — write auth token

counter_record_build() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X POST "${url}/counter/build" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile" > /dev/null || true
  rm -f "$tmpfile"
}

counter_record_heal() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X POST "${url}/counter/heal" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile" > /dev/null || true
  rm -f "$tmpfile"
}

counter_record_tests() {
  local body="$1"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then return 0; fi
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X POST "${url}/counter/tests" \
    -H "Authorization: Bearer ${OVERUNITY_COUNTER_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile" > /dev/null || true
  rm -f "$tmpfile"
}

counter_query_sparkline() {
  local metric="$1" window="${2:-7}"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then echo '[]'; return; fi
  curl -sf "${url}/counter/sparkline?metric=${metric}&window=${window}" 2>/dev/null || echo '[]'
}

counter_query_rates() {
  local metric="$1" window="${2:-7}"
  local url="${OVERUNITY_COUNTER_URL:-}"
  if [ -z "$url" ]; then echo '{}'; return; fi
  curl -sf "${url}/counter/rates?metric=${metric}&window=${window}" 2>/dev/null || echo '{}'
}
