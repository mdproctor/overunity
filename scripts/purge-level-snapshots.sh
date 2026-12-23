#!/usr/bin/env bash
# purge-level-snapshots.sh — remove stale SNAPSHOTs for the current level's repos
#
# Ensures the artifact collection diff captures fresh builds, not stale
# warm-cache copies. Only purges artifacts matching the current level's
# repos — prior levels' artifacts are untouched (safe for resume mode).
#
# Usage: purge-level-snapshots.sh <artifact-path> [repo1 repo2 ...]
#   artifact-path: e.g. ~/.m2/repository/org/myorg
#   repo1, repo2:  directory names of repos being built at this level

set -euo pipefail

ARTIFACT_PATH="${1:-}"
shift || true

if [ -z "$ARTIFACT_PATH" ] || [ ! -d "$ARTIFACT_PATH" ]; then
  exit 0
fi

# Derive the artifact group suffix (last path component, e.g. "kie" from "org/kie")
GROUP_SUFFIX=$(basename "$ARTIFACT_PATH")

for repo in "$@"; do
  # Try both "<group>-<repo>" (common naming convention) and "<repo>" prefixes
  for PREFIX in "${GROUP_SUFFIX}-${repo}" "${repo}"; do
    for dir in "$ARTIFACT_PATH"/"$PREFIX"*/; do
      [ -d "$dir" ] || continue
      rm -rf "$dir"
      echo "::notice::Purged stale SNAPSHOT: $(basename "$dir")"
    done
  done
done
