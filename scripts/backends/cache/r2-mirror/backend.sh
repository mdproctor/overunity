#!/usr/bin/env bash
# R2 caching mirror backend.
# Returns the mirror URL and checks connectivity.

CACHE_MIRROR_URL="${OVERUNITY_MAVEN_MIRROR:-https://maven-cache.overunity.workers.dev}"

cache_check() {
  if [ -z "$CACHE_MIRROR_URL" ]; then
    return 0
  fi
  curl -sf --max-time 5 "$CACHE_MIRROR_URL" > /dev/null 2>&1
}

cache_url() {
  echo "$CACHE_MIRROR_URL"
}
