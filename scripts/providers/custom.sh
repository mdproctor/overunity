#!/usr/bin/env bash
# Custom build provider — reads all commands from overunity.yaml.
#
# Escape hatch for any build system not covered by the built-in providers.
# Configure build commands directly in overunity.yaml:
#
#   build:
#     provider: custom
#     custom:
#       build-cmd: "make -C {repo}"
#       test-cmd: "make -C {repo} test"
#       skip-tests-flag: "SKIP_TESTS=1"
#       cache-paths: ".cache"
#       artifact-paths: "{repo}/build"

provider_build_cmd() {
  local repo="$1"
  local cmd="${OVERUNITY_CUSTOM_BUILD_CMD:-make -C $repo}"
  echo "${cmd//\{repo\}/$repo}"
}

provider_test_cmd() {
  local repo="$1"
  local cmd="${OVERUNITY_CUSTOM_TEST_CMD:-make -C $repo test}"
  echo "${cmd//\{repo\}/$repo}"
}

provider_skip_tests_flag() {
  echo "${OVERUNITY_CUSTOM_SKIP_TESTS_FLAG:-}"
}

provider_cache_paths() {
  echo "${OVERUNITY_CUSTOM_CACHE_PATHS:-.cache}"
}

provider_artifact_paths() {
  local repo="$1"
  local path="${OVERUNITY_CUSTOM_ARTIFACT_PATHS:-$repo/build}"
  echo "${path//\{repo\}/$repo}"
}
