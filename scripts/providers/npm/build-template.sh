#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────
# TEMPLATE: pnpm workspace build script for overunity slicing
# ──────────────────────────────────────────────────────────────────────
# Copy this file into your project, rename it, and customize.
# Reference it from pipeline.yaml:
#
#   - id: L2
#     repos: [my-tools-repo]
#     slices: 6
#     provider: pnpm
#     build-cmd:
#       my-tools-repo: bash scripts/build-tools.sh
#     slice-excludes:            # optional — packages needing manual pre-build
#       - "@my-org/special-pkg"
#
# Overunity sets these env vars in slice mode:
#   OVERUNITY_SLICE_MODE=true
#   OVERUNITY_SLICE_LABEL=a           (which slice this runner is)
#   OVERUNITY_SLICE_FILTERS="--workspace-concurrency=1 --filter ./pkg/a ..."
#
# slice-excludes packages are automatically removed from OVERUNITY_SLICE_FILTERS.
# ──────────────────────────────────────────────────────────────────────
set -euo pipefail

WORKSPACE_ROOT="$(pwd)"
REPO_DIR="$WORKSPACE_ROOT/my-tools-repo"  # ← CUSTOMIZE: your repo directory

echo "=== build: starting ==="

# ── 1. pnpm setup ────────────────────────────────────────────────────
# Corepack is enabled by overunity; this activates the right pnpm version.
# Fall back to npm install if corepack isn't available.
corepack enable pnpm 2>/dev/null && corepack prepare pnpm@10.34.4 --activate 2>/dev/null || npm install -g pnpm@10.34.4 --foreground-scripts
echo "  pnpm: $(pnpm --version)"

# ── 2. git identity ──────────────────────────────────────────────────
# Some packages run `git commit` during build (scaffolders, accelerators).
# GitHub Actions runners have no global git user — builds fail with
# "empty ident name (for <>) not allowed" (exit 128).
git config --global user.name "overunity"
git config --global user.email "ci@overunity.dev"

# ── 3. Install dependencies ─────────────────────────────────────────
echo "=== pnpm install ==="
cd "$REPO_DIR"
pnpm install

# ── 4. Pre-build steps ──────────────────────────────────────────────
# CUSTOMIZE: Add any packages that need manual pre-building here.
#
# Some packages have self-referential imports (import from their own
# dist/ by package name) that break in pnpm isolated mode. Build them
# manually, then add them to slice-excludes in pipeline.yaml so
# overunity skips them in the filtered pnpm build.
#
# Example:
#   cd "$REPO_DIR/packages/special-pkg"
#   npx rimraf dist
#   npx tsc -p tsconfig.json
#   cd "$REPO_DIR"

# ── 5. Build ─────────────────────────────────────────────────────────
# --workspace-concurrency=1 is REQUIRED: without it pnpm starts packages
# concurrently before their dependencies' dist/ exists, causing cascading
# "Cannot find module" errors that look like TypeScript source bugs.
echo "=== pnpm build ==="
if [ "${OVERUNITY_SLICE_MODE:-}" = "true" ]; then
  # Slice mode: OVERUNITY_SLICE_FILTERS contains --filter and
  # --workspace-concurrency flags. slice-excludes are already applied.
  pnpm $OVERUNITY_SLICE_FILTERS build:prod
else
  # Full build: build all packages in dependency order.
  # CUSTOMIZE: adjust --filter pattern and exclusions for your workspace.
  pnpm -r --filter './packages/**' --workspace-concurrency=1 build:prod
fi

echo "=== build: done ==="
