#!/usr/bin/env bash
# npm/TypeScript build provider for overunity.
# See build-template.sh for an example build-cmd script for pnpm workspaces with slicing.

provider_build_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/package.json}"
  echo "npm run build --prefix $(dirname "$build_file")"
}

provider_test_cmd() {
  local repo="$1"
  local build_file="${2:-$repo/package.json}"
  echo "npm test --prefix $(dirname "$build_file")"
}

provider_skip_tests_flag() {
  echo ""
}

provider_check_base_installed() {
  local mod="$1"
  local cache_path="$2"
  [ -d "$mod/node_modules" ]
}

provider_check_test_ready() {
  local repo="$1"
  local cache_path="$2"
  [ -d "$repo/node_modules" ] || [ -d "$repo/dist" ] || find "$repo" -maxdepth 3 -name "dist" -type d -not -path "*/node_modules/*" 2>/dev/null | grep -q .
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

provider_snapshot_before() {
  touch /tmp/overunity-artifact-snapshot.txt
}

provider_collect_artifacts() {
  local staging_dir="$1"
  local repos="$2"
  mkdir -p "$staging_dir"
  for repo in $repos; do
    [ -d "$repo" ] || continue
    # Collect all build output directories (dist/, build/, lib/, standalone/)
    # that appeared or changed after the snapshot, excluding node_modules and target.
    if [ -f /tmp/overunity-artifact-snapshot.txt ]; then
      find "$repo" \( -name "dist" -o -name "build" -o -name "lib" -o -name "standalone" \) -type d -not -path "*/node_modules/*" -not -path "*/target/*" -not -path "*/.git/*" 2>/dev/null | while IFS= read -r out_dir; do
        find "$out_dir" -type f -newer /tmp/overunity-artifact-snapshot.txt 2>/dev/null | while IFS= read -r f; do
          local dest="$staging_dir/$f"
          mkdir -p "$(dirname "$dest")"
          cp "$f" "$dest"
        done
      done
    else
      find "$repo" \( -name "dist" -o -name "build" -o -name "lib" \) -type d -not -path "*/node_modules/*" -not -path "*/target/*" -not -path "*/.git/*" 2>/dev/null | while IFS= read -r out_dir; do
        local dest="$staging_dir/$out_dir"
        mkdir -p "$dest"
        cp -r "$out_dir"/* "$dest/" 2>/dev/null || true
      done
    fi
  done
  # Also collect Maven JARs if Maven builds ran (pnpm Quarkus packages).
  # These third-party deps need to reach the build cache so future runs
  # don't re-download them.
  if [ -f /tmp/overunity-artifact-snapshot.txt ] && [ -d "$HOME/.m2/repository" ]; then
    local m2_new
    m2_new=$(find "$HOME/.m2/repository" -type f -newer /tmp/overunity-artifact-snapshot.txt \( -name "*.jar" -o -name "*.pom" \) 2>/dev/null | wc -l)
    if [ "$m2_new" -gt 0 ]; then
      echo "::notice::Collecting $m2_new new Maven artifacts from pnpm builds"
      find "$HOME/.m2/repository" -type f -newer /tmp/overunity-artifact-snapshot.txt \( -name "*.jar" -o -name "*.pom" \) 2>/dev/null | while IFS= read -r f; do
        local rel="${f#$HOME/.m2/repository/}"
        local dest="$staging_dir/.m2/$rel"
        mkdir -p "$(dirname "$dest")"
        cp "$f" "$dest"
      done
    fi
  fi
}

provider_restore_artifacts() {
  local artifact_dir="$1"
  # Restore build output directories (dist/, build/, lib/, standalone/)
  find "$artifact_dir" \( -name "dist" -o -name "build" -o -name "lib" -o -name "standalone" \) -type d -not -path "*/node_modules/*" -not -path "*/.m2/*" 2>/dev/null | while IFS= read -r out_dir; do
    local rel="${out_dir#$artifact_dir/}"
    if [ -d "$(dirname "$rel")" ]; then
      mkdir -p "$rel"
      cp -r "$out_dir"/* "$rel/" 2>/dev/null || true
    fi
  done
  # Restore Maven JARs from pnpm builds into ~/.m2
  if [ -d "$artifact_dir/.m2" ]; then
    mkdir -p "$HOME/.m2/repository"
    cp -r "$artifact_dir/.m2/"* "$HOME/.m2/repository/" 2>/dev/null || true
  fi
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

provider_parse_stats() {
  local logfile="$1"
  python3 -c "
import re, json

log = open('$logfile').read()
stats = {}

# Jest output: Tests: N passed, N failed, N total
try:
    m = re.search(r'Tests:\s+(?:(\d+)\s+failed,\s+)?(?:(\d+)\s+skipped,\s+)?(?:(\d+)\s+passed,\s+)?(\d+)\s+total', log)
    if m:
        stats['tests_failed'] = int(m.group(1) or 0)
        stats['tests_skipped'] = int(m.group(2) or 0)
        stats['tests_run'] = int(m.group(4) or 0)
# Mocha output: N passing, N failing
except Exception: pass
try:
    passing = re.search(r'(\d+)\s+passing', log)
    failing = re.search(r'(\d+)\s+failing', log)
    if passing and 'tests_run' not in stats:
        stats['tests_run'] = int(passing.group(1)) + int(failing.group(1) if failing else 0)
        stats['tests_failed'] = int(failing.group(1)) if failing else 0
except Exception: pass
# Vitest output: Tests N passed | N failed
try:
    m = re.search(r'Tests\s+(\d+)\s+passed(?:\s*\|\s*(\d+)\s+failed)?', log)
    if m and 'tests_run' not in stats:
        passed = int(m.group(1))
        failed = int(m.group(2) or 0)
        stats['tests_run'] = passed + failed
        stats['tests_failed'] = failed
except Exception: pass

try:
    test_results = []
    for m in re.finditer(r'[✓✔]\s+(.+?)\s+\((\d+)\s*m?s\)', log):
        test_results.append({'test_name': m.group(1).strip(), 'test_class': None, 'status': 'passed', 'duration_ms': int(m.group(2))})
    for m in re.finditer(r'[✕✗×]\s+(.+?)(?:\s+\((\d+)\s*m?s\))?\s*$', log, re.MULTILINE):
        dur = int(m.group(2)) if m.group(2) else None
        test_results.append({'test_name': m.group(1).strip(), 'test_class': None, 'status': 'failed', 'duration_ms': dur})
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
  local pattern=""
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    local escaped
    escaped=$(printf '%s' "$line" | sed 's/[.[\(*+?{|^$)\\]/\\&/g')
    if [ -z "$pattern" ]; then
      pattern="$escaped"
    else
      pattern="$pattern|$escaped"
    fi
  done < "$failed_tests_file"
  echo "cd $repo && npx jest --testNamePattern \"$pattern\""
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
  local build_file="${2:-$repo/package.json}"
  echo "npm ci --prefix $(dirname "$build_file")"
}

provider_publish_artifacts() {
  :
}

provider_publish_metadata() {
  :
}

provider_discover_modules() {
  local repo_dir="${1:-.}"
  local script_dir
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  python3 "$script_dir/discover_modules.py" "$repo_dir" 2>/dev/null || true
}

provider_module_graph() {
  local repo_dir="${1:-.}"
  local script_dir
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  python3 "$script_dir/module_graph.py" "$repo_dir" 2>/dev/null || true
}

provider_generate_slice_file() {
  # For npm/pnpm, slice-assignments.json is sufficient — no aggregator file needed.
  # Return empty; build-level.sh uses provider_slice_flags, not aggregator XML.
  :
}

provider_slice_flags() {
  # Convert comma-separated package paths to pnpm --filter flags.
  # --workspace-concurrency=1 enforces topological order within the slice:
  # without it pnpm may start a package before its dependency's dist/ exists.
  local modules="$1"
  local filters=""
  filters=$(echo "$modules" | tr ',' '\n' | while IFS= read -r pkg; do
    [ -n "$pkg" ] && printf ' --filter "./%s"' "$pkg"
  done)
  echo "--workspace-concurrency=1$filters"
}

provider_preflight_check() {
  :
}

provider_test_setup() {
  local repo="$1"
  if [ -f "$repo/pnpm-lock.yaml" ] || [ -f "$repo/pnpm-workspace.yaml" ]; then
    echo "pnpm install --dir $repo"
  else
    echo "npm ci --prefix $repo"
  fi
}

provider_apply_slice_excludes() {
  local flags="$1"
  local excludes="$2"
  IFS='|' read -ra EXCL_ARRAY <<< "$excludes"
  for excl in "${EXCL_ARRAY[@]}"; do
    [ -n "$excl" ] && flags="$flags --filter \"!$excl\""
  done
  echo "$flags"
}

provider_verify_artifacts() { return 0; }

# ── Setup lifecycle hooks ────────────────────────────────────────

provider_needs_jdk() { return 1; }
provider_needs_node() { return 0; }
provider_setup_toolchain() { echo "corepack enable"; }
provider_configure_settings() { :; }
provider_cache_key_pattern() { echo "**/package-lock.json"; }
provider_accepts_build_flags() { return 1; }
provider_purge_stale() { :; }

provider_module_exists() { [ -f "$1/package.json" ]; }

provider_warm_dependencies() {
  local repos="$1"
  local pipeline_path="${2:-}"
  for repo in $repos; do
    # Init submodule if not checked out
    if [ ! -d "$repo" ] && [ -f .gitmodules ] && grep -q "$repo" .gitmodules 2>/dev/null; then
      echo "::notice::Checking out submodule $repo for warming"
      git submodule update --init --depth 1 "$repo" 2>&1 | tail -1 || true
    fi
    [ -d "$repo" ] || continue

    # Install npm/pnpm dependencies. --ignore-scripts creates symlinks
    # without running hooks (fast). The bootstrap chain below handles
    # POM generation separately.
    if [ -f "$repo/package.json" ]; then
      echo "::notice::Warming npm/pnpm for $repo"
      if [ -f "$repo/pnpm-lock.yaml" ] || [ -f "$repo/pnpm-workspace.yaml" ]; then
        (cd "$repo" && corepack enable pnpm 2>/dev/null && pnpm install --ignore-scripts 2>/dev/null || true)
      elif [ -f "$repo/yarn.lock" ]; then
        (cd "$repo" && corepack enable && yarn install --immutable 2>/dev/null || yarn install 2>/dev/null || true)
      elif [ -f "$repo/package-lock.json" ]; then
        (cd "$repo" && npm ci 2>/dev/null || npm install 2>/dev/null || true)
      else
        (cd "$repo" && npm install 2>/dev/null || true)
      fi
    fi

    # Auto-discover Maven POMs inside npm/pnpm packages.
    # These packages run standalone mvn builds (deploy, Quarkus augmentation).
    # Their Maven PLUGIN deps must be in the warm cache (blocked mirror in levels
    # prevents downloading). Project deps come from L1 artifacts, not warm cache.
    #
    # Bootstrap chain: pom.xml.template → install.js generates pom.xml → install to ~/.m2
    # install.js needs @kie-tools-scripts/build-env compiled first.
    local maven_base_pom="$repo/packages/maven-base/pom.xml"
    if [ -f "$repo/packages/maven-base/pom.xml.template" ] && [ ! -f "$maven_base_pom" ]; then
      echo "::notice::Bootstrapping maven-base POM from template"
      local build_env_dir="$repo/scripts/build-env"
      if [ -d "$build_env_dir" ] && [ ! -d "$build_env_dir/dist" ]; then
        (cd "$build_env_dir" && npx rimraf dist && npx tsc -p tsconfig.json 2>/dev/null) || true
      fi
      (cd "$repo/packages/maven-base" && cp pom.xml.template pom.xml && node install.js 2>/dev/null) || true
      if [ -f "$maven_base_pom" ]; then
        echo "::notice::Installing maven-base and resolving its plugins"
        # Extract version properties from the generated POM (set by install.js)
        local warm_props="-Drevision=0.0.1"
        local kogito_ver
        kogito_ver=$(grep -oP '<version.org.kie.kogito>\K[^<]+' "$maven_base_pom" 2>/dev/null)
        [ -n "$kogito_ver" ] && warm_props="$warm_props -Dversion.org.kie.kogito=$kogito_ver"
        local quarkus_ver
        quarkus_ver=$(grep -oP '<version.quarkus>\K[^<]+' "$maven_base_pom" 2>/dev/null || grep -oP '<version\.quarkus>\K[^<]+' "$maven_base_pom" 2>/dev/null)
        [ -n "$quarkus_ver" ] && warm_props="$warm_props -Dversion.quarkus=$quarkus_ver"
        mvn install -f "$maven_base_pom" $warm_props -N --batch-mode -ntp 2>/dev/null || true
        mvn dependency:go-offline -fae -f "$maven_base_pom" $warm_props --batch-mode -ntp 2>/dev/null || true
        # Pre-download Maven distribution for wrapper plugin (reads version from env config)
        local mvn_version
        mvn_version=$(node -e "try{console.log(require('$repo/packages/maven-base/env').env.mvnw.mavenVersion)}catch(e){}" 2>/dev/null)
        if [ -n "$mvn_version" ]; then
          local wrapper_dest="$HOME/.m2/wrapper/dists/apache-maven-$mvn_version-bin"
          if [ ! -d "$wrapper_dest" ]; then
            echo "::notice::Pre-downloading Maven $mvn_version distribution for wrapper"
            mkdir -p "$wrapper_dest"
            curl -sfL "https://archive.apache.org/dist/maven/maven-3/$mvn_version/binaries/apache-maven-$mvn_version-bin.zip" -o "$wrapper_dest/apache-maven-$mvn_version-bin.zip" 2>/dev/null || echo "::warning::Failed to download Maven $mvn_version distribution"
          fi
        fi
        # resolve-plugins on ALL pnpm Maven POMs
        find "$repo" -name "pom.xml" -not -path "*/node_modules/*" -not -path "*/target/*" -not -path "*/.git/*" 2>/dev/null | while IFS= read -r pom; do
          local pom_dir
          pom_dir=$(dirname "$pom")
          if [ -f "$pom_dir/package.json" ]; then
            mvn dependency:resolve-plugins -f "$pom" $warm_props --batch-mode -ntp -q 2>/dev/null || true
          fi
        done
      fi
    fi
  done
}
