#!/usr/bin/env bash
# R2 publish backend.
#
# Implements the publish interface by uploading files to a Cloudflare R2
# bucket via a Worker. The Worker source is in ./worker/ — deploy with
# `npx wrangler deploy`.
#
# Required env:
#   OVERUNITY_PUBLISH_URL — R2 Worker URL (e.g. https://packages.myorg.com)
#   R2_PACKAGES_TOKEN     — write auth token (set via wrangler secret)

R2_URL="${OVERUNITY_PUBLISH_URL:-${R2_PACKAGES_URL:-}}"
R2_TOKEN="${R2_PACKAGES_TOKEN:-}"
DRY_RUN="${DRY_RUN:-false}"

publish_upload() {
  local key="$1"
  local local_path="$2"
  if [ "$DRY_RUN" = true ]; then
    echo "  [dry-run] PUT $key ($(wc -c < "$local_path" | tr -d ' ') bytes)"
    return
  fi
  curl -sf -X PUT "$R2_URL/$key" \
    -H "Authorization: Bearer $R2_TOKEN" \
    -H "Content-Type: application/octet-stream" \
    --data-binary "@$local_path" > /dev/null
}

publish_finalize() {
  echo "==> R2 publish complete"
}

publish_check() {
  if [ -z "$R2_URL" ]; then
    echo "ERROR: publish.url not set in overunity.yaml"
    return 1
  fi
  if [ -z "$R2_TOKEN" ]; then
    echo "ERROR: R2_PACKAGES_TOKEN secret not set"
    return 1
  fi
  return 0
}
