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
  local tmpfile http_code
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  http_code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "${url}/storage/flush" \
    -H "Authorization: Bearer ${OVERUNITY_STORAGE_TOKEN:-}" \
    -H "Content-Type: application/json" \
    -d @"$tmpfile")
  rm -f "$tmpfile"
  if [ "$http_code" = "200" ]; then
    echo "::notice::[storage] Turso flush succeeded" >&2
  else
    echo "::notice::[storage] Turso flush returned HTTP $http_code — DORA metrics will not reflect this build. Check OVERUNITY_STORAGE_TOKEN matches the Turso worker WRITE_TOKEN." >&2
  fi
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

storage_query_health_score() {
  local window_days="${1:-7}"
  local weights_json="${2:-}"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '{"score":null,"build_count":0,"daily":[]}'; return; fi
  local params="window_days=${window_days}"
  if [ -n "$weights_json" ]; then
    params="${params}&weights=$(python3 -c 'import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1]))' "$weights_json")"
  fi
  curl -sf "${url}/storage/health-score?${params}" 2>/dev/null || echo '{"score":null,"build_count":0,"daily":[]}'
}

storage_query_dora_metrics() {
  local window_days="${1:-7}"
  local url="${OVERUNITY_STORAGE_URL:-}"
  if [ -z "$url" ]; then echo '{"current":null,"previous":null,"daily":[]}'; return; fi
  curl -sf "${url}/storage/dora-metrics?window_days=${window_days}" 2>/dev/null \
    || echo '{"current":null,"previous":null,"daily":[]}'
}
