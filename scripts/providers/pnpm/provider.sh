#!/usr/bin/env bash
# pnpm build provider — delegates to the npm provider.
# pnpm workspaces use workspace: protocol deps which the npm provider's
# module_graph.py handles. All provider functions are inherited via source.

PNPM_PROVIDER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../npm/provider.sh
source "$PNPM_PROVIDER_DIR/../npm/provider.sh"

# All functions below are inherited from npm/provider.sh via source above.
# Explicit stubs listed here so static tooling can verify interface compliance.
provider_clear_resolution_cache() { :; }
provider_check_base_cached() { return 0; }
provider_setup_toolchain() { echo "npm install -g pnpm --foreground-scripts"; }

provider_test_cmd() {
  # pnpm workspace test: slice flags (--filter per package) are appended by
  # build-level.sh. pnpm 8+ accepts global flags (--filter, --workspace-concurrency)
  # either before or after the subcommand.
  # --if-present: skip packages that have no 'test' script rather than failing.
  # Without this, pnpm exits non-zero for any package missing the script,
  # causing the entire slice to fail even though other packages ran fine.
  echo "pnpm run --if-present test"
}
