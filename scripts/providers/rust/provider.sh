#!/usr/bin/env bash
# Rust/Cargo build provider for overunity.

provider_build_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/Cargo.toml}"
  echo "cargo build --manifest-path $build_file"
}

provider_test_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/Cargo.toml}"
  echo "cargo test --manifest-path $build_file"
}

provider_skip_tests_flag() {
  echo ""
}

provider_check_base_installed() {
  local mod="$1"
  local cache_path="$2"
  [ -d "$mod/target" ]
}

provider_check_test_ready() {
  local repo="$1"
  local cache_path="$2"
  [ -d "$repo/target/debug" ] || [ -d "$repo/target/release" ]
}

provider_build_file() {
  echo "Cargo.toml"
}

provider_cache_paths() {
  echo "$HOME/.cargo/registry $HOME/.cargo/git target"
}

provider_cache_key_files() {
  echo "Cargo.lock"
}

provider_artifact_paths() {
  echo "target/release"
}

provider_artifact_extensions() {
  echo ".rlib .so .dylib"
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
  echo "error\[E"
}

provider_test_failure_patterns() {
  echo "test result: FAILED|failures:"
}

provider_parse_stats() {
  local logfile="$1"
  python3 -c "
import re, json

log = open('$logfile').read()
stats = {}

# cargo test output: test result: ok. N passed; N failed; N ignored
try:
    m = re.search(r'test result: \w+\.\s+(\d+)\s+passed;\s+(\d+)\s+failed;\s+(\d+)\s+ignored', log)
    if m:
        stats['tests_run'] = int(m.group(1)) + int(m.group(2)) + int(m.group(3))
        stats['tests_failed'] = int(m.group(2))
        stats['tests_skipped'] = int(m.group(3))
except Exception: pass
# Compilation warnings: warning[...]
try:
    stats['compilation_warnings'] = len(re.findall(r'^warning\[', log, re.MULTILINE))
except Exception: pass

try:
    test_results = []
    for m in re.finditer(r'^test\s+([\w:]+)\s+\.\.\.\s+(ok|FAILED|ignored)', log, re.MULTILINE):
        name = m.group(1)
        raw_status = m.group(2)
        status = 'passed' if raw_status == 'ok' else ('skipped' if raw_status == 'ignored' else 'failed')
        test_results.append({'test_name': name, 'test_class': None, 'status': status, 'duration_ms': None})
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
  local test_names=""
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    test_names="$test_names $line"
  done < "$failed_tests_file"
  echo "cd $repo && cargo test --exact $test_names"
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
  local build_file="${2:-$repo/Cargo.toml}"
  echo "cargo fetch --manifest-path $build_file"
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
provider_cache_key_pattern() { echo "**/Cargo.lock"; }
provider_accepts_build_flags() { return 1; }
provider_purge_stale() { :; }
provider_warm_dependencies() { :; }
provider_module_exists() { [ -f "$1/Cargo.toml" ]; }
