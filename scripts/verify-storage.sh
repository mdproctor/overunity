#!/usr/bin/env bash
set -euo pipefail

TURSO_WORKER_URL="${1:?Usage: verify-storage.sh <turso-worker-url>}"

ok()   { printf '\033[32m✓\033[0m  %s\n' "$*"; }
fail() { printf '\033[31m✗\033[0m  %s\n' "$*" >&2; FAILED=1; }
FAILED=0

check() {
    local label="$1" url="$2"
    local out status
    out="$(curl -s -w '\n%{http_code}' "$url" 2>/dev/null)"
    status="$(printf '%s' "$out" | tail -1)"
    if [[ "$status" == "200" ]]; then
        ok "$label"
    else
        fail "$label (HTTP $status)"
    fi
}

check_builds() {
    local out status body
    out="$(curl -s -w '\n%{http_code}' "$TURSO_WORKER_URL/storage/builds" 2>/dev/null)"
    status="$(printf '%s' "$out" | tail -1)"
    body="$(printf '%s' "$out" | head -1)"
    if [[ "$status" == "200" ]]; then
        local count
        count="$(printf '%s' "$body" | python3 -c "import sys,json; d=json.load(sys.stdin); print(len(d.get('builds', d if isinstance(d,list) else [])))" 2>/dev/null || echo "?")"
        ok "Builds endpoint ($count builds stored)"
        [[ "$count" == "0" ]] && printf '    \033[33mNote:\033[0m no builds yet — run a build and check again\n'
    else
        fail "Builds endpoint (HTTP $status)"
    fi
}

printf '\nVerifying overunity storage at %s\n\n' "$TURSO_WORKER_URL"

check    "Health"       "$TURSO_WORKER_URL/health"
check    "DORA metrics" "$TURSO_WORKER_URL/storage/dora-metrics"
check    "Heal stats"   "$TURSO_WORKER_URL/storage/heal-stats"
check_builds

printf '\n'
if [[ "$FAILED" -eq 0 ]]; then
    printf '\033[32mAll checks passed.\033[0m\n\n'
else
    printf '\033[31mSome checks failed.\033[0m Run bash scripts/setup.sh to re-run setup.\n\n'
    exit 1
fi
