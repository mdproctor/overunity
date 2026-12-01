#!/usr/bin/env bash
# classify-cascade.sh — determine if a build should cascade to downstreams
#
# Input (env vars):
#   CHANGED_FILES    — newline-separated list of changed file paths
#   COMMIT_MESSAGES  — concatenated commit messages from the push
#
# Output: prints "true" or "false" to stdout
#
# Rules (in priority order):
#   1. [no-cascade] in any commit message → false
#   2. [cascade] in any commit message → true
#   3. Any pom.xml or build config changed → true (auto-cascade)
#   4. Only docs/tests/.github changed → false (never cascade)
#   5. Everything else (src/main/java etc) → false (suggest, not auto)

set -euo pipefail

MESSAGES="${COMMIT_MESSAGES:-}"
FILES="${CHANGED_FILES:-}"

if echo "$MESSAGES" | grep -qi '\[no-cascade\]'; then
  echo "false"
  exit 0
fi

if echo "$MESSAGES" | grep -qi '\[cascade\]'; then
  echo "true"
  exit 0
fi

if [ -z "$FILES" ]; then
  echo "false"
  exit 0
fi

if echo "$FILES" | grep -qE '(^|/)pom\.xml$|build\.gradle|Cargo\.toml|package\.json$'; then
  echo "true"
  exit 0
fi

ALL_SAFE=true
while IFS= read -r file; do
  [ -z "$file" ] && continue
  case "$file" in
    *.md|docs/*|.github/*|src/test/*|test/*|tests/*) ;;
    *) ALL_SAFE=false; break ;;
  esac
done <<< "$FILES"

if $ALL_SAFE; then
  echo "false"
  exit 0
fi

echo "false"
