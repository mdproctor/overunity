#!/usr/bin/env bash
# Maven build provider for overunity.
#
# Two modes:
#   1. Sourced by other scripts for provider functions
#   2. Called directly to compute build flags (backward compat with casehub-all)
#
# Direct usage: bash scripts/providers/maven/provider.sh <test_mode> [build_args]
#   --env    also write to GITHUB_ENV
#
# Outputs (to GITHUB_OUTPUT when called directly):
#   build-flags=<flags>
#   build-args=<extra>

# ── Provider functions (sourced by orchestration layer) ──────────────

provider_build_cmd() {
  local repo="$1"
  local pom="${2:-$repo/pom.xml}"
  echo "mvn install -fae -T 1C -f $pom"
}

provider_test_cmd() {
  local repo="$1"
  local pom="${2:-$repo/pom.xml}"
  echo "mvn test -fae -T 1C -f $pom"
}

provider_skip_tests_flag() {
  echo "-DskipTests"
}

provider_cache_paths() {
  echo "$HOME/.m2/repository"
}

provider_cache_key_files() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  local files=""
  for mod in $base_modules; do
    if [ -f "$mod/pom.xml" ]; then
      files="$files $mod/pom.xml"
    fi
  done
  echo "$files"
}

provider_artifact_paths() {
  local group="${OVERUNITY_ARTIFACT_GROUP:-}"
  echo "$HOME/.m2/repository${group:+/$group}"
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
if bad: print(f'::warning::{bad} corrupt JAR(s) deleted — Maven will re-resolve')
"
}

provider_install_base() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  for mod in $base_modules; do
    if [ -f "$mod/pom.xml" ]; then
      mvn install -N -f "$mod/pom.xml" --batch-mode -q
    fi
  done
}

provider_code_failure_patterns() {
  echo "COMPILATION ERROR"
}

provider_test_failure_patterns() {
  echo "Tests run:.*Failures: [1-9]|Tests run:.*Errors: [1-9]"
}

provider_warm_cache_cmd() {
  # go-offline: project deps. resolve-plugins: plugin JARs.
  # surefire test provider is resolved at EXECUTION time, not by resolve-plugins.
  # Detect the surefire version from the first repo's effective POM and pre-resolve.
  echo "mvn dependency:go-offline dependency:resolve-plugins"
  echo "_SUREFIRE_VER=\$(mvn help:evaluate -Dexpression=maven-surefire-plugin.version -q -DforceStdout 2>/dev/null || echo '3.5.6')"
  echo "mvn dependency:resolve -Dartifact=org.apache.maven.surefire:surefire-junit-platform:\$_SUREFIRE_VER -q 2>/dev/null || true"
  echo "mvn dependency:resolve -Dartifact=org.apache.maven.surefire:surefire-api:\$_SUREFIRE_VER -q 2>/dev/null || true"
  echo "mvn dependency:resolve -Dartifact=org.apache.maven.surefire:surefire-logger-api:\$_SUREFIRE_VER -q 2>/dev/null || true"
}

provider_build_file() {
  echo "pom.xml"
}

provider_artifact_extensions() {
  echo ".jar .pom .xml .module"
}

# ── Direct invocation (compute build flags) ──────────────────────────

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  set -euo pipefail

  WRITE_ENV=false
  if [ "${1:-}" = "--env" ]; then
    WRITE_ENV=true
    shift
  fi

  TEST_MODE="${1:-skip}"
  BUILD_ARGS="${2:-}"

  FLAGS="--batch-mode -ntp"

  if [ "$TEST_MODE" = "skip" ] || [ "$TEST_MODE" = "compile" ]; then
    FLAGS="$FLAGS -DskipTests"
  fi

  echo "build-flags=$FLAGS" >> "$GITHUB_OUTPUT"
  echo "build-args=$BUILD_ARGS" >> "$GITHUB_OUTPUT"

  if [ "$WRITE_ENV" = "true" ]; then
    echo "MVN_COMMON=$FLAGS" >> "$GITHUB_ENV"
    echo "MAVEN_ARGS=$BUILD_ARGS" >> "$GITHUB_ENV"
  fi

  echo "::notice::build-flags=$FLAGS build-args=$BUILD_ARGS"
fi
