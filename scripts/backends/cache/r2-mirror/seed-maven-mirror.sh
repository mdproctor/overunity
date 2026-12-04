#!/usr/bin/env bash
# Upload Maven artifacts from local .m2 to the Worker artifact store.
# Runs in the warm-cache job after dependency:go-offline has populated ~/.m2.
#
# Usage:
#   seed-maven-mirror.sh <worker-url> <write-token> [artifact-paths...]
#
# Each artifact-path is a Maven-style path relative to the repository root,
# e.g. "org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar"
#
# If no artifact paths given, uploads a default set of 429-prone artifacts.
# The overunity.yaml mirror.seed list is passed by the caller (reactor.yml).

set -euo pipefail

WORKER_URL="${1:?Usage: seed-maven-mirror.sh <worker-url> <write-token> [artifact-paths...]}"
WRITE_TOKEN="${2:?Usage: seed-maven-mirror.sh <worker-url> <write-token> [artifact-paths...]}"
shift 2

M2_REPO="${MAVEN_LOCAL_REPO:-$HOME/.m2/repository}"

DEFAULT_ARTIFACTS=(
  "org/apache/maven/surefire/surefire-junit-platform/3.5.6/surefire-junit-platform-3.5.6.jar"
  "org/apache/maven/surefire/surefire-junit-platform/3.5.6/surefire-junit-platform-3.5.6.pom"
  "org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar"
  "org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.pom"
  "org/apache/maven/surefire/surefire-logger-api/3.5.6/surefire-logger-api-3.5.6.jar"
  "org/apache/maven/surefire/surefire-logger-api/3.5.6/surefire-logger-api-3.5.6.pom"
)

if [ $# -gt 0 ]; then
  ARTIFACTS=("$@")
else
  ARTIFACTS=("${DEFAULT_ARTIFACTS[@]}")
fi

echo "Seeding Maven artifact store at $WORKER_URL (${#ARTIFACTS[@]} artifacts)..."
UPLOADED=0
SKIPPED=0
FAILURES=0
for path in "${ARTIFACTS[@]}"; do
  LOCAL_FILE="$M2_REPO/$path"
  if [ ! -f "$LOCAL_FILE" ]; then
    echo "  - skip  $path (not in local repo)"
    SKIPPED=$((SKIPPED + 1))
    continue
  fi

  STATUS=$(curl -s -o /dev/null -w "%{http_code}" --max-time 30 -X PUT -H "Authorization: Bearer $WRITE_TOKEN" --data-binary "@$LOCAL_FILE" "$WORKER_URL/$path" 2>/dev/null || echo "000")
  if [ "$STATUS" = "201" ] || [ "$STATUS" = "200" ]; then
    echo "  ✓ $STATUS  $path"
    UPLOADED=$((UPLOADED + 1))
  else
    echo "  ✗ $STATUS  $path"
    FAILURES=$((FAILURES + 1))
  fi
done

echo "Seed complete: $UPLOADED uploaded, $SKIPPED skipped, $FAILURES failed"
if [ "$FAILURES" -gt 0 ]; then
  echo "Warning: $FAILURES artifact(s) failed to upload (builds fall back to Google mirror)"
fi
