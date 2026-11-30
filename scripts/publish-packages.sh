#!/usr/bin/env bash
# publish-packages.sh — publish verified-green artifacts via the configured backend.
#
# Delegates artifact enumeration and metadata generation to the build
# provider. Delegates the actual upload to the publish backend.
#
# Usage:
#   bash scripts/publish-packages.sh [--dry-run]
#
# Required env:
#   OVERUNITY_PUBLISH_TARGET — backend name (github-pages, r2, none)
#   OVERUNITY_BUILD_PROVIDER — provider name (maven, npm, gradle, etc.)
#   OVERUNITY_ARTIFACT_GROUP, OVERUNITY_CACHE_PATH from config

set -euo pipefail

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DRY_RUN=false
if [ "${1:-}" = "--dry-run" ]; then DRY_RUN=true; fi

PUBLISH_TARGET="${OVERUNITY_PUBLISH_TARGET:-none}"
BUILD_PROVIDER="${OVERUNITY_BUILD_PROVIDER:-maven}"
CACHE_PATH="${OVERUNITY_CACHE_PATH:?ERROR: OVERUNITY_CACHE_PATH not set — check overunity.yaml build.cache-path}"
ARTIFACT_GROUP="${OVERUNITY_ARTIFACT_GROUP:-}"
ARTIFACT_DIR="$CACHE_PATH${ARTIFACT_GROUP:+/$ARTIFACT_GROUP}"

# Source the publish backend
BACKEND_SH="$SCRIPTS_DIR/backends/publish/$PUBLISH_TARGET/backend.sh"
if [ ! -f "$BACKEND_SH" ]; then
  echo "ERROR: Unknown publish target '$PUBLISH_TARGET' — no backend at $BACKEND_SH"
  exit 1
fi
source "$BACKEND_SH"

# Source the build provider
PROVIDER_SH="$SCRIPTS_DIR/providers/$BUILD_PROVIDER/provider.sh"
if [ ! -f "$PROVIDER_SH" ]; then
  echo "ERROR: Unknown build provider '$BUILD_PROVIDER' — no provider at $PROVIDER_SH"
  exit 1
fi
source "$PROVIDER_SH"

# Check backend is configured
if ! publish_check; then
  exit 1
fi

if [ ! -d "$ARTIFACT_DIR" ]; then
  echo "ERROR: $ARTIFACT_DIR not found — build must populate cache first"
  exit 1
fi

echo "==> Publishing artifacts (provider=$BUILD_PROVIDER target=$PUBLISH_TARGET)"

UPLOADED=0

# Upload artifacts
while IFS='|' read -r key local_path; do
  if [ -f "$local_path" ]; then
    publish_upload "$key" "$local_path"
    UPLOADED=$((UPLOADED + 1))
  fi
done < <(provider_publish_artifacts "$ARTIFACT_DIR" "$ARTIFACT_GROUP")

# Generate and upload metadata
while IFS='|' read -r key local_path; do
  if [ -f "$local_path" ]; then
    publish_upload "$key" "$local_path"
    UPLOADED=$((UPLOADED + 1))
  fi
done < <(provider_publish_metadata "$ARTIFACT_DIR" "$ARTIFACT_GROUP")

echo "==> Uploaded $UPLOADED files"

publish_finalize

echo "==> Publish complete"
