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
  curl -sf "$CI_DASHBOARD_URL/progress" 2>/dev/null || echo '{}'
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
  local http_code
  http_code=$(curl -s -o /dev/null -w '%{http_code}' -X PUT "$CI_DASHBOARD_URL/phases" \
    -H "Authorization: Bearer $CI_DASHBOARD_TOKEN" \
    -H "Content-Type: application/json" \
    -H "X-Run-Id: ${GITHUB_RUN_ID:-0}" \
    -d "$body")
  if [ "$http_code" != "200" ]; then
    echo "::warning::[phases] PUT $CI_DASHBOARD_URL/phases returned HTTP $http_code" >&2
    return 1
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
