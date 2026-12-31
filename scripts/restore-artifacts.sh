#!/usr/bin/env bash
# Restore downloaded artifacts into the provider's cache.
# Called by build-level.yml after downloading upstream artifacts.
# Sources the active provider and delegates to provider_restore_artifacts().
set -euo pipefail

ARTIFACT_DIR="${1:?Usage: restore-artifacts.sh <artifact-dir>}"
SCRIPTS_PATH="${2:?Usage: restore-artifacts.sh <artifact-dir> <scripts-path>}"
PROVIDER="${OVERUNITY_BUILD_PROVIDER:?OVERUNITY_BUILD_PROVIDER must be set}"

source "$SCRIPTS_PATH/providers/$PROVIDER/provider.sh"

if ! declare -f provider_restore_artifacts > /dev/null 2>&1; then
  echo "::warning::Provider '$PROVIDER' does not implement provider_restore_artifacts — skipping"
  exit 0
fi

provider_restore_artifacts "$ARTIFACT_DIR"
