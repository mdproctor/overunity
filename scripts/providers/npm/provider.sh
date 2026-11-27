#!/usr/bin/env bash
# npm/TypeScript build provider for overunity.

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

provider_build_file() {
  echo "package.json"
}

provider_cache_paths() {
  echo "$HOME/.npm"
}

provider_cache_key_files() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  local files=""
  for mod in $base_modules; do
    if [ -f "$mod/package-lock.json" ]; then
      files="$files $mod/package-lock.json"
    elif [ -f "$mod/yarn.lock" ]; then
      files="$files $mod/yarn.lock"
    fi
  done
  echo "$files"
}

provider_artifact_paths() {
  local group="${OVERUNITY_ARTIFACT_GROUP:-}"
  echo "${group:-.npm-artifacts}"
}

provider_artifact_extensions() {
  echo ".tgz .js .mjs"
}

provider_validate_artifacts() {
  :
}

provider_install_base() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  for mod in $base_modules; do
    if [ -f "$mod/package.json" ]; then
      npm install --prefix "$mod"
    fi
  done
}

provider_code_failure_patterns() {
  echo "error TS|ERR!|SyntaxError"
}

provider_test_failure_patterns() {
  echo "FAIL|Tests:.*failed|failing"
}

provider_warm_cache_cmd() {
  echo "npm ci"
}
