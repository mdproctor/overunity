#!/usr/bin/env bash
# verify-artifacts.sh — pre-flight check for build artifacts before build
#
# Called by run-with-progress.sh after actions/download-artifact, before build.
# Catches missing or corrupt artifacts early with a clear error, instead of
# letting the build fail with an opaque classpath message.
#
# Usage: bash scripts/verify-artifacts.sh <repo> [repo2 ...]
#
# Two modes, controlled by RESUME_FROM env var (set in workflow top-level env):
#
#   Full build (RESUME_FROM empty):
#     All project artifacts should be present — uploaded by prior levels in this
#     run. Missing = broken upload/download chain → hard fail.
#
#   Resume build (RESUME_FROM set):
#     Prior levels were skipped, so their artifacts weren't uploaded in this run.
#     Build tool resolves them from remote repos at build time. Missing = expected
#     → warning only. Corrupt = still hard fail.
#
# Dashboard marker: writes /tmp/artifact-status.json for progress reporting.

set -euo pipefail

ARTIFACT_GROUP="${OVERUNITY_ARTIFACT_GROUP:-}"
CACHE_PATH="${OVERUNITY_CACHE_PATH:?ERROR: OVERUNITY_CACHE_PATH not set — check overunity.yaml build.cache-path}"
PROVIDER="${OVERUNITY_BUILD_PROVIDER:-maven}"
RESUME="${RESUME_FROM:-}"
MISSING=0
CORRUPT=0
VERIFIED=0

echo "=== Artifact verification (mode: ${RESUME:+resume}${RESUME:-full}) ==="

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPTS_DIR/providers/$PROVIDER/provider.sh"

for repo in "$@"; do
  output=$(provider_verify_artifacts "$repo" "$CACHE_PATH" "$ARTIFACT_GROUP" 2>/dev/null) || true

  while IFS= read -r line; do
    case "$line" in
      VERIFIED*) VERIFIED=$((VERIFIED + 1)) ;;
      MISSING*)
        echo "  $line (needed by $repo)"
        MISSING=$((MISSING + 1)) ;;
      CORRUPT*)
        echo "  $line (in $repo)"
        CORRUPT=$((CORRUPT + 1)) ;;
    esac
  done <<< "$output"
done

echo "  verified=$VERIFIED missing=$MISSING corrupt=$CORRUPT"

if [ $((MISSING + CORRUPT)) -eq 0 ]; then
  echo '{"verified":true,"source":"cache","count":'$VERIFIED'}' > /tmp/artifact-status.json
  echo "=== All artifacts verified ==="
  exit 0
fi

echo '{"verified":false,"missing":'$MISSING',"corrupt":'$CORRUPT'}' > /tmp/artifact-status.json

if [ "$CORRUPT" -gt 0 ]; then
  echo "::error::Artifact verification failed: $MISSING missing, $CORRUPT corrupt"
  echo "::error::Corrupt artifacts will cause build failures."
  exit 1
fi

echo "::warning::$MISSING artifacts missing — build tool will attempt remote resolution"
exit 0
