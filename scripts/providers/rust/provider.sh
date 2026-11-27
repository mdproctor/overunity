#!/usr/bin/env bash
# Rust/Cargo build provider for overunity.

provider_build_cmd() {
  local repo="$1"
  echo "cargo build --manifest-path $repo/Cargo.toml"
}

provider_test_cmd() {
  local repo="$1"
  echo "cargo test --manifest-path $repo/Cargo.toml"
}

provider_skip_tests_flag() {
  echo ""
}

provider_build_file() {
  echo "Cargo.toml"
}

provider_cache_paths() {
  echo "$HOME/.cargo/registry $HOME/.cargo/git target"
}

provider_cache_key_files() {
  echo "Cargo.lock"
}

provider_artifact_paths() {
  echo "target/release"
}

provider_artifact_extensions() {
  echo ".rlib .so .dylib"
}

provider_validate_artifacts() {
  :
}

provider_install_base() {
  :
}

provider_code_failure_patterns() {
  echo "error\[E"
}

provider_test_failure_patterns() {
  echo "test result: FAILED|failures:"
}

provider_warm_cache_cmd() {
  echo "cargo fetch"
}
