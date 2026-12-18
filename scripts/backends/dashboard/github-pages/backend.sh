#!/usr/bin/env bash
# GitHub Pages dashboard backend.
#
# Implements the dashboard interface by writing JSON files to a git repo
# and pushing to GitHub Pages. Simpler than Cloudflare but no real-time
# updates — the dashboard frontend polls the JSON.
#
# Required env:
#   DASHBOARD_REPO    — GitHub repo for dashboard data (e.g. myorg/ci-dashboard)
#   DASHBOARD_BRANCH  — Branch to push to (default: gh-pages)
#   GH_TOKEN          — Token with push access

DASHBOARD_BRANCH="${DASHBOARD_BRANCH:-gh-pages}"
DASHBOARD_WORK_DIR=""

_scope_dir() {
  local base="$DASHBOARD_WORK_DIR"
  if [ -n "${OVERUNITY_TOPOLOGY_ID:-}" ]; then
    base="$base/t/${OVERUNITY_TOPOLOGY_ID}"
    mkdir -p "$base"
  fi
  echo "$base"
}

_ensure_workdir() {
  if [ -z "$DASHBOARD_WORK_DIR" ]; then
    DASHBOARD_WORK_DIR=$(mktemp -d)
    git clone --depth=1 --branch "$DASHBOARD_BRANCH" \
      "https://x-access-token:${GH_TOKEN}@github.com/${DASHBOARD_REPO}.git" \
      "$DASHBOARD_WORK_DIR" 2>/dev/null || {
      git init -b "$DASHBOARD_BRANCH" "$DASHBOARD_WORK_DIR"
      git -C "$DASHBOARD_WORK_DIR" remote add origin \
        "https://x-access-token:${GH_TOKEN}@github.com/${DASHBOARD_REPO}.git"
    }
    git -C "$DASHBOARD_WORK_DIR" config user.email "github-actions@github.com"
    git -C "$DASHBOARD_WORK_DIR" config user.name "overunity CI"
  fi
}

# Push all locally-accumulated writes to gh-pages in one commit.
# Called explicitly at the end of each job (phase-batch, finish, init).
# Individual write functions no longer push — they only write to the local
# workdir clone. This reduces pushes from N-per-job to 1-per-job.
dashboard_flush() {
  [ -n "$DASHBOARD_WORK_DIR" ] || return 0
  git -C "$DASHBOARD_WORK_DIR" add -A
  git -C "$DASHBOARD_WORK_DIR" diff --staged --quiet 2>/dev/null && return 0
  git -C "$DASHBOARD_WORK_DIR" commit -m "dashboard: update $(date -u +%H:%M:%S)" --quiet
  git -C "$DASHBOARD_WORK_DIR" push --force origin "$DASHBOARD_BRANCH" --quiet
}

dashboard_read_progress() {
  _ensure_workdir
  local dir
  dir=$(_scope_dir)
  if [ -f "$dir/progress.json" ]; then
    cat "$dir/progress.json"
  else
    echo '{}'
  fi
}

dashboard_write_progress() {
  _ensure_workdir
  local dir
  dir=$(_scope_dir)
  echo "$1" > "$dir/progress.json"
}

dashboard_read_phase() {
  _ensure_workdir
  local phase_key="$1"
  local dir
  dir=$(_scope_dir)
  if [ -f "$dir/${phase_key}.json" ]; then
    cat "$dir/${phase_key}.json"
  else
    echo '{}'
  fi
}

dashboard_write_phase() {
  _ensure_workdir
  local phase_key="$1"
  local dir
  dir=$(_scope_dir)
  echo "$2" > "$dir/${phase_key}.json"
}

dashboard_write_phases() {
  local body="$1"
  _ensure_workdir
  local dir
  dir=$(_scope_dir)
  python3 -c "
import json, sys, os

body = sys.stdin.read()
phases = json.loads(body)
dir = sys.argv[1]
for phase in phases:
    name = phase.get('name', 'unknown')
    safe_name = name.lower()
    for ch in ' :+/()':
        safe_name = safe_name.replace(ch, '-')
    path = os.path.join(dir, f'phase-{safe_name}.json')
    with open(path, 'w') as f:
        json.dump(phase, f)
" "$dir" <<< "$body"
}

dashboard_write_init() {
  _ensure_workdir
  local dir
  dir=$(_scope_dir)
  echo "$1" > "$dir/progress.json"
  # Deploy dashboard HTML on first init if not already present
  local html_src
  html_src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/index.html"
  if [ -f "$html_src" ] && [ ! -f "$DASHBOARD_WORK_DIR/index.html" ]; then
    cp "$html_src" "$DASHBOARD_WORK_DIR/index.html"
    touch "$DASHBOARD_WORK_DIR/.nojekyll"
  fi
  dashboard_flush
}
