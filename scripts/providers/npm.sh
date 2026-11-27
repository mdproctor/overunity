#!/usr/bin/env bash
# npm build provider — stub for v1.
#
# Provides build/test commands, cache paths, and healing rules
# for npm-based multi-repo builds.

provider_build_cmd() {
  local repo="$1"
  echo "npm run build --prefix $repo"
}

provider_test_cmd() {
  local repo="$1"
  echo "npm test --prefix $repo"
}

provider_skip_tests_flag() {
  echo "--ignore-scripts"
}

provider_cache_paths() {
  echo "node_modules"
}

provider_artifact_paths() {
  local repo="$1"
  echo "$repo/dist"
}

provider_code_failure_patterns() {
  echo "error TS|ERR!|FAIL"
}

provider_test_failure_patterns() {
  echo "FAIL|Tests:.*failed"
}
