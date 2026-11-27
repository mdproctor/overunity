#!/usr/bin/env bash
# .NET/C# build provider for overunity.
#
# Supports multi-repo .NET solutions with NuGet dependency caching.
# Projects can use .csproj, .fsproj, or .sln files.

provider_build_cmd() {
  local repo="$1"
  local build_file="${2:-}"
  if [ -n "$build_file" ]; then
    echo "dotnet build $build_file --configuration Release"
  elif [ -f "$repo/$repo.sln" ]; then
    echo "dotnet build $repo/$repo.sln --configuration Release"
  else
    echo "dotnet build $repo/ --configuration Release"
  fi
}

provider_test_cmd() {
  local repo="$1"
  local build_file="${2:-}"
  if [ -n "$build_file" ]; then
    echo "dotnet test $build_file --configuration Release --no-build"
  elif [ -f "$repo/$repo.sln" ]; then
    echo "dotnet test $repo/$repo.sln --configuration Release --no-build"
  else
    echo "dotnet test $repo/ --configuration Release --no-build"
  fi
}

provider_skip_tests_flag() {
  echo ""
}

provider_build_file() {
  echo "*.csproj"
}

provider_cache_paths() {
  echo "$HOME/.nuget/packages"
}

provider_cache_key_files() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  local files=""
  for mod in $base_modules; do
    for f in "$mod"/*.csproj "$mod"/*.fsproj "$mod"/*.sln; do
      [ -f "$f" ] && files="$files $f"
    done
  done
  echo "$files"
}

provider_artifact_paths() {
  local group="${OVERUNITY_ARTIFACT_GROUP:-}"
  echo "$HOME/.nuget/packages${group:+/$group}"
}

provider_artifact_extensions() {
  echo ".dll .nupkg .xml"
}

provider_validate_artifacts() {
  :
}

provider_install_base() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  for mod in $base_modules; do
    if ls "$mod"/*.csproj 1>/dev/null 2>&1 || ls "$mod"/*.sln 1>/dev/null 2>&1; then
      dotnet restore "$mod/"
    fi
  done
}

provider_code_failure_patterns() {
  echo "Build FAILED|error CS|error FS"
}

provider_test_failure_patterns() {
  echo "Failed!|Test Run Failed"
}

provider_warm_cache_cmd() {
  echo "dotnet restore"
}
