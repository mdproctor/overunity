#!/usr/bin/env bash
# Gradle build provider for overunity.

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

provider_build_file() {
  echo "build.gradle"
}

provider_cache_paths() {
  echo "$HOME/.gradle/caches"
}

provider_cache_key_files() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  local files=""
  for mod in $base_modules; do
    if [ -f "$mod/build.gradle" ]; then
      files="$files $mod/build.gradle"
    elif [ -f "$mod/build.gradle.kts" ]; then
      files="$files $mod/build.gradle.kts"
    fi
  done
  echo "$files"
}

provider_artifact_paths() {
  local group="${OVERUNITY_ARTIFACT_GROUP:-}"
  echo "$HOME/.gradle/caches/modules-2/files-2.1${group:+/$group}"
}

provider_artifact_extensions() {
  echo ".jar .pom .module"
}

provider_validate_artifacts() {
  python3 -c "
import zipfile, os
bad = 0
for root, dirs, files in os.walk('$1'):
    for f in files:
        if f.endswith('.jar'):
            path = os.path.join(root, f)
            try:
                with zipfile.ZipFile(path) as z:
                    if z.testzip() is not None:
                        raise zipfile.BadZipFile('CRC mismatch')
            except (zipfile.BadZipFile, Exception) as e:
                print(f'::warning::Corrupt JAR (deleted): {path} — {e}')
                os.remove(path)
                bad += 1
if bad: print(f'::warning::{bad} corrupt JAR(s) deleted — Gradle will re-resolve')
"
}

provider_install_base() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  for mod in $base_modules; do
    if [ -f "$mod/build.gradle" ] || [ -f "$mod/build.gradle.kts" ]; then
      gradle -p "$mod" publishToMavenLocal --quiet
    fi
  done
}

provider_code_failure_patterns() {
  echo "Compilation failed|COMPILATION ERROR"
}

provider_test_failure_patterns() {
  echo "FAILED|There were failing tests"
}

provider_warm_cache_cmd() {
  echo "gradle dependencies --quiet"
}
