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
  local build_file="${2:-$repo/Makefile}"
  local cmd="${OVERUNITY_CUSTOM_BUILD_CMD:-}"
  if [ -z "$cmd" ]; then cmd='make -f {build_file}'; fi
  cmd="${cmd//\{repo\}/$repo}"
  echo "${cmd//\{build_file\}/$build_file}"
}

provider_test_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/Makefile}"
  local cmd="${OVERUNITY_CUSTOM_TEST_CMD:-}"
  if [ -z "$cmd" ]; then cmd='make -f {build_file} test'; fi
  cmd="${cmd//\{repo\}/$repo}"
  echo "${cmd//\{build_file\}/$build_file}"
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

provider_check_base_installed() {
  return 0
}

provider_check_test_ready() {
  return 0
}

provider_build_file() {
  echo "${OVERUNITY_CUSTOM_BUILD_FILE:-Makefile}"
}

provider_artifact_extensions() {
  echo "${OVERUNITY_CUSTOM_ARTIFACT_EXTENSIONS:-}"
}

provider_cache_key_files() {
  echo "${OVERUNITY_CUSTOM_CACHE_KEY_FILES:-}"
}

provider_validate_artifacts() {
  :
}

provider_snapshot_before() {
  touch /tmp/overunity-artifact-snapshot.txt
}

provider_collect_artifacts() {
  local staging_dir="$1"
  local repos="$2"
  local cache_path="${OVERUNITY_CACHE_PATH:-$(provider_cache_paths | head -1)}"
  mkdir -p "$staging_dir"
  if [ -f /tmp/overunity-artifact-snapshot.txt ]; then
    find "$cache_path" -type f -newer /tmp/overunity-artifact-snapshot.txt 2>/dev/null | while IFS= read -r f; do
      local rel="${f#$cache_path/}"
      local dest="$staging_dir/$rel"
      [ -f "$dest" ] && continue
      mkdir -p "$(dirname "$dest")"
      cp "$f" "$dest"
    done
  fi
}

provider_restore_artifacts() {
  local artifact_dir="$1"
  local cache_path="${OVERUNITY_CACHE_PATH:-$(provider_cache_paths | head -1)}"
  mkdir -p "$cache_path"
  cp -r "$artifact_dir"/* "$cache_path/" 2>/dev/null || true
}

provider_install_base() {
  :
}

provider_code_failure_patterns() {
  echo "${OVERUNITY_CUSTOM_CODE_FAILURE_PATTERNS:-error|Error}"
}

provider_test_failure_patterns() {
  echo "${OVERUNITY_CUSTOM_TEST_FAILURE_PATTERNS:-FAIL|FAILED}"
}

provider_parse_stats() {
  local logfile="$1"
  if [ -f "overunity-stats.json" ]; then
    cat overunity-stats.json
  else
    echo '{}'
  fi
}

provider_check_base_cached() {
  return 0
}

provider_clear_resolution_cache() {
  :
}

provider_warm_cache_init() {
  echo ""
}

provider_warm_cache_repo() {
  local repo="$1"
  local build_file="${2:-}"
  echo "${OVERUNITY_CUSTOM_WARM_CACHE_CMD:-}"
}

provider_publish_artifacts() {
  :
}

provider_publish_metadata() {
  :
}

provider_discover_modules() { :; }
provider_module_graph() { :; }
provider_generate_slice_file() { :; }
provider_slice_flags() { local modules="$1"; echo "-pl $modules"; }
provider_preflight_check() {
  :
}

provider_test_setup() {
  :
}

provider_apply_slice_excludes() {
  echo "$1"
}

provider_verify_artifacts() { return 0; }

# ── Setup lifecycle hooks ────────────────────────────────────────

provider_needs_jdk() { return 1; }
provider_needs_node() { return 1; }
provider_setup_toolchain() { echo ""; }
provider_configure_settings() { :; }
provider_cache_key_pattern() { echo "**/*"; }
provider_accepts_build_flags() { return 1; }
provider_purge_stale() { :; }
provider_warm_dependencies() { :; }
provider_module_exists() { [ -d "$1" ]; }
