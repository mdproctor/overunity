#!/usr/bin/env bash
# build-all.sh — Local full-stack build using overunity config and providers
#
# Sources the provider for build flags, reads pipeline.yaml for topology,
# builds repos in dependency order. First run downloads deps; subsequent
# runs are fully offline (-nsu).
#
# Usage:
#   .overunity/scripts/build-all.sh                 # from casehub-all root
#   .overunity/scripts/build-all.sh --skip-tests
#   .overunity/scripts/build-all.sh --head
#   .overunity/scripts/build-all.sh --dry-run
#   .overunity/scripts/build-all.sh --help

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="overunity.yaml"
DRY_RUN=false
SKIP_TESTS=false
USE_HEAD=false

show_help() {
  cat <<'HELP'
Usage: build-all.sh [OPTIONS]

Local full-stack build using overunity config and providers.

Options:
  --config <path>    Path to overunity.yaml (default: overunity.yaml)
  --skip-tests       Skip test execution
  --head             Use repo HEAD (default: verified SHAs)
  --dry-run          Show topology and build plan without building
  --help, -h         Show this help
HELP
  exit 0
}

while [ $# -gt 0 ]; do
  case "$1" in
    --help|-h) show_help ;;
    --config) shift; CONFIG_FILE="$1" ;;
    --config=*) CONFIG_FILE="${1#*=}" ;;
    --dry-run) DRY_RUN=true ;;
    --skip-tests) SKIP_TESTS=true ;;
    --head) USE_HEAD=true ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
  shift
done

CONFIG_JSON=$(python3 "$SCRIPT_DIR/read-config.py" --config "$CONFIG_FILE" --json)
PROVIDER=$(echo "$CONFIG_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin)['OVERUNITY_BUILD_PROVIDER'])")
PIPELINE=$(echo "$CONFIG_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin)['OVERUNITY_PIPELINE'])")

echo "=== Build topology ==="
LEVELS=$(python3 -c "
import yaml, sys
with open('$PIPELINE') as f:
    p = yaml.safe_load(f)
for level in p['levels']:
    lid = level['id']
    repos = []
    for stack in level.get('stacks', level.get('repos', [])):
        if isinstance(stack, dict):
            repos.extend(stack['repos'])
        elif isinstance(stack, list):
            repos.extend(stack)
        else:
            repos.append(stack)
    print(f'{lid}: {\" \".join(repos)}')
")
echo "$LEVELS"

if $DRY_RUN; then
  echo ""
  echo "=== Dry run — no build ==="
  exit 0
fi

source "$SCRIPT_DIR/providers/$PROVIDER/provider.sh"

echo ""
echo "=== Building ==="
BUILD_FILE=$(provider_build_file)
echo "$LEVELS" | while IFS=: read -r level_id repos_str; do
  repos_str="${repos_str# }"
  echo "--- $level_id ---"
  for repo in $repos_str; do
    if [ ! -d "$repo" ]; then
      echo "  SKIP $repo (not found)"
      continue
    fi
    REPO_BUILD="$repo/$BUILD_FILE"
    if [ ! -f "$REPO_BUILD" ]; then
      echo "  SKIP $repo (no $BUILD_FILE)"
      continue
    fi
    echo "  BUILD $repo"
    if $SKIP_TESTS; then
      CMD=$(provider_build_cmd "$repo" "$REPO_BUILD")
    else
      CMD=$(provider_test_cmd "$repo" "$REPO_BUILD")
    fi
    eval "$CMD" || {
      echo "  FAIL $repo"
      exit 1
    }
  done
done

echo ""
echo "=== Build complete ==="
