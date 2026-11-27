#!/usr/bin/env bash
# GitHub Pages publish backend.
#
# Stages files locally, then orphan-pushes to a GitHub repo on finalize.
# The repo is served via GitHub Pages — zero-config static hosting.
#
# Required env:
#   OVERUNITY_PUBLISH_REPO — target repo (e.g. myorg/packages)
#   GH_TOKEN or GITHUB_TOKEN — push access

PUBLISH_STAGE_DIR="${PUBLISH_STAGE_DIR:-$(mktemp -d)}"

publish_upload() {
  local key="$1"
  local local_path="$2"
  mkdir -p "$PUBLISH_STAGE_DIR/$(dirname "$key")"
  cp "$local_path" "$PUBLISH_STAGE_DIR/$key"
}

publish_finalize() {
  local repo="${OVERUNITY_PUBLISH_REPO:-}"
  if [ -z "$repo" ]; then
    echo "ERROR: OVERUNITY_PUBLISH_REPO not set"
    return 1
  fi

  local token="${GH_TOKEN:-${GITHUB_TOKEN:-}}"
  local repo_url="https://x-access-token:${token}@github.com/${repo}.git"

  touch "$PUBLISH_STAGE_DIR/.nojekyll"

  local count
  count=$(find "$PUBLISH_STAGE_DIR" -type f | wc -l | tr -d ' ')
  echo "==> Publishing $count files to $repo (orphan push)"

  git -C "$PUBLISH_STAGE_DIR" init -b main
  git -C "$PUBLISH_STAGE_DIR" add -A
  git -C "$PUBLISH_STAGE_DIR" config user.email "github-actions@github.com"
  git -C "$PUBLISH_STAGE_DIR" config user.name "overunity CI"
  git -C "$PUBLISH_STAGE_DIR" commit -m "publish: verified-green artifacts from $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  git -C "$PUBLISH_STAGE_DIR" remote add origin "$repo_url"
  git -C "$PUBLISH_STAGE_DIR" push --force origin main

  rm -rf "$PUBLISH_STAGE_DIR"
  echo "==> Published to $repo"
}

publish_check() {
  if [ -z "${OVERUNITY_PUBLISH_REPO:-}" ]; then
    echo "ERROR: publish.repo not set in overunity.yaml"
    return 1
  fi
  if [ -z "${GH_TOKEN:-${GITHUB_TOKEN:-}}" ]; then
    echo "ERROR: No GH_TOKEN or GITHUB_TOKEN available"
    return 1
  fi
  return 0
}
