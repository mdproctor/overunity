#!/usr/bin/env bash
# Cloudflare KV dashboard backend.
#
# Implements the dashboard interface via HTTP calls to a Cloudflare Worker.
# The Worker source is in ./worker/ — deploy with `npx wrangler deploy`.
#
# Required env:
#   CI_DASHBOARD_URL   — Worker URL (e.g. https://my-dashboard.workers.dev)
#   CI_DASHBOARD_TOKEN — write auth token (set via wrangler secret)

dashboard_read_progress() {
  # ?nocache=1 bypasses the per-PoP CDN cache (max-age=25s) and reads directly
  # from global KV. Without this, the finalize reads stale phase data and
  # overwrites compile timing that phase batches already wrote to KV.
  curl -sf "$CI_DASHBOARD_URL/progress?nocache=1" 2>/dev/null || echo '{}'
}

dashboard_write_progress() {
  local body="$1"
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  curl -sf -X PUT "$CI_DASHBOARD_URL/progress" \
    -H "Authorization: Bearer $CI_DASHBOARD_TOKEN" \
    -H "Content-Type: application/json" \
    -H "X-Run-Id: ${GITHUB_RUN_ID:-0}" \
    -d @"$tmpfile" > /dev/null
  rm -f "$tmpfile"
}

dashboard_read_phase() {
  local phase_key="$1"
  curl -sf "$CI_DASHBOARD_URL/$phase_key" 2>/dev/null || echo '{}'
}

dashboard_write_phase() {
  local phase_key="$1"
  local body="$2"
  curl -sf -X PUT "$CI_DASHBOARD_URL/$phase_key" \
    -H "Authorization: Bearer $CI_DASHBOARD_TOKEN" \
    -H "Content-Type: application/json" \
    -H "X-Run-Id: ${GITHUB_RUN_ID:-0}" \
    -d "$body" > /dev/null
}

dashboard_write_phases() {
  local body="$1"
  local response http_code accepted
  # Capture both the response body and HTTP status.
  # The worker returns 200 for all write outcomes — including stale_run skips.
  # Callers no longer need '|| true': non-200 means genuine infra failure.
  response=$(curl -s -w '\n%{http_code}' -X PUT "$CI_DASHBOARD_URL/phases" \
    -H "Authorization: Bearer $CI_DASHBOARD_TOKEN" \
    -H "Content-Type: application/json" \
    -H "X-Run-Id: ${GITHUB_RUN_ID:-0}" \
    -d "$body")
  http_code=$(echo "$response" | tail -1)
  local resp_body
  resp_body=$(echo "$response" | head -1)
  if [ "$http_code" != "200" ]; then
    echo "::warning::[phases] PUT $CI_DASHBOARD_URL/phases returned HTTP $http_code" >&2
    return 1
  fi
  # Check if the write was skipped (stale_run) rather than applied.
  accepted=$(python3 -c "import json,sys; d=json.loads(sys.argv[1]); print(d.get('accepted','true'))" "$resp_body" 2>/dev/null || echo "true")
  if [ "$accepted" = "False" ] || [ "$accepted" = "false" ]; then
    local reason
    reason=$(python3 -c "import json,sys; d=json.loads(sys.argv[1]); print(d.get('reason','stale_run'))" "$resp_body" 2>/dev/null || echo "stale_run")
    echo "::notice::[phases] batch skipped: $reason (a newer build owns the dashboard — this build's phase data was not applied)" >&2
  fi
}

dashboard_write_init() {
  local body="$1"
  local conclusion="${2:-}"
  local tmpfile
  tmpfile=$(mktemp)
  echo "$body" > "$tmpfile"
  local extra_headers=""
  if [ -n "$conclusion" ]; then
    extra_headers="-H X-Conclusion:$conclusion"
  fi
  curl -sf -X PUT "$CI_DASHBOARD_URL/progress" \
    -H "Authorization: Bearer $CI_DASHBOARD_TOKEN" \
    -H "Content-Type: application/json" \
    -H "X-Run-Id: ${GITHUB_RUN_ID:-0}" \
    -H "X-Init: true" \
    $extra_headers \
    -d @"$tmpfile" > /dev/null
  rm -f "$tmpfile"
}
dashboard_flush() { :; }
