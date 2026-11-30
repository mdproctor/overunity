#!/usr/bin/env bash
# Maven build provider for overunity.
#
# Two modes:
#   1. Sourced by other scripts for provider functions
#   2. Called directly to compute build flags (backward compat with casehub-all)
#
# Direct usage: bash scripts/providers/maven/provider.sh <build_mode> [build_args]
#   --env    also write to GITHUB_ENV
#
# Outputs (to GITHUB_OUTPUT when called directly):
#   build-flags=<flags>
#   build-args=<extra>

# ── Provider functions (sourced by orchestration layer) ──────────────

provider_build_cmd() {
  local repo="$1"
  local pom="${2:-$repo/pom.xml}"
  echo "mvn install -fae -T 1C -f $pom"
}

provider_test_cmd() {
  local repo="$1"
  local pom="${2:-$repo/pom.xml}"
  echo "mvn test -fae -T 1C -f $pom"
}

provider_skip_tests_flag() {
  echo "-DskipTests"
}

provider_cache_paths() {
  echo "$HOME/.m2/repository"
}

provider_cache_key_files() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  local files=""
  for mod in $base_modules; do
    if [ -f "$mod/pom.xml" ]; then
      files="$files $mod/pom.xml"
    fi
  done
  echo "$files"
}

provider_artifact_paths() {
  local group="${OVERUNITY_ARTIFACT_GROUP:-}"
  echo "$HOME/.m2/repository${group:+/$group}"
}

provider_validate_artifacts() {
  python3 -c "
import zipfile, os
bad = 0
for root, dirs, files in os.walk('$1'):
    for f in files:
        if f.endswith('.jar'):
            path = os.path.join(root, f)
            try:
                with zipfile.ZipFile(path) as z:
                    if z.testzip() is not None:
                        raise zipfile.BadZipFile('CRC mismatch')
            except (zipfile.BadZipFile, Exception) as e:
                print(f'::warning::Corrupt JAR (deleted): {path} — {e}')
                os.remove(path)
                bad += 1
if bad: print(f'::warning::{bad} corrupt JAR(s) deleted — Maven will re-resolve')
"
}

provider_install_base() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  for mod in $base_modules; do
    if [ -f "$mod/pom.xml" ]; then
      mvn install -N -f "$mod/pom.xml" --batch-mode -q
    fi
  done
}

provider_code_failure_patterns() {
  echo "COMPILATION ERROR"
}

provider_test_failure_patterns() {
  echo "Tests run:.*Failures: [1-9]|Tests run:.*Errors: [1-9]"
}

provider_warm_cache_cmd() {
  # go-offline: project deps. resolve-plugins: plugin JARs.
  # surefire test provider is resolved at EXECUTION time, not by resolve-plugins.
  # Detect the surefire version from the first repo's effective POM and pre-resolve.
  echo "mvn dependency:go-offline dependency:resolve-plugins"
  echo "_SUREFIRE_VER=\$(mvn help:evaluate -Dexpression=maven-surefire-plugin.version -q -DforceStdout 2>/dev/null || echo '3.5.6')"
  echo "mvn dependency:resolve -Dartifact=org.apache.maven.surefire:surefire-junit-platform:\$_SUREFIRE_VER -q 2>/dev/null || true"
  echo "mvn dependency:resolve -Dartifact=org.apache.maven.surefire:surefire-api:\$_SUREFIRE_VER -q 2>/dev/null || true"
  echo "mvn dependency:resolve -Dartifact=org.apache.maven.surefire:surefire-logger-api:\$_SUREFIRE_VER -q 2>/dev/null || true"
}

provider_check_base_installed() {
  local mod="$1"
  local cache_path="$2"
  if [ ! -f "$mod/pom.xml" ]; then return 1; fi
  python3 -c "
import xml.etree.ElementTree as ET, os, sys
ns = '{http://maven.apache.org/POM/4.0.0}'
t = ET.parse('$mod/pom.xml')
g = (t.find(f'{ns}groupId') or t.find(f'{ns}parent/{ns}groupId')).text
a = t.find(f'{ns}artifactId').text
v = (t.find(f'{ns}version') or t.find(f'{ns}parent/{ns}version')).text
pom = os.path.join('$cache_path', g.replace('.', '/'), a, v, f'{a}-{v}.pom')
sys.exit(0 if os.path.isfile(pom) else 1)
"
}

provider_check_test_ready() {
  local repo="$1"
  local cache_path="$2"
  local artifact_group="${OVERUNITY_ARTIFACT_GROUP:-}"
  local artifact_path="$cache_path${artifact_group:+/$artifact_group}"
  if [ ! -d "$artifact_path" ]; then return 1; fi
  local jar_count
  jar_count=$(find "$artifact_path" -name "*.jar" -type f 2>/dev/null | head -1)
  [ -n "$jar_count" ]
}

provider_build_file() {
  echo "pom.xml"
}

provider_artifact_extensions() {
  echo ".jar .pom .xml .module"
}

provider_clear_resolution_cache() {
  local cache_path="${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}"
  local count
  count=$(find "$cache_path" -name "*.lastUpdated" 2>/dev/null | wc -l)
  if [ "$count" -gt 0 ]; then
    find "$cache_path" -name "*.lastUpdated" -delete 2>/dev/null || true
    echo "::notice::Cleared $count .lastUpdated marker(s) from resolution cache"
  fi
}

provider_heal() {
  local classes="$1" logfile="$2" cache_path="$3" artifact_group="${4:-}"
  local extra=""

  # .lastUpdated markers — Maven's "don't retry" cache for failed downloads
  if echo "$classes" | grep -qE "cdn_resolution|network|tls_certificate|rate_limited"; then
    echo "  → Clearing .lastUpdated markers" >&2
    find "$cache_path" -name "*.lastUpdated" -delete 2>/dev/null || true
  fi

  # Jandex index corruption (Quarkus parallel builds write partial indexes)
  if grep -qE "Corrupt Jandex|IllegalArgumentException.*jandex" "$logfile" 2>/dev/null; then
    extra="corrupt_jandex"
    echo "  → Corrupt Jandex index — purging" >&2
    if [ -n "$artifact_group" ]; then
      find "$cache_path/$artifact_group" -name "jandex.idx" -delete 2>/dev/null || true
    else
      find "$cache_path" -name "jandex.idx" -delete 2>/dev/null || true
    fi
  fi

  # Lock files in Maven local repo
  if echo "$classes" | grep -q "lock_contention"; then
    echo "  → Clearing Maven lock files" >&2
    find "$cache_path" -name "*.lock" -delete 2>/dev/null || true
  fi

  echo "$extra"
}

provider_parse_stats() {
  local logfile="$1"
  python3 -c "
import re, json

log = open('$logfile').read()
stats = {}

try:
    mods = re.findall(r'^\[INFO\] [\w. -]+ \.+ (SUCCESS|FAILURE|SKIPPED)', log, re.MULTILINE)
    stats['modules'] = len(mods)
except Exception: pass

try:
    stats['tests_run'] = sum(int(m) for m in re.findall(r'Tests run: (\d+)', log))
    stats['tests_failed'] = sum(int(m) for m in re.findall(r'Failures: (\d+)', log)) + sum(int(m) for m in re.findall(r'Errors: (\d+)', log))
    stats['tests_skipped'] = sum(int(m) for m in re.findall(r'Skipped: (\d+)', log))
except Exception: pass

try: stats['tests_flaky'] = sum(int(m) for m in re.findall(r'Flakes: (\d+)', log))
except Exception: pass

try:
    errors = []
    lines = log.split('\n')
    for i, line in enumerate(lines):
        if '<<< FAILURE!' in line or '<<< ERROR!' in line:
            m = re.search(r'\]\s+([\w.]+)\s+--\s+Time elapsed', line)
            if m:
                parts = m.group(1).split('.')
                test_name = parts[-2]+'.'+parts[-1] if len(parts)>=2 else m.group(1)
                msg = ''
                for j in range(i+1, min(i+3, len(lines))):
                    s = lines[j].strip()
                    if s and not s.startswith('[') and not s.startswith('at '):
                        msg = s[:120]; break
                errors.append({'test': test_name, 'error': msg})
    if errors: stats['test_errors'] = errors[:5]
except Exception: pass

try:
    test_lines = re.findall(r'Time elapsed:\s+([0-9.]+)\s*s\s*.*?--\s*in\s+([\w.]+)', log)
    if test_lines:
        by_time = sorted(test_lines, key=lambda x: float(x[0]), reverse=True)
        stats['slowest_tests'] = [{'test': t[1].split('.')[-1], 'seconds': round(float(t[0]),1)} for t in by_time[:5]]
except Exception: pass

try:
    mod_lines = re.findall(r'^\[INFO\] ([\w. -]+?) \.+ SUCCESS \[\s*([0-9.]+)\s*s\]', log, re.MULTILINE)
    if mod_lines:
        by_time = sorted(mod_lines, key=lambda x: float(x[1]), reverse=True)
        stats['slowest_modules'] = [{'name': m[0].strip(), 'seconds': round(float(m[1]),1)} for m in by_time[:5]]
        stats['all_module_times'] = {m[0].strip(): round(float(m[1]),1) for m in mod_lines}
except Exception: pass

try:
    time_match = re.search(r'Total time:\s+([0-9:.]+)\s*(s|min)', log)
    if time_match:
        t, unit = time_match.group(1), time_match.group(2)
        if unit == 'min':
            parts = t.split(':')
            stats['maven_time_s'] = int(float(parts[0])) * 60 + (int(float(parts[1])) if len(parts)>1 else 0)
        else:
            stats['maven_time_s'] = int(float(t))
except Exception: pass

try:
    noise = re.compile(r'LogManager|byte-buddy|Overriding managed|Some problems|bootstrap class')
    stats['compilation_warnings'] = len([l for l in log.split('\n') if l.startswith('[WARNING]') and not noise.search(l)])
except Exception: pass

try:
    failed_modules = re.findall(r'^\[INFO\] ([\w. -]+?) \.+ FAILURE', log, re.MULTILINE)
    if failed_modules: stats['failed_modules'] = [m.strip() for m in failed_modules]
except Exception: pass

print(json.dumps(stats))
" 2>/dev/null || echo '{}'
}

# ── Direct invocation (compute build flags) ──────────────────────────

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  set -euo pipefail

  WRITE_ENV=false
  if [ "${1:-}" = "--env" ]; then
    WRITE_ENV=true
    shift
  fi

  BUILD_MODE="${1:-compile}"
  BUILD_ARGS="${2:-}"

  # -nsu: reactor builds all SNAPSHOTs from source — never check remote repos
  # for SNAPSHOT metadata (avoids 401/429 from GitHub Packages / Maven Central)
  FLAGS="--batch-mode -ntp -nsu"

  if [ "$BUILD_MODE" = "compile" ]; then
    FLAGS="$FLAGS -DskipTests"
  fi

  echo "build-flags=$FLAGS" >> "$GITHUB_OUTPUT"
  echo "build-args=$BUILD_ARGS" >> "$GITHUB_OUTPUT"

  if [ "$WRITE_ENV" = "true" ]; then
    echo "MVN_COMMON=$FLAGS" >> "$GITHUB_ENV"
    echo "MAVEN_ARGS=$BUILD_ARGS" >> "$GITHUB_ENV"
  fi

  echo "::notice::build-flags=$FLAGS build-args=$BUILD_ARGS"
fi
