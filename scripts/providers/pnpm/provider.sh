#!/usr/bin/env bash
# pnpm workspace build provider for overunity.
# Supports pnpm workspaces with optional turbo acceleration.
# If turbo.json exists at the workspace root, build/test commands use turbo.

_pnpm_workspace_root() {
  local build_file="$1"
  dirname "$build_file"
}

_pnpm_has_turbo() {
  local dir="$1"
  [ -f "$dir/turbo.json" ]
}

provider_build_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/package.json}"
  local dir; dir="$(_pnpm_workspace_root "$build_file")"
  if _pnpm_has_turbo "$dir"; then
    echo "turbo run build --cwd $dir"
  elif python3 -c "import json,sys; p=json.load(open('$dir/package.json')); sys.exit(0 if 'build' in p.get('scripts',{}) else 1)" 2>/dev/null; then
    echo "pnpm -C $dir run build"
  else
    # No root build script — run build recursively across all workspace packages
    echo "pnpm -C $dir run --recursive build"
  fi
}

provider_test_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/package.json}"
  local dir; dir="$(_pnpm_workspace_root "$build_file")"
  if _pnpm_has_turbo "$dir"; then
    echo "turbo run test --cwd $dir"
  else
    echo "pnpm -C $dir test"
  fi
}

provider_skip_tests_flag() {
  echo ""
}

provider_build_file() {
  echo "package.json"
}

provider_cache_paths() {
  # pnpm content-addressable store; also cache node_modules for workspace
  echo "$HOME/.local/share/pnpm/store $HOME/.pnpm-store"
}

provider_cache_key_files() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  local files=""
  for mod in $base_modules; do
    [ -f "$mod/pnpm-lock.yaml" ] && files="$files $mod/pnpm-lock.yaml"
  done
  echo "$files"
}

provider_artifact_paths() {
  local group="${OVERUNITY_ARTIFACT_GROUP:-}"
  echo "${group:-.pnpm-artifacts}"
}

provider_artifact_extensions() {
  echo ".tgz .js .mjs .cjs .d.ts .d.mts"
}

provider_validate_artifacts() {
  :
}

provider_install_base() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  for mod in $base_modules; do
    [ -f "$mod/package.json" ] && pnpm install --dir "$mod" --frozen-lockfile 2>/dev/null || true
  done
}

provider_code_failure_patterns() {
  echo "error TS|ERR!|SyntaxError|Error:|ENOENT|Build failed"
}

provider_test_failure_patterns() {
  echo "FAIL|Tests:.*failed|failing|ERROR:"
}

provider_check_base_installed() {
  local mod="$1"
  [ -d "$mod/node_modules" ]
}

provider_check_base_cached() {
  return 0
}

provider_check_test_ready() {
  local repo="$1"
  [ -d "$repo/node_modules" ] || [ -d "$repo/dist" ]
}

provider_clear_resolution_cache() {
  :
}

provider_warm_cache_init() {
  echo ""
}

provider_warm_cache_repo() {
  local repo="$1"
  local build_file="${2:-$repo/package.json}"
  local dir; dir="$(_pnpm_workspace_root "$build_file")"
  echo "pnpm -C $dir install --frozen-lockfile"
}

provider_publish_artifacts() {
  :
}

provider_publish_metadata() {
  :
}

# Discover workspace packages from pnpm-workspace.yaml (or package.json workspaces field)
provider_discover_modules() {
  local repo_dir="$1"
  python3 - "$repo_dir" << 'PYEOF'
import os, glob, sys

repo_dir = sys.argv[1]
patterns = []

ws_file = os.path.join(repo_dir, 'pnpm-workspace.yaml')
if os.path.isfile(ws_file):
    try:
        import yaml
        ws = yaml.safe_load(open(ws_file)) or {}
        patterns = ws.get('packages', [])
    except ImportError:
        import re
        content = open(ws_file).read()
        # Parse simple YAML list without pyyaml
        patterns = re.findall(r"^\s*-\s+['\"]?([^'\"#\n]+?)['\"]?\s*$", content, re.MULTILINE)
else:
    import json
    pkg_file = os.path.join(repo_dir, 'package.json')
    if os.path.isfile(pkg_file):
        pkg = json.load(open(pkg_file))
        ws = pkg.get('workspaces', [])
        patterns = ws if isinstance(ws, list) else ws.get('packages', [])

for pattern in patterns:
    pattern = pattern.strip()
    if not pattern:
        continue
    for path in sorted(glob.glob(os.path.join(repo_dir, pattern))):
        if os.path.isdir(path) and os.path.isfile(os.path.join(path, 'package.json')):
            print(os.path.relpath(path, repo_dir))
PYEOF
}

# Build intra-workspace dependency graph using package.json dependencies
provider_module_graph() {
  local repo_dir="$1"
  python3 - "$repo_dir" << 'PYEOF'
import os, json, sys

repo_dir = sys.argv[1]
name_to_dir = {}
pkg_entries = []

for root, dirs, files in os.walk(repo_dir):
    dirs[:] = [d for d in dirs if d not in ('node_modules', '.git', 'dist', 'build') and not d.startswith('.')]
    if 'package.json' in files and root != repo_dir:
        try:
            pkg = json.load(open(os.path.join(root, 'package.json')))
            name = pkg.get('name')
            if name:
                rel = os.path.relpath(root, repo_dir)
                name_to_dir[name] = rel
                pkg_entries.append((rel, pkg))
        except Exception:
            pass

for rel_dir, pkg in pkg_entries:
    all_deps = {**pkg.get('dependencies', {}), **pkg.get('devDependencies', {}), **pkg.get('peerDependencies', {})}
    local_deps = [name_to_dir[d] for d in all_deps if d in name_to_dir and name_to_dir[d] != rel_dir]
    print(rel_dir + '\t' + ','.join(local_deps))
PYEOF
}

# pnpm slicing uses --filter flags, not aggregator files.
# Emit a shell script that runs pnpm with the right filter list.
provider_generate_slice_file() {
  local artifact_id="$1"
  local name="$2"
  local modules_file="$3"
  local repo_dir="$4"
  # Build a pnpm --filter chain from the module list
  local filters=""
  while IFS= read -r mod; do
    [ -z "$mod" ] && continue
    # pnpm filter uses package name, not directory — look it up
    local pkg_json="$repo_dir/$mod/package.json"
    if [ -f "$pkg_json" ]; then
      local pkg_name
      pkg_name="$(python3 -c "import json; print(json.load(open('$pkg_json')).get('name',''))" 2>/dev/null)"
      [ -n "$pkg_name" ] && filters="$filters --filter $pkg_name"
    fi
  done < "$modules_file"
  printf '#!/usr/bin/env bash\n# Slice: %s\npnpm run build %s\n' "$name" "$filters"
}

provider_verify_artifacts() {
  return 0
}

provider_parse_stats() {
  local logfile="$1"
  python3 - "$logfile" << 'PYEOF'
import re, json, sys

log = open(sys.argv[1]).read()
stats = {}

# Jest/Vitest: "Tests: N failed, N passed, N total"
try:
    m = re.search(r'Tests:\s+(?:(\d+)\s+failed,\s+)?(?:(\d+)\s+skipped,\s+)?(?:(\d+)\s+passed,\s+)?(\d+)\s+total', log)
    if m:
        stats['tests_failed'] = int(m.group(1) or 0)
        stats['tests_skipped'] = int(m.group(2) or 0)
        stats['tests_run'] = int(m.group(4) or 0)
except Exception:
    pass

# turbo: "Tasks: N successful, N total"
try:
    m = re.search(r'Tasks:\s+(\d+)\s+successful(?:,\s+(\d+)\s+total)?', log)
    if m:
        stats['modules'] = int(m.group(1))
except Exception:
    pass

print(json.dumps(stats))
PYEOF
}

provider_rerun_failed_tests_cmd() {
  local repo="$1"
  local build_file="$2"
  local failed_tests_file="$3"
  local dir; dir="$(_pnpm_workspace_root "$build_file")"
  local pattern=""
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    local escaped
    escaped=$(printf '%s' "$line" | sed 's/[.[\(*+?{|^$)\\]/\\&/g')
    [ -z "$pattern" ] && pattern="$escaped" || pattern="$pattern|$escaped"
  done < "$failed_tests_file"
  echo "pnpm -C $dir test -- --testNamePattern \"$pattern\""
}
