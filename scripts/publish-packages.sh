#!/usr/bin/env bash
# publish-packages.sh — publish verified-green artifacts via the configured backend.
#
# Handles artifact format logic (maven metadata, npm extraction) and
# delegates the actual upload to the publish backend (github-pages, r2, none).
#
# Usage:
#   bash scripts/publish-packages.sh [--dry-run]
#
# Required env:
#   OVERUNITY_PUBLISH_TARGET — backend name (github-pages, r2, none)
#   OVERUNITY_ARTIFACT_GROUP, OVERUNITY_CACHE_PATH from config

set -euo pipefail

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DRY_RUN=false
if [ "${1:-}" = "--dry-run" ]; then DRY_RUN=true; fi

PUBLISH_TARGET="${OVERUNITY_PUBLISH_TARGET:-none}"
CACHE_PATH="${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}"
ARTIFACT_GROUP="${OVERUNITY_ARTIFACT_GROUP:-}"
ARTIFACT_DIR="$CACHE_PATH${ARTIFACT_GROUP:+/$ARTIFACT_GROUP}"
PUBLISH_FORMAT="${OVERUNITY_PUBLISH_FORMAT:-maven}"

# Source the publish backend
BACKEND_SH="$SCRIPTS_DIR/backends/publish/$PUBLISH_TARGET/backend.sh"
if [ ! -f "$BACKEND_SH" ]; then
  echo "ERROR: Unknown publish target '$PUBLISH_TARGET' — no backend at $BACKEND_SH"
  exit 1
fi
source "$BACKEND_SH"

# Check backend is configured
if ! publish_check; then
  exit 1
fi

if [ ! -d "$ARTIFACT_DIR" ]; then
  echo "ERROR: $ARTIFACT_DIR not found — build must populate cache first"
  exit 1
fi

echo "==> Publishing artifacts (format=$PUBLISH_FORMAT target=$PUBLISH_TARGET)"

UPLOADED=0

# Stage and upload maven artifacts
if [ "$PUBLISH_FORMAT" = "maven" ] || [ "$PUBLISH_FORMAT" = "generic" ]; then
  pip install --user pyyaml 2>&1 || true

  while IFS='|' read -r key local_path; do
    if [ -f "$local_path" ]; then
      publish_upload "$key" "$local_path"
      UPLOADED=$((UPLOADED + 1))
    fi
  done < <(python3 -c "
import os
artifact_dir = '$ARTIFACT_DIR'
artifact_group = '$ARTIFACT_GROUP'
for root, dirs, files in os.walk(artifact_dir):
    for f in files:
        if f.endswith(('.jar', '.pom', '.xml', '.module')):
            full = os.path.join(root, f)
            rel = os.path.relpath(full, os.path.dirname(artifact_dir))
            print(f'maven/{rel}|{full}')
" 2>/dev/null)

  # Generate maven-metadata.xml for SNAPSHOT resolution
  while IFS='|' read -r key local_path; do
    publish_upload "$key" "$local_path"
    UPLOADED=$((UPLOADED + 1))
  done < <(python3 -c "
import os, re
from datetime import datetime, timezone

artifact_dir = '$ARTIFACT_DIR'
artifact_group = '$ARTIFACT_GROUP'
group_id = artifact_group.replace('/', '.') if artifact_group else ''
group_last = artifact_group.rsplit('/', 1)[-1] if artifact_group else ''
now = datetime.now(timezone.utc)
ts = now.strftime('%Y%m%d.%H%M%S')
updated = now.strftime('%Y%m%d%H%M%S')

for artifact_name in os.listdir(artifact_dir):
    artifact_path = os.path.join(artifact_dir, artifact_name)
    if not os.path.isdir(artifact_path):
        continue
    for version in os.listdir(artifact_path):
        version_path = os.path.join(artifact_path, version)
        if not os.path.isdir(version_path) or 'SNAPSHOT' not in version:
            continue
        jars = [f for f in os.listdir(version_path) if f.endswith('.jar') and not f.endswith('-sources.jar')]
        if not jars:
            continue
        build_num = 1
        for j in jars:
            m = re.search(r'-(\d+)\.jar$', j)
            if m:
                build_num = max(build_num, int(m.group(1)))
        snapshot_version = version.replace('-SNAPSHOT', '') + '-' + ts + '-' + str(build_num)
        metadata = f'''<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<metadata modelVersion=\"1.1.0\">
  <groupId>{group_id}</groupId>
  <artifactId>{artifact_name}</artifactId>
  <version>{version}</version>
  <versioning>
    <snapshot><timestamp>{ts}</timestamp><buildNumber>{build_num}</buildNumber></snapshot>
    <lastUpdated>{updated}</lastUpdated>
  </versioning>
</metadata>
'''
        meta_path = os.path.join(version_path, 'maven-metadata.xml')
        with open(meta_path, 'w') as mf:
            mf.write(metadata)
        print(f'maven/{group_last}/{artifact_name}/{version}/maven-metadata.xml|{meta_path}')
" 2>/dev/null)
fi

echo "==> Uploaded $UPLOADED files"

publish_finalize

echo "==> Publish complete"
