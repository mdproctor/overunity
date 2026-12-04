#!/usr/bin/env bash
# Maven mirror backend.
# Default: Google's Maven Central mirror (zero setup, no rate limits).
# Optional: self-hosted Cloudflare Worker (edge cache / R2) via overunity.yaml.

CACHE_MIRROR_URL="${OVERUNITY_MAVEN_MIRROR:-https://maven-central.storage.googleapis.com/maven2}"

cache_check() {
  if [ -z "$CACHE_MIRROR_URL" ]; then
    return 0
  fi
  curl -sf --max-time 5 -o /dev/null "${CACHE_MIRROR_URL}/org/apache/maven/maven/maven-metadata.xml" 2>/dev/null
}

cache_url() {
  echo "$CACHE_MIRROR_URL"
}
