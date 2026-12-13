#!/usr/bin/env bash
# verify-storage.sh — check end-to-end Turso storage connectivity
# Usage: bash scripts/verify-storage.sh \
#   --turso-url https://overunity-turso.xxx.workers.dev \
#   --dashboard-url https://casehub-ci-dashboard.casehub.workers.dev \
#   --topology casehub-all

set -euo pipefail

TURSO_URL=""
DASHBOARD_URL=""
TOPOLOGY=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --turso-url)      TURSO_URL="$2";      shift 2 ;;
    --dashboard-url)  DASHBOARD_URL="$2";  shift 2 ;;
    --topology)       TOPOLOGY="$2";       shift 2 ;;
    *) echo "Unknown arg: $1"; exit 1 ;;
  esac
done

PASS=0; FAIL=0

check() {
  local label="$1" url="$2" expect="$3"
  local body
  body=$(curl -sf "$url" 2>/dev/null || echo "CURL_ERROR")
  if echo "$body" | grep -q "$expect"; then
    echo "  ✓ $label"
    PASS=$((PASS+1))
  else
    echo "  ✗ $label"
    echo "    url:      $url"
    echo "    response: ${body:0:120}"
    FAIL=$((FAIL+1))
  fi
}

echo ""
echo "Turso worker: $TURSO_URL"
check "health endpoint" "${TURSO_URL}/health" '"ok"'
check "builds endpoint (array)" "${TURSO_URL}/storage/builds" '\['
check "dora-metrics endpoint (json)" "${TURSO_URL}/storage/dora-metrics?window_days=7" '"current"'
check "flaky-tests endpoint (array)" "${TURSO_URL}/storage/flaky-tests?window_days=30" '\['

if [ -n "$DASHBOARD_URL" ] && [ -n "$TOPOLOGY" ]; then
  echo ""
  echo "Dashboard worker proxy: $DASHBOARD_URL/t/$TOPOLOGY"
  check "dora proxy" "${DASHBOARD_URL}/t/${TOPOLOGY}/storage/dora-metrics?window_days=7" '"current"'
  check "flaky proxy" "${DASHBOARD_URL}/t/${TOPOLOGY}/storage/flaky-tests?window_days=30" '\['
  check "health-score proxy" "${DASHBOARD_URL}/t/${TOPOLOGY}/storage/health-score?window_days=7" '"score"'
fi

echo ""
echo "Build count in Turso:"
curl -sf "${TURSO_URL}/storage/builds" 2>/dev/null | python3 -c "import sys,json; b=json.load(sys.stdin); print(f'  {len(b)} builds stored')" 2>/dev/null || echo "  (could not parse)"

echo ""
if [ "$FAIL" -eq 0 ]; then
  echo "All checks passed ($PASS/$PASS)"
else
  echo "$FAIL check(s) failed ($PASS passed)"
  exit 1
fi
