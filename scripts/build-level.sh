#!/usr/bin/env bash
# build-level.sh — build steps for a pipeline level.
#
# Called by reactor.yml instead of the composite action (which can't be
# referenced cross-repo from a reusable workflow).
#
# Handles: submodule init, provider resolution, base module cache
# verification, build, artifact collection.
#
# The caller (reactor.yml) handles the `uses:` steps (setup-java,
# cache, download-artifact, upload-artifact) since those require
# GitHub Actions context.
#
# Usage:
#   bash .overunity/scripts/build-level.sh \
#     --repos "engine work" \
#     --name "engine" \
#     --level "L3" \
#     --provider "maven" \
#     --base-modules "parent platform" \
#     --artifact-group "io/myorg" \
#     --cache-path "~/.m2/repository" \
#     --scripts-path ".overunity/scripts" \
#     --build-mode "compile" \
#     --build-flags "--batch-mode -ntp" \
#     --build-args "" \
#     --build-extra "" \
#     --test-only "false" \
#     --skip-tests "false" \
#     [--submodule-depth "50"] \
#     [--build-file-overrides '{}']

set -euo pipefail

# Parse args
while [ $# -gt 0 ]; do
  case "$1" in
    --repos) REPOS="$2"; shift 2 ;;
    --name) NAME="$2"; shift 2 ;;
    --level) LEVEL="$2"; shift 2 ;;
    --provider) PROVIDER="$2"; shift 2 ;;
    --base-modules) BASE_MODULES="$2"; shift 2 ;;
    --artifact-group) ARTIFACT_GROUP="$2"; shift 2 ;;
    --cache-path) CACHE_PATH="$2"; shift 2 ;;
    --scripts-path) SCRIPTS_PATH="$2"; shift 2 ;;
    --build-mode) BUILD_MODE="$2"; shift 2 ;;
    --build-flags) BUILD_FLAGS="$2"; shift 2 ;;
    --build-args) BUILD_ARGS="$2"; shift 2 ;;
    --build-extra) BUILD_EXTRA="$2"; shift 2 ;;
    --test-only) TEST_ONLY="$2"; shift 2 ;;
    --skip-tests) SKIP_TESTS="$2"; shift 2 ;;
    --submodule-depth) SUBMODULE_DEPTH="$2"; shift 2 ;;
    --slice-label) SLICE_LABEL="$2"; shift 2 ;;
    *) echo "Unknown arg: $1"; exit 1 ;;
  esac
done

CACHE_PATH="${CACHE_PATH/#\~/$HOME}"
if [ "$BUILD_MODE" = "compile" ]; then
  SUBMODULE_DEPTH="1"
else
  SUBMODULE_DEPTH="${SUBMODULE_DEPTH:-50}"
fi
BUILD_FILE_OVERRIDES="$OVERUNITY_BUILD_FILE_OVERRIDES"
if [ -z "$BUILD_FILE_OVERRIDES" ]; then BUILD_FILE_OVERRIDES="{}"; fi
if [ -z "$OVERUNITY_BUILD_CMD_OVERRIDES" ]; then BUILD_CMD_OVERRIDES="{}"; else BUILD_CMD_OVERRIDES="$OVERUNITY_BUILD_CMD_OVERRIDES"; fi
if [ -z "$OVERUNITY_TEST_CMD_OVERRIDES" ]; then TEST_CMD_OVERRIDES="{}"; else TEST_CMD_OVERRIDES="$OVERUNITY_TEST_CMD_OVERRIDES"; fi

# Timing breakdown — capture wall-clock seconds at each lifecycle boundary
TIMING_LEVEL_START=$(date +%s)

# Export for scripts
export OVERUNITY_ARTIFACT_GROUP="${ARTIFACT_GROUP:-}"
export OVERUNITY_CACHE_PATH="$CACHE_PATH"
export OVERUNITY_BUILD_PROVIDER="$PROVIDER"
# Build flags (e.g. -DskipTests) are maven/gradle-specific — clear for other providers
case "$PROVIDER" in
  maven|gradle) export OVERUNITY_BUILD_FLAGS="$BUILD_FLAGS" ;;
  *)            export OVERUNITY_BUILD_FLAGS="" ;;
esac
export OVERUNITY_BUILD_EXTRA="$BUILD_ARGS"
export OVERUNITY_TEST_ONLY="${TEST_ONLY:-false}"
# Build scripts see compile/test, never full. The pipeline-level build_mode=full
# controls which LEVELS run structurally — build scripts in compile levels should
# always build, regardless of whether the pipeline also runs test levels.
if [ "${TEST_ONLY:-false}" = "true" ]; then
  export OVERUNITY_BUILD_MODE="test"
else
  export OVERUNITY_BUILD_MODE="compile"
fi
if [ "$BUILD_FILE_OVERRIDES" != "{}" ] && [ "$(echo $REPOS | wc -w)" -eq 1 ]; then
  REPO_KEY=$(echo $REPOS | xargs)
  echo "::notice::Build-file override: JSON=$BUILD_FILE_OVERRIDES REPO_KEY=$REPO_KEY"
  CUSTOM_BF=$(BUILD_FILE_JSON="$BUILD_FILE_OVERRIDES" REPO="$REPO_KEY" python3 -c 'import json,os; d=json.loads(os.environ["BUILD_FILE_JSON"]); print(d.get(os.environ["REPO"],""))' 2>&1 || true)
  echo "::notice::Build-file resolved: CUSTOM_BF=$CUSTOM_BF"
  if [ -n "$CUSTOM_BF" ] && [[ ! "$CUSTOM_BF" == *"Traceback"* ]]; then
    export OVERUNITY_BUILD_FILE="$CUSTOM_BF"
    echo "::notice::Custom build file: $CUSTOM_BF (from overunity.yaml)"
  fi
fi

# Source provider
source "$SCRIPTS_PATH/providers/$PROVIDER/provider.sh"

# Init submodules (skip if no .gitmodules — not a submodule repo)
if [ "$BUILD_MODE" != "dry" ] && [ -f .gitmodules ]; then
  SUBMODULE_ARGS="$REPOS"
  SUBMODULE_ARGS=$(echo "$SUBMODULE_ARGS" | xargs)
  if [ -n "$SUBMODULE_ARGS" ]; then
    git submodule update --init --depth="$SUBMODULE_DEPTH" $SUBMODULE_ARGS
  fi
fi

# Run artifact-install: copy L0 Maven artifacts to custom target paths
# Done AFTER submodule checkout so targets inside submodule dirs are valid
if [ "$BUILD_MODE" != "dry" ] && [ -f /tmp/overunity-artifact-install.json ]; then
  python3 - << 'PYEOF'
import json, os, shutil, sys

config_file = '/tmp/overunity-artifact-install.json'
try:
    with open(config_file) as f:
        installs = json.load(f)
except Exception as e:
    print(f'artifact-install: could not read config: {e}')
    sys.exit(0)

if not installs:
    sys.exit(0)

m2_base = os.path.expanduser('~/.m2/repository')
for install in installs:
    filter_path = install.get('filter', '').strip('/')
    target = install.get('target', '')
    if not filter_path or not target:
        continue
    src = os.path.join(m2_base, filter_path)
    if os.path.isdir(src):
        os.makedirs(target, exist_ok=True)
        shutil.copytree(src, target, dirs_exist_ok=True)
        jar_count = sum(1 for _, _, files in os.walk(target) for f in files if f.endswith('.jar'))
        print(f'artifact-install: {filter_path} -> {target} ({jar_count} jars)')
    else:
        print(f'artifact-install: WARNING {src} not found (L0 artifacts not in ~/.m2)')
PYEOF
fi

# Verify base module artifacts are in cache (built by prepare job, downloaded by workflow)
if [ "$BUILD_MODE" != "dry" ] && [ -n "$BASE_MODULES" ]; then
  export OVERUNITY_BASE_MODULES="$BASE_MODULES"
  if ! provider_check_base_cached "$CACHE_PATH" "$ARTIFACT_GROUP"; then
    echo "::error::[$LEVEL] Base module artifacts missing from cache. The prepare job may have failed or artifacts were not downloaded."
    exit 1
  fi
fi

# Deep artifact validation — opt-in diagnostic mode only
# Magic byte checks in verify-artifacts.sh and validate-cache.sh cover the hot path
if [ "$BUILD_MODE" != "dry" ] && [ "${OVERUNITY_DEEP_VALIDATE:-}" = "true" ]; then
  ARTIFACT_PATH="$CACHE_PATH${ARTIFACT_GROUP:+/$ARTIFACT_GROUP}"
  if [ -d "$ARTIFACT_PATH" ]; then
    provider_validate_artifacts "$ARTIFACT_PATH"
  fi
fi

# Pre-test artifact validation
if [ "$TEST_ONLY" = "true" ]; then
  for repo in $REPOS; do
    if ! provider_check_test_ready "$repo" "$CACHE_PATH"; then
      echo "::error::[$LEVEL] No compiled artifacts found for '$repo'. Run a compile build first."
      exit 1
    fi
  done
fi

# Clear resolution cache before build to prevent 429 cascades
if [ "$BUILD_MODE" != "dry" ]; then
  provider_clear_resolution_cache
fi

TIMING_SETUP_END=$(date +%s)

# Purge stale casehub SNAPSHOTs for repos at this level before the diff snapshot.
# Ensures artifact collection captures fresh builds, not stale warm-cache copies.
# Skip for test-only jobs — they use pre-compiled artifacts from the compile level.
if [ "$BUILD_MODE" != "dry" ] && [ -n "$ARTIFACT_GROUP" ] && [ "$TEST_ONLY" != "true" ]; then
  bash "$SCRIPTS_PATH/purge-level-snapshots.sh" "$CACHE_PATH/$ARTIFACT_GROUP" $REPOS
fi

# Snapshot marker for artifact collection — files newer than this are build products
touch /tmp/m2-snapshot.txt

# Build
ARTIFACT_PATH="$CACHE_PATH${ARTIFACT_GROUP:+/$ARTIFACT_GROUP}"
# Sweep path for artifact collection — broader than ARTIFACT_PATH for multi-group projects.
# artifact-sweep-path: org captures org/kie + org/jbpm + org/drools + org/optaplanner.
# Defaults to ARTIFACT_PATH when not set (single-group projects).
SWEEP_PATH="${OVERUNITY_ARTIFACT_SWEEP_PATH:-}"
if [ -n "$SWEEP_PATH" ] && [ "$SWEEP_PATH" != "$ARTIFACT_GROUP" ]; then
  ARTIFACT_SWEEP="$CACHE_PATH/$SWEEP_PATH"
else
  ARTIFACT_SWEEP="$ARTIFACT_PATH"
fi
SKIP_FLAG=""
if [ "$BUILD_MODE" = "compile" ]; then
  SKIP_FLAG="$(provider_skip_tests_flag)"
fi
if [ "$SKIP_TESTS" = "true" ]; then
  SKIP_FLAG="$(provider_skip_tests_flag)"
fi

BUILD_FILE="$(provider_build_file)" || { echo "::error::provider must implement provider_build_file"; exit 1; }

# Slice mode: use main pom.xml with -pl {base+slice modules} from slice-assignments.json.
# Using main pom.xml (not aggregator XML) preserves the full Maven reactor context so
# SNAPSHOT BOM imports (kie-core-bom:999-SNAPSHOT etc.) resolve from disk, not the local repo.
if [ -n "${SLICE_LABEL:-}" ]; then
  REPO_DIR=$(echo "$REPOS" | awk '{print $1}')
  ASSIGNMENTS="build/slice-assignments.json"
  if [ ! -f "$ASSIGNMENTS" ]; then
    echo "::error::Slice assignments not found: $ASSIGNMENTS (was slice-plan artifact downloaded to build/?)"
    exit 1
  fi
  SLICE_DATA=$(python3 -c "
import json, sys
data = json.load(open('$ASSIGNMENTS'))
label = '$SLICE_LABEL'
for item in data:
    if item.get('level') == '$LEVEL':
        base = list(item.get('base', []))
        slices = list(item.get('slices', {}).get(label, []))
        excludes = list(item.get('slice_excludes', []))
        print(','.join(base + slices))
        print('|'.join(excludes))
        sys.exit(0)
print('')
print('')
" 2>/dev/null || true)
  SLICE_MODULES=$(echo "$SLICE_DATA" | head -1)
  SLICE_EXCLUDES=$(echo "$SLICE_DATA" | tail -1)
  if [ -z "$SLICE_MODULES" ]; then
    echo "::warning::No modules found for slice $SLICE_LABEL at level $LEVEL — empty slice, skipping"
    exit 0
  fi
  SLICE_COUNT=$(echo "$SLICE_MODULES" | tr ',' '\n' | wc -l)
  if [ "$TEST_ONLY" = "true" ] && declare -f provider_test_slice_flags > /dev/null 2>&1; then
    SLICE_FLAGS=$(provider_test_slice_flags "$SLICE_MODULES")
  else
    SLICE_FLAGS=$(provider_slice_flags "$SLICE_MODULES")
  fi
  if [ -n "$SLICE_EXCLUDES" ]; then
    EXCLUDE_FLAGS=""
    IFS='|' read -ra EXCL_ARRAY <<< "$SLICE_EXCLUDES"
    for excl in "${EXCL_ARRAY[@]}"; do
      [ -n "$excl" ] && SLICE_FLAGS="$SLICE_FLAGS --filter \"!$excl\""
    done
    echo "::notice::Slice excludes: $SLICE_EXCLUDES"
  fi
  echo "::notice::Slice mode: label=$SLICE_LABEL, $SLICE_COUNT modules, flags: $SLICE_FLAGS"
  BUILD_EXTRA="${BUILD_EXTRA:+$BUILD_EXTRA }$SLICE_FLAGS"
  export OVERUNITY_SLICE_MODE=true
  export OVERUNITY_SLICE_LABEL="$SLICE_LABEL"
  export OVERUNITY_SLICE_FILTERS="$SLICE_FLAGS"
fi

REPO_COUNT=$(echo $REPOS | wc -w)

TIMING_BUILD_START=$(date +%s)

if [ "$TEST_ONLY" = "true" ] && [ "$BUILD_MODE" != "dry" ]; then
  BATCH="["
  FIRST=true
  for repo in $REPOS; do
    if [ "$FIRST" = true ]; then FIRST=false; else BATCH="$BATCH,"; fi
    BATCH="$BATCH{\"name\":\"$repo\",\"test_status\":\"in_progress\",\"test_started\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"}"
  done
  BATCH="$BATCH]"
  bash "$SCRIPTS_PATH/update-progress.sh" phase-batch "$BATCH" 2>/dev/null || true
fi

rm -f /tmp/phase-result-*.json

cleanup_deferred() {
  local file_count=0
  BATCH="["
  FIRST=true
  for f in /tmp/phase-result-*.json; do
    [ -f "$f" ] || continue
    file_count=$((file_count + 1))
    if [ "$FIRST" = true ]; then FIRST=false; else BATCH="$BATCH,"; fi
    BATCH="$BATCH$(cat "$f")"
  done
  BATCH="$BATCH]"
  echo "::notice::[deferred] found $file_count phase result files, batch=${#BATCH} bytes"
  if [ "$BATCH" != "[]" ]; then
    # dashboard_write_phases now returns 200 for stale skips and genuine writes alike.
    # Non-200 is a real infra failure. The '|| true' is gone — failures are visible.
    if bash "$SCRIPTS_PATH/update-progress.sh" phase-batch "$BATCH"; then
      echo "::notice::[deferred] batch update sent"
      # Self-healing resend: multiple level jobs finishing simultaneously race to write
      # the same KV key. The last writer wins — earlier writes are silently lost, leaving
      # phases with no compile/test data or stuck test_status:in_progress.
      # Wait 15s for concurrent writes to settle, then resend. The resend is a safe
      # merge (fromKV:true in the worker): it reads the full current state (including
      # all concurrent writes), merges only THIS job's phases, and writes back.
      # This fills any gap without overwriting anyone else's data.
      sleep 15
      if bash "$SCRIPTS_PATH/update-progress.sh" phase-batch "$BATCH"; then
        echo "::notice::[deferred] self-heal resend complete"
      else
        echo "::warning::[deferred] self-heal resend failed — data may be incomplete"
      fi
    else
      echo "::error::[deferred] batch dashboard update failed — phase data may be missing from the dashboard"
    fi
  else
    echo "::notice::[deferred] no deferred results to send"
  fi
}
trap cleanup_deferred EXIT

# Strip stale module exclusions — modules that no longer exist in the repo
if echo "$BUILD_EXTRA" | grep -q '\-pl !'; then
  CLEANED_EXTRA=""
  for arg in $BUILD_EXTRA; do
    if echo "$arg" | grep -q '^!'; then
      MOD="${arg#!}"
      REPO_DIR=$(echo $REPOS | awk '{print $1}')
      if [ -f "$REPO_DIR/$MOD/$BUILD_FILE" ] || [ -f "$MOD/$BUILD_FILE" ]; then
        CLEANED_EXTRA="$CLEANED_EXTRA $arg"
      else
        echo "::notice::Stripped stale exclusion: $MOD (module no longer exists)"
      fi
    else
      CLEANED_EXTRA="$CLEANED_EXTRA $arg"
    fi
  done
  BUILD_EXTRA="$CLEANED_EXTRA"
fi

for repo in $REPOS; do
  BF="$repo/$BUILD_FILE"
  if [ "$BUILD_FILE_OVERRIDES" != "{}" ]; then
    OVERRIDE=$(echo "$BUILD_FILE_OVERRIDES" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('$repo',''))" 2>/dev/null || true)
    if [ -n "$OVERRIDE" ]; then BF="$OVERRIDE"; fi
  fi

  PHASE_NAME="$repo"
  if [ "$REPO_COUNT" -eq 1 ] && [ "$NAME" != "$repo" ]; then
    PHASE_NAME="$NAME"
  fi

  export OVERUNITY_REPO="$repo"
  export OVERUNITY_BUILD_FILE="$BF"

  if [ "$TEST_ONLY" = "true" ]; then
    BUILD_CMD=$(provider_test_cmd "$repo" "$BF")
    SKIP_FLAG=""
  else
    BUILD_CMD=$(provider_build_cmd "$repo" "$BF")
  fi

  # Check for per-repo build-cmd override (may contain && so must use bash -c)
  CUSTOM_CMD=""
  if [ "$TEST_ONLY" = "true" ]; then
    CUSTOM_CMD=$(BUILD_CMD_JSON="$TEST_CMD_OVERRIDES" REPO="$repo" python3 -c 'import json,os; d=json.loads(os.environ["BUILD_CMD_JSON"]); print(d.get(os.environ["REPO"],""))' 2>/dev/null || true)
  else
    CUSTOM_CMD=$(BUILD_CMD_JSON="$BUILD_CMD_OVERRIDES" REPO="$repo" python3 -c 'import json,os; d=json.loads(os.environ["BUILD_CMD_JSON"]); print(d.get(os.environ["REPO"],""))' 2>/dev/null || true)
  fi

  if [ -n "$CUSTOM_CMD" ]; then
    echo "::notice::[$repo] Using build-cmd override"
    bash "$SCRIPTS_PATH/run-with-progress.sh" --defer-result "$PHASE_NAME" bash -c "$CUSTOM_CMD $BUILD_EXTRA"
  else
    bash "$SCRIPTS_PATH/run-with-progress.sh" --defer-result "$PHASE_NAME" $BUILD_CMD $SKIP_FLAG $OVERUNITY_BUILD_FLAGS $OVERUNITY_BUILD_EXTRA $BUILD_EXTRA
  fi
done

TIMING_BUILD_END=$(date +%s)

# Collect built artifacts — prefix matching (reliable) + snapshot sweep (irregular names)
# Only Maven/Gradle providers produce JARs worth uploading. pnpm/npm providers
# download Maven artifacts from previous levels but don't modify them — uploading
# them back is a pure round-trip (2.2 GB × N slices = wasted bandwidth).
PRODUCES_M2_ARTIFACTS=true
case "$PROVIDER" in
  npm|pnpm) PRODUCES_M2_ARTIFACTS=false ;;
esac
if [ "$TEST_ONLY" != "true" ] && [ "$PRODUCES_M2_ARTIFACTS" = "true" ]; then
  mkdir -p /tmp/m2-upload
  for repo in $REPOS; do
    if [ "$repo" = "." ]; then
      continue
    fi
    for prefix in "${ARTIFACT_GROUP##*/}-${repo}" "${repo}"; do
      for dir in "$ARTIFACT_PATH"/${prefix}*/; do
        [ -d "$dir" ] || continue
        rel="${dir#$ARTIFACT_PATH/}"
        cp -r "$dir" "/tmp/m2-upload/$rel"
      done
    done
  done
  # Collect all files from ARTIFACT_PATH unconditionally.
  # artifact-group is excluded from the warm cache, so ARTIFACT_PATH starts empty
  # on each runner. Everything there after the build was installed this run.
  # This correctly captures artifacts with reproducible build timestamps
  # (project.build.outputTimestamp sets archive entry times, not filesystem mtime,
  # but some Maven plugins may set mtime too — unconditional sweep avoids this).
  if [ -d "$ARTIFACT_PATH" ]; then
    find "$ARTIFACT_PATH" -type f 2>/dev/null | while IFS= read -r f; do
      rel="${f#$ARTIFACT_SWEEP/}"  # strip from ARTIFACT_SWEEP so merge to ARTIFACT_SWEEP works
      dest="/tmp/m2-upload/$rel"
      [ -f "$dest" ] && continue
      mkdir -p "$(dirname "$dest")"
      cp "$f" "$dest"
    done
  fi
  # Sweep ARTIFACT_SWEEP for multi-group projects (e.g. org/jbpm, org/drools
  # alongside org/kie). These may overlap with warm cache so use timestamp check.
  if [ -f /tmp/m2-snapshot.txt ] && [ -d "$ARTIFACT_SWEEP" ] && [ "$ARTIFACT_SWEEP" != "$ARTIFACT_PATH" ]; then
    find "$ARTIFACT_SWEEP" -type f -newer /tmp/m2-snapshot.txt 2>/dev/null | while IFS= read -r f; do
      rel="${f#$ARTIFACT_SWEEP/}"
      dest="/tmp/m2-upload/$rel"
      [ -f "$dest" ] && continue
      mkdir -p "$(dirname "$dest")"
      cp "$f" "$dest"
    done
  fi
  # Strip timestamped SNAPSHOT files (keep only *-SNAPSHOT.jar/pom)
  find /tmp/m2-upload -name '*-20*.jar' -path '*SNAPSHOT*' -type f -not -name '*SNAPSHOT.jar' 2>/dev/null | xargs rm -f 2>/dev/null || true
  find /tmp/m2-upload -name '*-20*.pom' -path '*SNAPSHOT*' -type f -not -name '*SNAPSHOT.pom' 2>/dev/null | xargs rm -f 2>/dev/null || true
  NEW=$(find /tmp/m2-upload -type f 2>/dev/null | wc -l || echo 0)
  echo "::notice::Uploading $NEW artifacts for repos: $REPOS"
else
  echo "::notice::[$LEVEL] Test-only mode — skipping artifact collection"
  mkdir -p /tmp/m2-upload
fi

TIMING_ARTIFACT_END=$(date +%s)
TIMING_SETUP=$(( TIMING_SETUP_END - TIMING_LEVEL_START ))
TIMING_BUILD=$(( TIMING_BUILD_END - TIMING_BUILD_START ))
TIMING_ARTIFACT=$(( TIMING_ARTIFACT_END - TIMING_BUILD_END ))
TIMING_TOTAL=$(( TIMING_ARTIFACT_END - TIMING_LEVEL_START ))
echo "::notice::[$LEVEL] timing: setup=${TIMING_SETUP}s build=${TIMING_BUILD}s artifact=${TIMING_ARTIFACT}s total=${TIMING_TOTAL}s"
