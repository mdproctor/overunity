#!/usr/bin/env bash
# auto-retry.sh — dispatch a resume build when the current run fails.
# Called by finalize when build_ok=false and retry_count < 2.
#
# Self-healing: analyses error messages to find the optimal resume level.
# ClassNotFoundException from upstream → resume from the source repo's level.
# Infrastructure (429, corrupt JAR) → resume from the failed level.
# Code error → resume from the failed level.
#
# Usage: bash scripts/auto-retry.sh <retry_count> <build_mode> <submodule_update> <submodule_list> <source_run_id>
#   Reads JOB_RESULTS env var: space-separated "job=result" pairs.
#   Requires GH_TOKEN in env.

set -euo pipefail

RETRY_COUNT="${1:-0}"
BUILD_MODE="${2:-compile}"
SUBMODULE_UPDATE="${3:-pinned}"
SUBMODULE_LIST="${4:-}"
SOURCE_RUN_ID="${5:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

RETRY=$(( RETRY_COUNT + 1 ))

# Determine which level failed from job results
FAILED_LEVEL=""
for pair in $JOB_RESULTS; do
  job="${pair%%=*}"
  result="${pair#*=}"
  if [ "$result" = "failure" ]; then
    case "$job" in
      level7) FAILED_LEVEL="L7" ;;
      level6) FAILED_LEVEL="L6" ;;
      level5) FAILED_LEVEL="L5" ;;
      level4) FAILED_LEVEL="L4" ;;
      level3) FAILED_LEVEL="L3" ;;
      level2) FAILED_LEVEL="L2" ;;
      level1) FAILED_LEVEL="L1" ;;
    esac
    break
  fi
done

if [ -z "$FAILED_LEVEL" ]; then
  echo "::warning::Build failed at L0 (attempt $RETRY/2). Full rebuild required."
  RESUME=""
else
  # Try to find the optimal heal level by analysing error messages
  RESUME="$FAILED_LEVEL"

  # Fetch phase data from Worker for error analysis
  WORKER_URL="${CI_DASHBOARD_URL:-}"
  ERROR_TEXT=""
  PROGRESS=$(curl -sf "$WORKER_URL/progress" 2>/dev/null || echo '{}')
  if [ -n "$PROGRESS" ]; then
    ERROR_TEXT=$(echo "$PROGRESS" | python3 -c "
import json, sys
try:
    data = json.load(sys.stdin)
    phases = data.get('current', {}).get('phases', [])
    errors = []
    for p in phases:
        if p.get('status') == 'failure':
            for e in p.get('test_errors', []):
                errors.append(e.get('error', ''))
    print(' '.join(errors))
except Exception:
    pass
" 2>/dev/null || echo "")
  fi

  # Use provider-specific heal_resume to find optimal resume level
  PROVIDER="${OVERUNITY_BUILD_PROVIDER:-maven}"
  HEAL_SCRIPT="$SCRIPT_DIR/providers/$PROVIDER/heal_resume.py"
  if [ -n "$ERROR_TEXT" ] && [ -f "$HEAL_SCRIPT" ]; then
    HEAL_LEVEL=$(python3 -c "
import sys, yaml
sys.path.insert(0, '$(dirname "$HEAL_SCRIPT")')
from heal_resume import find_heal_level
with open('${OVERUNITY_PIPELINE:-pipeline.yaml}') as f:
    pipeline = yaml.safe_load(f)
print(find_heal_level('''$ERROR_TEXT''', '$FAILED_LEVEL', pipeline))
" 2>/dev/null || echo "$FAILED_LEVEL")

    if [ "$HEAL_LEVEL" != "$FAILED_LEVEL" ]; then
      echo "::warning::Self-healing: error at $FAILED_LEVEL traced to upstream repo at $HEAL_LEVEL. Resuming from $HEAL_LEVEL instead."
      RESUME="$HEAL_LEVEL"
    fi
  fi

  if [ "$BUILD_MODE" = "test" ]; then
    if echo "$ERROR_TEXT" | grep -qE "ClassNotFoundException|NoClassDefFoundError|ZipException|could not resolve"; then
      echo "::error::Build failed in test mode due to missing artifacts. A compile build is needed."
      echo "::error::Auto-retry skipped — rerunning test mode would fail the same way."
      exit 0
    fi
  fi

  echo "::warning::Build failed at $FAILED_LEVEL (attempt $RETRY/2). Resuming from $RESUME."
fi

WORKFLOW="${GITHUB_WORKFLOW:-reactor.yml}"
RETRY_ARGS="-f build_mode=$BUILD_MODE"
if [ -n "$FAILED_LEVEL" ]; then
  RETRY_ARGS="$RETRY_ARGS -f retry_count=$RETRY -f resume_from=$RESUME -f submodule_update=$SUBMODULE_UPDATE -f source_run_id=$SOURCE_RUN_ID"
  [ -n "$SUBMODULE_LIST" ] && RETRY_ARGS="$RETRY_ARGS -f submodule_list=$SUBMODULE_LIST"
fi
echo "::notice::Dispatching retry: gh workflow run $WORKFLOW $RETRY_ARGS"
gh workflow run "$WORKFLOW" $RETRY_ARGS 2>&1 || echo "::warning::Auto-retry dispatch failed — workflow may not accept all inputs. Manual dispatch needed."
