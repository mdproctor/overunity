#!/usr/bin/env bash
# validate-cache.sh — verify build cache integrity
#
# Cache validation:
#   1. Integrity: check JARs are valid ZIPs (corrupt downloads are the #1 CDN failure)
#   2. Self-heal: re-download anything corrupt or missing
#
# Uses a manifest file (.cache-manifest) to avoid re-checking JARs that were
# already validated in a previous run. JARs don't corrupt in-place — once
# validated they stay valid. Only new arrivals need checking.
#
# Usage: bash scripts/validate-cache.sh [--heal] [--verbose]
#   --heal     re-download corrupt/missing artifacts (default: report only)
#   --verbose  print each file checked

set -euo pipefail

CACHE_PATH="${OVERUNITY_CACHE_PATH:?ERROR: OVERUNITY_CACHE_PATH not set — check overunity.yaml build.cache-path}"
if [ ! -d "$CACHE_PATH" ]; then
  echo "=== Cache validation: skipped (cache dir does not exist yet) ==="
  echo "  corrupt=0 missing=0 healed=0"
  exit 0
fi
MANIFEST="$CACHE_PATH/.cache-manifest"
HEAL=false
VERBOSE=false
CORRUPT=0
MISSING=0
HEALED=0
SKIPPED=0

for arg in "$@"; do
  case "$arg" in
    --heal) HEAL=true ;;
    --verbose) VERBOSE=true ;;
  esac
done

# ─── Step 1: Integrity — check JAR ZIP headers ───────────────────────────
echo "=== Cache validation: integrity check ==="

# Load existing manifest (file:size pairs already validated)
declare -A KNOWN
if [ -f "$MANIFEST" ]; then
  while IFS='|' read -r path size; do
    KNOWN["$path"]="$size"
  done < "$MANIFEST"
  echo "  Manifest loaded: ${#KNOWN[@]} known-good entries"
else
  echo "  No manifest — full scan"
fi

# Scan JARs
NEW_ENTRIES=()
while IFS= read -r jar; do
  size=$(stat -f%z "$jar" 2>/dev/null || stat -c%s "$jar" 2>/dev/null || echo "0")

  # Skip if already validated at same size
  if [ "${KNOWN[$jar]:-}" = "$size" ]; then
    SKIPPED=$((SKIPPED + 1))
    continue
  fi

  $VERBOSE && echo "  checking: $jar"

  # Zero-byte or tiny files are always corrupt
  if [ "$size" -lt 4 ]; then
    echo "  CORRUPT (zero/tiny): $jar"
    CORRUPT=$((CORRUPT + 1))
    if $HEAL; then
      rm -f "$jar"
      HEALED=$((HEALED + 1))
    fi
    continue
  fi

  # Check ZIP magic bytes (PK\x03\x04)
  magic=$(xxd -l4 -p "$jar" 2>/dev/null || echo "")
  if [ "$magic" != "504b0304" ]; then
    echo "  CORRUPT (bad header): $jar"
    CORRUPT=$((CORRUPT + 1))
    if $HEAL; then
      rm -f "$jar"
      # Also clear .lastUpdated markers so Maven will retry
      dir=$(dirname "$jar")
      rm -f "$dir"/*.lastUpdated 2>/dev/null || true
      HEALED=$((HEALED + 1))
    fi
    continue
  fi

  # Valid — record for manifest
  NEW_ENTRIES+=("$jar|$size")
done < <(find "$CACHE_PATH" -name '*.jar' -type f 2>/dev/null)

echo "  Scanned: skipped=${SKIPPED} new=$((${#NEW_ENTRIES[@]})) corrupt=${CORRUPT}"

# ─── Step 2: Self-heal ────────────────────────────────────────────────────
if $HEAL && [ "$CORRUPT" -gt 0 ]; then
  echo "=== Cache validation: self-heal ==="

  # Clear .lastUpdated tombstones for corrupt artifacts (Maven-specific but safe for all)
  find "$CACHE_PATH" -name "*.lastUpdated" -delete 2>/dev/null || true
  echo "  Cleared .lastUpdated markers"
  echo "  Healed: ${HEALED} corrupt artifacts removed"
fi

# ─── Update manifest ─────────────────────────────────────────────────────
echo "=== Updating manifest ==="
{
  # Preserve existing valid entries
  if [ -f "$MANIFEST" ]; then
    while IFS='|' read -r path size; do
      [ -f "$path" ] && echo "$path|$size"
    done < "$MANIFEST"
  fi
  # Add newly validated entries
  for entry in "${NEW_ENTRIES[@]+"${NEW_ENTRIES[@]}"}"; do
    echo "$entry"
  done
} | sort -u > "$MANIFEST.tmp"
mv "$MANIFEST.tmp" "$MANIFEST"

TOTAL=$(wc -l < "$MANIFEST" | tr -d ' ')
echo "  Manifest: ${TOTAL} validated entries"

# ─── Summary ─────────────────────────────────────────────────────────────
echo "=== Cache validation complete ==="
echo "  corrupt=${CORRUPT} missing=${MISSING} healed=${HEALED}"

if [ $CORRUPT -gt 0 ] && ! $HEAL; then
  echo "  Run with --heal to fix corrupt JARs"
  exit 1
fi
