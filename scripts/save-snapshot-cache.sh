#!/usr/bin/env bash
# save-snapshot-cache.sh — snapshot cache save with partial-save and regression guard
#
# Provides should_save_snapshot() which returns 0 (save) or 1 (skip).
#
# Required env:
#   BUILD_OK             — 'true' if full build succeeded
#   LEVELS_SUCCEEDED     — count of levels that passed (0 = total failure)
#   BUILD_MODE           — 'full', 'test', 'compile', 'dry'
#
# Optional env (regression guard):
#   ARTIFACT_COUNT_BEFORE — artifact count before merging new artifacts
#   ARTIFACT_COUNT_AFTER  — artifact count after merging new artifacts

should_save_snapshot() {
  # Never save in test mode — test mode doesn't produce artifacts
  if [ "${BUILD_MODE:-full}" = "test" ]; then
    echo "::notice::Snapshot cache: skip (test mode)"
    return 1
  fi

  # Total failure — nothing to save
  local levels="${LEVELS_SUCCEEDED:-0}"
  if [ "$levels" -eq 0 ]; then
    echo "::notice::Snapshot cache: skip (zero levels succeeded)"
    return 1
  fi

  # Regression guard — don't overwrite a richer cache
  local before="${ARTIFACT_COUNT_BEFORE:-}"
  local after="${ARTIFACT_COUNT_AFTER:-}"
  if [ -n "$before" ] && [ -n "$after" ] && [ "$after" -lt "$before" ]; then
    echo "::notice::Snapshot cache: skip (regression guard: $after < $before artifacts)"
    return 1
  fi

  # Either full success or partial success with levels > 0
  if [ "${BUILD_OK:-false}" = "true" ]; then
    echo "::notice::Snapshot cache: save (build OK, $levels levels)"
  else
    echo "::notice::Snapshot cache: save (partial success, $levels levels)"
  fi
  return 0
}
