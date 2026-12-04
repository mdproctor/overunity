#!/usr/bin/env bash
# Pre-warm the Maven mirror with known 429-prone artifacts.
# Run before parallel build jobs start — one sequential request each.
#
# Usage:
#   prime-cache.sh [mirror-url] [artifact-paths...]
#
# If no artifact paths given, primes a default set of surefire artifacts.
# The overunity.yaml mirror.prime list is passed by the caller (reactor.yml).

set -euo pipefail

MIRROR_URL="${1:-${OVERUNITY_MAVEN_MIRROR:-https://maven-cache.overunity.workers.dev}}"
shift 2>/dev/null || true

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

echo "Priming Maven mirror at $MIRROR_URL (${#ARTIFACTS[@]} artifacts)..."
FAILURES=0
for path in "${ARTIFACTS[@]}"; do
  STATUS=$(curl -sf -o /dev/null -w "%{http_code}" --max-time 10 "$MIRROR_URL/$path" 2>/dev/null || echo "000")
  CACHE=$(curl -sI --max-time 5 "$MIRROR_URL/$path" 2>/dev/null | grep -i "x-cache:" | tr -d '\r' | sed 's/^[[:space:]]*//')
  if [ "$STATUS" = "200" ]; then
    echo "  ✓ $STATUS $CACHE  $path"
  else
    echo "  ✗ $STATUS  $path"
    FAILURES=$((FAILURES + 1))
  fi
done

if [ "$FAILURES" -gt 0 ]; then
  echo "Warning: $FAILURES artifact(s) failed to prime (will retry at build time)"
fi
