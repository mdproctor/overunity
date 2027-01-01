#!/usr/bin/env bash
# Gradle build provider for overunity.

provider_build_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/build.gradle}"
  echo "gradle -b $build_file build"
}

provider_test_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/build.gradle}"
  echo "gradle -b $build_file test"
}

provider_skip_tests_flag() {
  echo "-x test"
}

provider_check_base_installed() {
  local mod="$1"
  local cache_path="$2"
  [ -d "$cache_path" ] && find "$cache_path" -name "*.jar" -type f 2>/dev/null | head -1 | grep -q .
}

provider_check_test_ready() {
  local repo="$1"
  local cache_path="$2"
  [ -d "$repo/build/libs" ] || ([ -d "$cache_path" ] && find "$cache_path" -name "*.jar" -type f 2>/dev/null | head -1 | grep -q .)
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

provider_parse_stats() {
  local logfile="$1"
  python3 -c "
import re, json

log = open('$logfile').read()
stats = {}

# Gradle test output: N tests completed, N failed
try:
    m = re.search(r'(\d+)\s+tests?\s+completed,\s+(\d+)\s+failed', log)
    if m:
        stats['tests_run'] = int(m.group(1))
        stats['tests_failed'] = int(m.group(2))
except Exception: pass
# Gradle test summary: N tests found / N tests successful / N tests failed
try:
    found = re.search(r'(\d+)\s+tests?\s+found', log)
    failed = re.search(r'(\d+)\s+tests?\s+failed', log)
    skipped = re.search(r'(\d+)\s+tests?\s+skipped', log)
    if found and 'tests_run' not in stats:
        stats['tests_run'] = int(found.group(1))
        stats['tests_failed'] = int(failed.group(1)) if failed else 0
        stats['tests_skipped'] = int(skipped.group(1)) if skipped else 0
except Exception: pass
# BUILD SUCCESSFUL in Ns
try:
    m = re.search(r'BUILD (?:SUCCESSFUL|FAILED) in (\d+)\s*([sm])', log)
    if m:
        t, unit = int(m.group(1)), m.group(2)
        stats['build_time_s'] = t * 60 if unit == 'm' else t
except Exception: pass

try:
    test_results = []
    for m in re.finditer(r'([\w.]+)\s+>\s+(\w+)\(\)\s+(PASSED|FAILED)', log):
        cls = m.group(1)
        method = m.group(2)
        status = 'passed' if m.group(3) == 'PASSED' else 'failed'
        test_results.append({'test_name': f'{cls}.{method}', 'test_class': cls, 'status': status, 'duration_ms': None})
    if test_results:
        if len(test_results) > 500:
            failures = [r for r in test_results if r['status'] == 'failed']
            passed = [r for r in test_results if r['status'] == 'passed']
            test_results = failures + passed[:500 - len(failures)]
        stats['test_results'] = test_results
except Exception: pass

print(json.dumps(stats))
" || echo '{}'
}

provider_rerun_failed_tests_cmd() {
  local repo="$1"
  local build_file="$2"
  local failed_tests_file="$3"
  local tests_flags=""
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    tests_flags="$tests_flags --tests \"$line\""
  done < "$failed_tests_file"
  echo "cd $repo && gradle test $tests_flags"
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
  local build_file="${2:-$repo/build.gradle}"
  echo "gradle -b $build_file dependencies --quiet"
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

provider_needs_jdk() { return 0; }
provider_needs_node() { return 1; }
provider_setup_toolchain() { echo ""; }
provider_configure_settings() { :; }
provider_cache_key_pattern() { echo "**/*.gradle*"; }
provider_accepts_build_flags() { return 0; }
provider_purge_stale() { :; }
provider_warm_dependencies() { :; }
provider_module_exists() { [ -f "$1/build.gradle" ] || [ -f "$1/build.gradle.kts" ]; }

provider_build_flags() {
  local BUILD_MODE="${1:-compile}"
  local FLAGS="--no-daemon"
  if [ "$BUILD_MODE" = "compile" ]; then
    FLAGS="$FLAGS -x test"
  fi
  if [ "${OVERUNITY_SKIP_QUALITY_GATES:-false}" = "true" ]; then
    FLAGS="$FLAGS -x checkstyleMain -x checkstyleTest -x pmdMain -x pmdTest -x spotbugsMain -x spotlessCheck"
  fi
  echo "$FLAGS"
}
