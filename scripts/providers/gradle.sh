#!/usr/bin/env bash
# Gradle build provider — stub for v1.
#
# Provides build/test commands, cache paths, and healing rules
# for Gradle-based multi-repo builds.

provider_build_cmd() {
  local repo="$1"
  echo "gradle -p $repo build"
}

provider_test_cmd() {
  local repo="$1"
  echo "gradle -p $repo test"
}

provider_skip_tests_flag() {
  echo "-x test"
}

provider_cache_paths() {
  echo "$HOME/.gradle/caches"
}

provider_artifact_paths() {
  local repo="$1"
  echo "$repo/build/libs"
}

provider_code_failure_patterns() {
  echo "COMPILATION ERROR|Compilation failed"
}

provider_test_failure_patterns() {
  echo "FAILED|There were failing tests"
}
