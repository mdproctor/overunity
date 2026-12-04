#!/usr/bin/env bash
# Maven caching mirror backend (edge cache default, R2 opt-in).
# Returns the mirror URL and checks connectivity via /health.

CACHE_MIRROR_URL="${OVERUNITY_MAVEN_MIRROR:-https://maven-cache.overunity.workers.dev}"

cache_check() {
  if [ -z "$CACHE_MIRROR_URL" ]; then
    return 0
  fi
  curl -sf --max-time 5 "${CACHE_MIRROR_URL}/health" > /dev/null 2>&1
}

cache_url() {
  echo "$CACHE_MIRROR_URL"
}
