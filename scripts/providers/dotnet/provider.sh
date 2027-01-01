#!/usr/bin/env bash
# .NET/C# build provider for overunity.
#
# Supports multi-repo .NET solutions with NuGet dependency caching.
# Projects can use .csproj, .fsproj, or .sln files.

provider_build_cmd() {
  local repo="$1"
  local build_file="${2:-}"
  if [ -n "$build_file" ]; then
    echo "dotnet build $build_file --configuration Release"
  elif [ -f "$repo/$repo.sln" ]; then
    echo "dotnet build $repo/$repo.sln --configuration Release"
  else
    echo "dotnet build $repo/ --configuration Release"
  fi
}

provider_test_cmd() {
  local repo="$1"
  local build_file="${2:-}"
  if [ -n "$build_file" ]; then
    echo "dotnet test $build_file --configuration Release --no-build"
  elif [ -f "$repo/$repo.sln" ]; then
    echo "dotnet test $repo/$repo.sln --configuration Release --no-build"
  else
    echo "dotnet test $repo/ --configuration Release --no-build"
  fi
}

provider_skip_tests_flag() {
  echo ""
}

provider_check_base_installed() {
  local mod="$1"
  local cache_path="$2"
  [ -d "$cache_path" ] && find "$cache_path" -name "*.nupkg" -type f 2>/dev/null | head -1 | grep -q .
}

provider_check_test_ready() {
  local repo="$1"
  local cache_path="$2"
  [ -d "$repo/bin" ] || ([ -d "$cache_path" ] && find "$cache_path" -name "*.dll" -type f 2>/dev/null | head -1 | grep -q .)
}

provider_build_file() {
  echo "*.csproj"
}

provider_cache_paths() {
  echo "$HOME/.nuget/packages"
}

provider_cache_key_files() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  local files=""
  for mod in $base_modules; do
    for f in "$mod"/*.csproj "$mod"/*.fsproj "$mod"/*.sln; do
      [ -f "$f" ] && files="$files $f"
    done
  done
  echo "$files"
}

provider_artifact_paths() {
  local group="${OVERUNITY_ARTIFACT_GROUP:-}"
  echo "$HOME/.nuget/packages${group:+/$group}"
}

provider_artifact_extensions() {
  echo ".dll .nupkg .xml"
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
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  for mod in $base_modules; do
    if ls "$mod"/*.csproj 1>/dev/null 2>&1 || ls "$mod"/*.sln 1>/dev/null 2>&1; then
      dotnet restore "$mod/"
    fi
  done
}

provider_code_failure_patterns() {
  echo "Build FAILED|error CS|error FS"
}

provider_test_failure_patterns() {
  echo "Failed!|Test Run Failed"
}

provider_parse_stats() {
  local logfile="$1"
  python3 -c "
import re, json

log = open('$logfile').read()
stats = {}

# dotnet test output: Passed! - Failed: N, Passed: N, Skipped: N, Total: N
try:
    m = re.search(r'Total:\s+(\d+)', log)
    passed = re.search(r'Passed:\s+(\d+)', log)
    failed = re.search(r'Failed:\s+(\d+)', log)
    skipped = re.search(r'Skipped:\s+(\d+)', log)
    if m:
        stats['tests_run'] = int(m.group(1))
        stats['tests_failed'] = int(failed.group(1)) if failed else 0
        stats['tests_skipped'] = int(skipped.group(1)) if skipped else 0
except Exception: pass

try:
    test_results = []
    for m in re.finditer(r'^\s+(Passed|Failed)\s+(\S+)\s+\[(\d+)ms\]', log, re.MULTILINE):
        status = 'passed' if m.group(1) == 'Passed' else 'failed'
        test_results.append({'test_name': m.group(2), 'test_class': None, 'status': status, 'duration_ms': int(m.group(3))})
    if test_results:
        if len(test_results) > 500:
            failures = [r for r in test_results if r['status'] == 'failed']
            passed = sorted([r for r in test_results if r['status'] == 'passed'], key=lambda x: x.get('duration_ms') or 0, reverse=True)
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
  local filter=""
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    if [ -z "$filter" ]; then
      filter="FullyQualifiedName=$line"
    else
      filter="$filter|FullyQualifiedName=$line"
    fi
  done < "$failed_tests_file"
  echo "dotnet test $build_file --filter \"$filter\""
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
  if [ -n "$build_file" ] && [ "$build_file" != "$repo/*.csproj" ]; then
    echo "dotnet restore $build_file"
  else
    echo "dotnet restore $repo"
  fi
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
provider_cache_key_pattern() { echo "**/*.csproj"; }
provider_accepts_build_flags() { return 1; }
provider_purge_stale() { :; }
provider_warm_dependencies() { :; }
provider_module_exists() { ls "$1"/*.csproj "$1"/*.sln 2>/dev/null | head -1 > /dev/null; }
