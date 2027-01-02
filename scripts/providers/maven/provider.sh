#!/usr/bin/env bash
# Maven build provider for overunity.
#
# Two modes:
#   1. Sourced by other scripts for provider functions
#   2. Called directly to compute build flags (backward compat)
#
# Direct usage: bash scripts/providers/maven/provider.sh <build_mode> [build_args]
#   --env    also write to GITHUB_ENV
#
# Outputs (to GITHUB_OUTPUT when called directly):
#   build-flags=<flags>
#   build-args=<extra>

# ── Provider functions (sourced by orchestration layer) ──────────────

# -T 2C: 2 threads per CPU core (8 threads on 4-vCPU GitHub runners).
# Safe for compile-only mode where Quarkus augmentation is skipped.
# Quarkus augmentation (package phase) is NOT thread-safe — test/full
# mode must use -T 1C or run augmentation as a separate sequential step
# after parallel compilation.
provider_build_cmd() {
  local repo="$1"
  local pom="${2:-$repo/pom.xml}"
  echo "mvn install -fae -T 2C --batch-mode -ntp -f $pom"
}

provider_test_cmd() {
  local repo="$1"
  local pom="${2:-$repo/pom.xml}"
  # mvn verify (not mvn test): some modules have maven-dependency-plugin:unpack
  # bound to test phase that needs packaged reactor artifacts (MDEP-98).
  # mvn test skips the package phase, breaking those modules.
  #
  # -Dquarkus.build.skip + generate-code.skip: prevents Quarkus augmentation
  # during verify. Test runners don't have Node.js, so Quinoa (Quarkus frontend
  # build) would fail. Augmented JARs are pre-installed in ~/.m2 from the
  # compile level's augment-assemble step — no re-augmentation needed.
  echo "mvn verify -fae -T 1C --batch-mode -ntp -f $pom -Dquarkus.build.skip=true -Dquarkus.generate-code.skip=true"
}

provider_skip_tests_flag() {
  echo "-DskipTests"
}

provider_cache_paths() {
  echo "~/.m2/repository"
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

# Always recursive: parent has only casehub-platform-bootstrap (fast),
# platform needs all 260+ sub-modules built so downstream levels
# compile against from-source JARs, not stale cache artifacts.
provider_install_base() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  for mod in $base_modules; do
    if [ -f "$mod/pom.xml" ]; then
      mvn install -DskipTests -Denforcer.skip=true -f "$mod/pom.xml" --batch-mode -q
    fi
  done
}

provider_code_failure_patterns() {
  echo "COMPILATION ERROR"
}

provider_test_failure_patterns() {
  echo "Tests run:.*Failures: [1-9]|Tests run:.*Errors: [1-9]"
}

provider_warm_cache_init() {
  local base_modules="${OVERUNITY_BASE_MODULES:-}"
  local first_base
  first_base=$(echo "$base_modules" | awk '{print $1}')
  if [ -z "$first_base" ] || [ ! -f "$first_base/pom.xml" ]; then
    echo ""
    return
  fi
  echo "mvn dependency:go-offline -f $first_base/pom.xml --batch-mode -ntp -q"
}

# excludeGroupIds: skip project artifacts during dependency:go-offline.
# Without this, go-offline downloads project SNAPSHOTs from GitHub Packages
# (stale deployed POMs) instead of using locally-installed versions from
# provider_install_base. The warm cache strips project artifacts before
# saving anyway — they come from pipeline propagation, not the dep cache.
provider_warm_cache_repo() {
  local repo="$1"
  local build_file="${2:-$repo/pom.xml}"
  local group="${OVERUNITY_ARTIFACT_GROUP:-}"
  local exclude=""
  if [ -n "$group" ]; then
    exclude="-DexcludeGroupIds=$(echo "$group" | tr '/' '.')"
  fi
  echo "mvn dependency:go-offline $exclude -f $build_file --batch-mode -ntp -fae"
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
  echo "${OVERUNITY_BUILD_FILE:-pom.xml}"
}

provider_artifact_extensions() {
  echo ".jar .pom .xml .module"
}

provider_check_base_cached() {
  local cache_path="$1"
  local artifact_group="$2"

  if [ -z "$artifact_group" ]; then
    echo "::warning::artifact-group not set — skipping BOM artifact verification"
    return 0
  fi

  local artifact_path="$cache_path/$artifact_group"

  if [ ! -d "$artifact_path" ]; then
    echo "::error::Base module artifacts missing: $artifact_path does not exist — check base-modules config"
    return 1
  fi

  python3 -c "
import os, sys
path = sys.argv[1]
for root, dirs, files in os.walk(path):
    poms = [f for f in files if f.endswith('.pom')]
    jars = [f for f in files if f.endswith('.jar')]
    if poms and not jars:
        rel = os.path.relpath(root, path)
        print('::notice::BOM/parent POM artifacts verified in cache: ' + rel)
        sys.exit(0)
print('::error::No BOM/parent POM artifacts found in ' + path + ' — ensure base-modules includes BOM/parent POMs')
sys.exit(1)
" "$artifact_path"
}

provider_clear_resolution_cache() {
  local cache_path="${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}"
  [ -d "$cache_path" ] || return 0
  local count
  count=$(find "$cache_path" -name "*.lastUpdated" 2>/dev/null | wc -l || echo 0)
  if [ "$count" -gt 0 ]; then
    find "$cache_path" -name "*.lastUpdated" -delete 2>/dev/null || true
    echo "::notice::Cleared $count .lastUpdated marker(s) from resolution cache"
  fi
}

provider_healing_rules() {
  printf 'lock_contention\t\tdelete_maven_lock_files\tClear Maven lock files\n'
  printf 'corrupt_jandex\tCorrupt Jandex|IllegalArgumentException.*jandex\tpurge_jandex\tPurge corrupt Jandex indexes\n'
}

delete_maven_lock_files() {
  local logfile="$1" cache_path="$2" artifact_group="$3"
  echo "  → Clearing Maven lock files" >&2
  find "$cache_path" -name "*.lock" -delete 2>/dev/null || true
}

purge_jandex() {
  local logfile="$1" cache_path="$2" artifact_group="$3"
  echo "  → Corrupt Jandex index — purging" >&2
  if [ -n "$artifact_group" ]; then
    find "$cache_path/$artifact_group" -name "jandex.idx" -delete 2>/dev/null || true
  else
    find "$cache_path" -name "jandex.idx" -delete 2>/dev/null || true
  fi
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

try:
    test_results = []
    class_lines = re.findall(r'Time elapsed:\s+([0-9.]+)\s*s\s*.*?--\s*in\s+([\w.]+)', log)
    failure_methods = {}
    lines = log.split('\n')
    for i, line in enumerate(lines):
        if '<<< FAILURE!' in line or '<<< ERROR!' in line:
            m = re.search(r'\]\s+([\w.]+)\s+--\s+Time elapsed', line)
            if m:
                full = m.group(1)
                msg = ''
                for j in range(i+1, min(i+3, len(lines))):
                    s = lines[j].strip()
                    if s and not s.startswith('[') and not s.startswith('at '):
                        msg = s[:500]; break
                failure_methods[full] = msg
    for dur_s, class_name in class_lines:
        dur_ms = int(float(dur_s) * 1000)
        class_failures = {k: v for k, v in failure_methods.items() if k.startswith(class_name + '.')}
        if class_failures:
            for method_full, msg in class_failures.items():
                tc = method_full.rsplit('.', 1)[0]
                test_results.append({'test_name': method_full, 'test_class': tc, 'status': 'failed', 'duration_ms': dur_ms, 'failure_message': msg or None})
            test_results.append({'test_name': class_name, 'test_class': class_name, 'status': 'passed', 'duration_ms': dur_ms})
        else:
            test_results.append({'test_name': class_name, 'test_class': class_name, 'status': 'passed', 'duration_ms': dur_ms})
    if len(test_results) > 500:
        failures = [r for r in test_results if r['status'] in ('failed', 'flaky')]
        passed = sorted([r for r in test_results if r['status'] == 'passed'], key=lambda x: x.get('duration_ms') or 0, reverse=True)
        test_results = failures + passed[:500 - len(failures)]
    if test_results:
        stats['test_results'] = test_results
except Exception: pass

print(json.dumps(stats))
" || echo '{}'
}

# ── Publish functions ────────────────────────────────────────────────

provider_publish_artifacts() {
  local artifact_dir="$1"
  local artifact_group="$2"
  python3 -c "
import os
artifact_dir = '$artifact_dir'
artifact_group = '$artifact_group'
for root, dirs, files in os.walk(artifact_dir):
    for f in files:
        if f.endswith(('.jar', '.pom', '.module')):
            full = os.path.join(root, f)
            rel = os.path.relpath(full, os.path.dirname(artifact_dir))
            print(f'maven/{rel}|{full}')
"
}

provider_publish_metadata() {
  local artifact_dir="$1"
  local artifact_group="$2"
  python3 -c "
import os, re
from datetime import datetime, timezone

artifact_dir = '$artifact_dir'
artifact_group = '$artifact_group'
group_id = artifact_group.replace('/', '.') if artifact_group else ''
group_last = artifact_group.rsplit('/', 1)[-1] if artifact_group else ''
now = datetime.now(timezone.utc)
ts = now.strftime('%Y%m%d.%H%M%S')
updated = now.strftime('%Y%m%d%H%M%S')

for artifact_name in sorted(os.listdir(artifact_dir)):
    artifact_path = os.path.join(artifact_dir, artifact_name)
    if not os.path.isdir(artifact_path):
        continue
    artifact_versions = []
    for version in sorted(os.listdir(artifact_path)):
        version_path = os.path.join(artifact_path, version)
        if not os.path.isdir(version_path) or 'SNAPSHOT' not in version:
            continue
        base_version = version
        jars = [f for f in os.listdir(version_path)
                if f.endswith('.jar')
                and not f.endswith('-sources.jar')
                and not f.endswith('-javadoc.jar')]
        if not jars:
            continue
        artifact_versions.append(base_version)
        build_num = 1
        for j in jars:
            m = re.search(r'-(\d+)\.jar$', j)
            if m:
                build_num = max(build_num, int(m.group(1)))
        snapshot_version = base_version.replace('-SNAPSHOT', '') + '-' + ts + '-' + str(build_num)

        sv_entries = ''
        for f_name in sorted(os.listdir(version_path)):
            if not f_name.startswith(artifact_name):
                continue
            ext_match = re.search(r'\.(jar|pom|module)$', f_name)
            if not ext_match:
                continue
            ext = ext_match.group(1)
            classifier = ''
            prefix = artifact_name + '-' + base_version
            if f_name.startswith(prefix):
                after = f_name[len(prefix):]
                cm = re.match(r'-([a-zA-Z][\w-]*)\.{}$'.format(re.escape(ext)), after)
                if cm:
                    classifier = cm.group(1)
            classifier_xml = f'<classifier>{classifier}</classifier>' if classifier else ''
            sv_entries += '''
      <snapshotVersion>
        {}<extension>{}</extension>
        <value>{}</value>
        <updated>{}</updated>
      </snapshotVersion>'''.format(classifier_xml, ext, snapshot_version, updated)

        metadata = '''<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<metadata modelVersion=\"1.1.0\">
  <groupId>{}</groupId>
  <artifactId>{}</artifactId>
  <version>{}</version>
  <versioning>
    <snapshot>
      <timestamp>{}</timestamp>
      <buildNumber>{}</buildNumber>
    </snapshot>
    <lastUpdated>{}</lastUpdated>
    <snapshotVersions>{}
    </snapshotVersions>
  </versioning>
</metadata>
'''.format(group_id, artifact_name, base_version, ts, build_num, updated, sv_entries)
        meta_path = os.path.join(version_path, 'maven-metadata.xml')
        with open(meta_path, 'w') as mf:
            mf.write(metadata)
        print(f'maven/{group_last}/{artifact_name}/{version}/maven-metadata.xml|{meta_path}')

    if artifact_versions:
        latest = artifact_versions[-1]
        version_xml = ''.join(f'\n      <version>{v}</version>' for v in artifact_versions)
        artifact_meta = '''<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<metadata>
  <groupId>{}</groupId>
  <artifactId>{}</artifactId>
  <versioning>
    <latest>{}</latest>
    <release>{}</release>
    <versions>{}
    </versions>
    <lastUpdated>{}</lastUpdated>
  </versioning>
</metadata>
'''.format(group_id, artifact_name, latest, latest, version_xml, updated)
        artifact_meta_path = os.path.join(artifact_path, 'maven-metadata.xml')
        with open(artifact_meta_path, 'w') as mf:
            mf.write(artifact_meta)
        print(f'maven/{group_last}/{artifact_name}/maven-metadata.xml|{artifact_meta_path}')
"
}

# ── Slice/verify functions (optional SPI) ───────────────────────────

provider_discover_modules() {
  local repo_dir="$1"
  python3 -c "
import xml.etree.ElementTree as ET, os, sys
ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
repo = '$repo_dir'

def get_direct_modules(pom_path):
    '''Get direct child <modules> (not from profiles) from a pom.xml.'''
    try:
        root = ET.parse(pom_path).getroot()
        mods = root.findall('m:modules/m:module', ns) or root.findall('modules/module')
        return [m.text for m in mods if m.text]
    except ET.ParseError:
        return []

def discover_recursive(pom_path, rel_prefix=''):
    '''Recursively discover all leaf modules.
    Aggregator POMs (those with <modules>) are traversed but not emitted.
    Leaf POMs (no <modules>) are emitted — they are the actual build targets.
    This ensures -pl only specifies leaf modules, so Maven does not traverse
    sub-aggregator hierarchies for modules we are NOT building, preventing
    spurious plugin dep resolution for unrelated modules.
    Profile-conditional modules are excluded (direct child search only).
    '''
    child_mods = get_direct_modules(pom_path)
    if not child_mods:
        # Leaf module: emit its relative path from repo root
        rel = rel_prefix.strip('/')
        if rel:
            print(rel)
        return
    for mod in child_mods:
        sub_rel = (rel_prefix + '/' + mod).lstrip('/')
        sub_pom = os.path.join(repo, sub_rel, 'pom.xml')
        if os.path.isfile(sub_pom):
            discover_recursive(sub_pom, sub_rel)

root_pom = os.path.join(repo, 'pom.xml')
if os.path.isfile(root_pom):
    discover_recursive(root_pom)
"
}

provider_module_graph() {
  local repo_dir="$1"
  local group_id="$2"
  python3 -c "
import xml.etree.ElementTree as ET, os
ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
repo = '$repo_dir'
gid = '$group_id'

root_pom = os.path.join(repo, 'pom.xml')
if not os.path.isfile(root_pom):
    exit(0)

def _matches(g):
    return g and (g == gid or g.startswith(gid + '.'))

def get_direct_modules(pom_path):
    try:
        root = ET.parse(pom_path).getroot()
        mods = root.findall('m:modules/m:module', ns) or root.findall('modules/module')
        return [m.text for m in mods if m.text]
    except ET.ParseError:
        return []

def discover_leaf_paths(pom_path, rel_prefix=''):
    '''Recursively discover leaf module paths (same logic as provider_discover_modules).'''
    children = get_direct_modules(pom_path)
    if not children:
        rel = rel_prefix.strip('/')
        return [rel] if rel else []
    result = []
    for mod in children:
        sub_rel = (rel_prefix + '/' + mod).lstrip('/')
        sub_pom = os.path.join(repo, sub_rel, 'pom.xml')
        if os.path.isfile(sub_pom):
            result.extend(discover_leaf_paths(sub_pom, sub_rel))
    return result

leaf_paths = discover_leaf_paths(root_pom)

# Build coord_to_leaf: groupId:artifactId -> leaf_path, for all leaf modules
# This lets us resolve a dependency like org.kie:kie-api to its leaf path.
coord_to_leaf = {}
for leaf_rel in leaf_paths:
    mp = os.path.join(repo, leaf_rel, 'pom.xml')
    if not os.path.isfile(mp):
        continue
    try:
        t = ET.parse(mp)
        gid_el = t.find('m:groupId', ns)
        aid_el = t.find('m:artifactId', ns)
        parent_gid_el = t.find('m:parent/m:groupId', ns)
        leaf_gid = gid_el.text if gid_el is not None else (parent_gid_el.text if parent_gid_el is not None else '')
        leaf_aid = aid_el.text if aid_el is not None else ''
        if leaf_aid and _matches(leaf_gid):
            coord_to_leaf[leaf_gid + ':' + leaf_aid] = leaf_rel
    except ET.ParseError:
        pass

# Build aggregator_to_leaf: groupId:artifactId -> FIRST leaf path under that aggregator.
# Aggregator POMs are not leaves themselves but get installed when Maven processes
# their subtree. Any module that depends on an aggregator POM (type=pom) needs at
# least one leaf in that subtree to be built first (which causes the aggregator POM
# to be installed). We map each aggregator to its first discovered leaf descendant.
aggregator_to_leaf = {}
def _build_aggregator_map(pom_path, rel_prefix=''):
    try:
        root_e = ET.parse(pom_path).getroot()
        gid_el = root_e.find('m:groupId', ns)
        parent_gid_el = root_e.find('m:parent/m:groupId', ns)
        aid_el = root_e.find('m:artifactId', ns)
        agg_gid = gid_el.text if gid_el is not None else (parent_gid_el.text if parent_gid_el is not None else '')
        agg_aid = aid_el.text if aid_el is not None else ''
        mods = root_e.findall('m:modules/m:module', ns)
        if not mods:
            return
        coord = agg_gid + ':' + agg_aid
        if _matches(agg_gid) and coord not in coord_to_leaf and coord not in aggregator_to_leaf:
            for leaf_rel in leaf_paths:
                if leaf_rel.startswith(rel_prefix) or rel_prefix == '':
                    agg_dir = os.path.dirname(pom_path)
                    leaf_full = os.path.join(repo, leaf_rel)
                    try:
                        rel = os.path.relpath(leaf_full, agg_dir)
                        if not rel.startswith('..'):
                            aggregator_to_leaf[coord] = leaf_rel
                            break
                    except ValueError:
                        pass
        for mod in mods:
            if mod.text:
                sub_rel = (rel_prefix + '/' + mod.text).lstrip('/')
                sub_pom = os.path.join(repo, sub_rel, 'pom.xml')
                if os.path.isfile(sub_pom):
                    _build_aggregator_map(sub_pom, sub_rel)
    except ET.ParseError:
        pass

_build_aggregator_map(root_pom)

def collect_leaf_deps(leaf_pom, leaf_rel):
    '''Find all local dependencies for a leaf module by walking its parent POM chain.

    Parent chain walking is required because Maven inherits <dependencies> declared
    in parent aggregator POMs. We use a direct child XPath ('m:dependencies/m:dependency',
    not './/') so we match only the top-level <dependencies> block — this skips
    <dependencyManagement><dependencies> entries, which are version pinning only
    and would add false edges to the graph.

    Plugin deps in <build><plugins><plugin><dependencies> from the leaf's own pom
    are also included (e.g. exec-maven-plugin needing a sibling JAR at build time).
    Plugin deps from parent POMs are skipped — they live in <pluginManagement> and
    only become active deps when a child module explicitly activates them.
    '''
    deps = set()
    visited = set()
    to_visit = [leaf_pom]
    while to_visit:
        path = to_visit.pop()
        if path in visited or not os.path.isfile(path):
            continue
        visited.add(path)
        try:
            t = ET.parse(path)
            root = t.getroot()
            # Direct <dependencies> (NOT inside <dependencyManagement>).
            # 'm:dependencies/m:dependency' is a direct-child search — it does NOT
            # descend into '<dependencyManagement><dependencies><dependency>'.
            # Direct <dependencies> AND profile <dependencies> — both create build-time
            # ordering constraints. Profile deps declare parallel-build ordering and
            # must be included even though profiles are conditional.
            dep_elements = list(root.findall('m:dependencies/m:dependency', ns))
            dep_elements += list(root.findall('m:profiles/m:profile/m:dependencies/m:dependency', ns))
            for dep in dep_elements:
                g = dep.find('m:groupId', ns)
                a = dep.find('m:artifactId', ns)
                if g is not None and a is not None and _matches(g.text):
                    dep_leaf = coord_to_leaf.get(g.text + ':' + a.text)
                    # Quarkus synthesizes *-deployment JARs from their base extension at
                    # build time — no source directory exists for the -deployment artifact.
                    # Map it to the base module so the topology correctly places consumers
                    # after the extension that produces the -deployment JAR.
                    if dep_leaf is None and a.text and a.text.endswith('-deployment'):
                        base_aid = a.text[:-len('-deployment')]
                        dep_leaf = coord_to_leaf.get(g.text + ':' + base_aid)
                    # Aggregator POMs (type=pom) are not leaves but get installed when
                    # Maven processes their subtree. Map to first leaf child so the consumer
                    # is placed after the aggregator's subtree in the topology.
                    if dep_leaf is None:
                        dep_leaf = aggregator_to_leaf.get(g.text + ':' + a.text)
                    if dep_leaf and dep_leaf != leaf_rel:
                        deps.add(dep_leaf)
            # Plugin deps — only from the leaf's own pom (parent pluginManagement is skipped)
            if path == leaf_pom:
                for pdep in root.findall('m:build/m:plugins/m:plugin/m:dependencies/m:dependency', ns):
                    g = pdep.find('m:groupId', ns)
                    a = pdep.find('m:artifactId', ns)
                    if g is not None and a is not None and _matches(g.text):
                        dep_leaf = coord_to_leaf.get(g.text + ':' + a.text)
                        if dep_leaf is None and a.text and a.text.endswith('-deployment'):
                            base_aid = a.text[:-len('-deployment')]
                            dep_leaf = coord_to_leaf.get(g.text + ':' + base_aid)
                        if dep_leaf is None:
                            dep_leaf = aggregator_to_leaf.get(g.text + ':' + a.text)
                        if dep_leaf and dep_leaf != leaf_rel:
                            deps.add(dep_leaf)
            # Walk parent POM chain
            parent = root.find('m:parent', ns)
            if parent is not None:
                rel = parent.find('m:relativePath', ns)
                rel_path = rel.text if rel is not None and rel.text else '../pom.xml'
                parent_path = os.path.normpath(os.path.join(os.path.dirname(path), rel_path))
                if os.path.isfile(parent_path):
                    to_visit.append(parent_path)
        except ET.ParseError:
            pass
    return deps

for leaf_rel in leaf_paths:
    mp = os.path.join(repo, leaf_rel, 'pom.xml')
    if os.path.isfile(mp):
        deps = collect_leaf_deps(mp, leaf_rel)
        print(leaf_rel + '\t' + ','.join(deps))
    else:
        print(leaf_rel + '\t')
"
}

provider_generate_slice_file() {
  local artifact_id="$1" name="$2" modules_file="$3" repo_dir="$4" group_id="$5"
  python3 -c "
modules = [m.strip() for m in open('$modules_file') if m.strip()]
entries = '\n'.join(f'    <module>../../$repo_dir/{m}</module>' for m in modules)
print(f'''<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<!-- AUTO-GENERATED by generate-slices.py — do not edit manually. -->
<project xmlns=\"http://maven.apache.org/POM/4.0.0\"
         xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\"
         xsi:schemaLocation=\"http://maven.apache.org/POM/4.0.0 https://maven.apache.org/xsd/maven-4.0.0.xsd\">
  <modelVersion>4.0.0</modelVersion>
  <groupId>$group_id</groupId>
  <artifactId>$artifact_id</artifactId>
  <version>0.4-SNAPSHOT</version>
  <packaging>pom</packaging>
  <name>$name</name>
  <modules>
{entries}
  </modules>
</project>''')
"
}

provider_snapshot_before() {
  touch /tmp/overunity-artifact-snapshot.txt
}

provider_collect_artifacts() {
  local staging_dir="$1"
  local repos="$2"
  local cache_path="${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}"
  local artifact_group="${OVERUNITY_ARTIFACT_GROUP:-}"
  local sweep_path="${OVERUNITY_ARTIFACT_SWEEP_PATH:-}"
  local artifact_path="$cache_path${artifact_group:+/$artifact_group}"
  local artifact_sweep="$artifact_path"
  if [ -n "$sweep_path" ] && [ "$sweep_path" != "$artifact_group" ]; then
    artifact_sweep="$cache_path/$sweep_path"
  fi

  mkdir -p "$staging_dir"
  for repo in $repos; do
    [ "$repo" = "." ] && continue
    for prefix in "${artifact_group##*/}-${repo}" "${repo}"; do
      for dir in "$artifact_path"/${prefix}*/; do
        [ -d "$dir" ] || continue
        local rel="${dir#$artifact_path/}"
        cp -r "$dir" "$staging_dir/$rel"
      done
    done
  done
  if [ -d "$artifact_path" ]; then
    find "$artifact_path" -type f 2>/dev/null | while IFS= read -r f; do
      local rel="${f#$artifact_sweep/}"
      local dest="$staging_dir/$rel"
      [ -f "$dest" ] && continue
      mkdir -p "$(dirname "$dest")"
      cp "$f" "$dest"
    done
  fi
  if [ -f /tmp/overunity-artifact-snapshot.txt ] && [ -d "$artifact_sweep" ] && [ "$artifact_sweep" != "$artifact_path" ]; then
    find "$artifact_sweep" -type f -newer /tmp/overunity-artifact-snapshot.txt 2>/dev/null | while IFS= read -r f; do
      local rel="${f#$artifact_sweep/}"
      local dest="$staging_dir/$rel"
      [ -f "$dest" ] && continue
      mkdir -p "$(dirname "$dest")"
      cp "$f" "$dest"
    done
  fi
  find "$staging_dir" -name '*-20*.jar' -path '*SNAPSHOT*' -type f -not -name '*SNAPSHOT.jar' 2>/dev/null | xargs rm -f 2>/dev/null || true
  find "$staging_dir" -name '*-20*.pom' -path '*SNAPSHOT*' -type f -not -name '*SNAPSHOT.pom' 2>/dev/null | xargs rm -f 2>/dev/null || true
}

provider_restore_artifacts() {
  local artifact_dir="$1"
  local cache_path="${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}"
  local sweep_path="${OVERUNITY_ARTIFACT_SWEEP_PATH:-${OVERUNITY_ARTIFACT_GROUP:-}}"
  local m2_path="$cache_path${sweep_path:+/$sweep_path}"

  mkdir -p "$m2_path"
  cp -r "$artifact_dir"/* "$m2_path/" 2>/dev/null || true
  local timestamp
  timestamp=$(date -u +%Y%m%d%H%M%S)
  find "$m2_path" -type d -name '*-SNAPSHOT' 2>/dev/null | while IFS= read -r snap_dir; do
    local meta="$snap_dir/maven-metadata-local.xml"
    [ -f "$meta" ] && continue
    printf '<?xml version="1.0" encoding="UTF-8"?>\n<metadata>\n  <versioning>\n    <snapshot>\n      <localCopy>true</localCopy>\n    </snapshot>\n    <lastUpdated>%s</lastUpdated>\n  </versioning>\n</metadata>\n' "$timestamp" > "$meta"
  done
}

provider_augment_modules() {
  # Return comma-separated list of modules that need Quarkus augmentation.
  # Walks the reactor tree (same as provider_discover_modules) and filters
  # for modules with quarkus-maven-plugin. Excludes orphaned POMs that exist
  # on disk but aren't wired into any parent POM.
  local repo_dir="$1"
  python3 -c "
import xml.etree.ElementTree as ET, os
ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
repo = '$repo_dir'

def walk_reactor(pom_path, rel_prefix=''):
    try:
        root = ET.parse(pom_path).getroot()
    except Exception:
        return
    child_mods = root.findall('m:modules/m:module', ns) or root.findall('modules/module')
    if not child_mods:
        rel = rel_prefix.strip('/')
        if rel:
            yield rel
        return
    for m in child_mods:
        sub_rel = (rel_prefix + '/' + (m.text or '')).lstrip('/')
        sub_pom = os.path.join(repo, sub_rel, 'pom.xml')
        if os.path.isfile(sub_pom):
            yield from walk_reactor(sub_pom, sub_rel)

reactor = set(walk_reactor(os.path.join(repo, 'pom.xml')))
quarkus = set()
for mod in sorted(reactor):
    pom = os.path.join(repo, mod, 'pom.xml')
    try:
        root = ET.parse(pom).getroot()
        for plugin in root.findall('.//m:plugin', ns):
            aid = plugin.find('m:artifactId', ns)
            if aid is not None and 'quarkus-maven-plugin' in (aid.text or ''):
                quarkus.add(mod)
                # Include sibling deployment/ module if it exists in reactor.
                # Quarkus extension verification needs deployment modules in
                # the reactor, not just resolved from ~/.m2.
                parent = os.path.dirname(mod)
                if parent:
                    deploy = parent + '/deployment'
                    if deploy in reactor:
                        quarkus.add(deploy)
                break
    except Exception:
        pass
print(','.join(sorted(quarkus)))
"
}

provider_slice_flags() {
  # Maven slice mode: include the slice modules plus their ancestors (-am).
  # -am is needed because provider_module_graph tracks Java-level deps but
  # misses plugin <dependencies> which Maven must compile before the plugin runs.
  local modules="$1"
  echo "-pl $modules -am"
}

provider_test_slice_flags() {
  # Test-only slice mode: no -am needed. All JARs are pre-installed in ~/.m2
  # from the augment+assemble artifact. -am would re-run tests for ancestor
  # modules, defeating the purpose of slicing.
  local modules="$1"
  echo "-pl $modules"
}

provider_preflight_check() {
  local repo="$1"
  local cache_path="${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}"
  local artifact_group="${OVERUNITY_ARTIFACT_GROUP:-}"
  local artifact_path="$cache_path${artifact_group:+/$artifact_group}"
  [ -f "$repo/pom.xml" ] || return 0
  local manifest="/tmp/warm-manifest.txt"
  if [ -f "$manifest" ]; then
    local missing=0
    local checked=0
    while IFS= read -r rel_path; do
      [ -z "$rel_path" ] && continue
      checked=$((checked + 1))
      if [ ! -f "$cache_path/$rel_path" ]; then
        missing=$((missing + 1))
        if [ "$missing" -le 5 ]; then
          echo "::error::Preflight: missing from warm cache: $rel_path"
        fi
      fi
    done < "$manifest"
    if [ "$missing" -gt 0 ]; then
      echo "::error::Preflight: $missing of $checked warm-cache files missing from $cache_path. Air-gap violated — deps should all come from warm cache."
      return 1
    fi
    echo "::notice::Preflight: $checked warm-cache files verified"
  else
    local snap_dirs
    snap_dirs=$(find "$artifact_path" -type d -name '*-SNAPSHOT' 2>/dev/null | head -1)
    if [ -z "$snap_dirs" ] && [ -n "$artifact_group" ]; then
      echo "::warning::Preflight: no SNAPSHOT artifacts in $artifact_path — warm cache may be incomplete (no manifest found)"
    fi
  fi
}

provider_test_setup() {
  # Maven test deps come from ~/.m2 — no workspace setup needed.
  :
}

provider_apply_slice_excludes() {
  # Maven -pl is already exclusive — excludes are implicit. No-op.
  echo "$1"
}

provider_verify_artifacts() {
  local repo="$1" cache_path="$2" artifact_group="$3"
  local group_id="${artifact_group//\//.}"
  python3 -c "
import xml.etree.ElementTree as ET, os, sys
ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
repo = '$repo'
cache = '$cache_path'
ag = '$artifact_group'
gid = '$group_id'
artifact_dir = os.path.join(cache, ag) if ag else cache

if not gid or not os.path.isfile(os.path.join(repo, 'pom.xml')):
    sys.exit(0)

own_modules = set()
for root, dirs, files in os.walk(repo):
    if 'pom.xml' in files and root != repo:
        try:
            t = ET.parse(os.path.join(root, 'pom.xml'))
            a = t.find('m:artifactId', ns)
            if a is not None and a.text:
                own_modules.add(a.text)
        except: pass

try:
    tree = ET.parse(os.path.join(repo, 'pom.xml'))
except:
    sys.exit(0)

missing = 0
corrupt = 0
verified = 0
for dep in tree.findall('.//m:dependencies/m:dependency', ns):
    g = dep.find('m:groupId', ns)
    a = dep.find('m:artifactId', ns)
    if g is None or a is None or g.text != gid:
        continue
    if a.text in own_modules:
        continue
    name = a.text
    d = os.path.join(artifact_dir, name)
    if not os.path.isdir(d):
        print(f'MISSING {name}')
        missing += 1
        continue
    found_jar = False
    for subdir, _, files in os.walk(d):
        for f in files:
            if f.endswith('.jar') and not f.endswith(('-sources.jar', '-javadoc.jar')):
                path = os.path.join(subdir, f)
                with open(path, 'rb') as fh:
                    magic = fh.read(4)
                if magic != b'PK\x03\x04':
                    print(f'CORRUPT {name}')
                    corrupt += 1
                else:
                    print(f'VERIFIED {name}')
                    verified += 1
                found_jar = True
                break
        if found_jar:
            break
    if not found_jar:
        print(f'MISSING {name}')
        missing += 1

if corrupt > 0:
    sys.exit(1)
elif missing > 0:
    sys.exit(2)
sys.exit(0)
"
}

provider_rerun_failed_tests_cmd() {
  local repo="$1"
  local build_file="$2"
  local failed_tests_file="$3"
  local tests=""
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    local converted
    converted=$(echo "$line" | sed 's/\.\([^.]*\)$/#\1/')
    if [ -z "$tests" ]; then
      tests="$converted"
    else
      tests="$tests,$converted"
    fi
  done < "$failed_tests_file"
  echo "mvn test -f $build_file -Dtest=$tests ${OVERUNITY_BUILD_FLAGS:-} --batch-mode -ntp"
}

# ── Setup lifecycle hooks ────────────────────────────────────────

provider_needs_jdk() { return 0; }
provider_needs_node() { return 1; }
provider_setup_toolchain() { echo ""; }

provider_configure_settings() {
  local settings_path="${1:-$HOME/.m2/settings.xml}"
  mkdir -p "$(dirname "$settings_path")"
  if [ ! -f "$settings_path" ]; then
    echo '<?xml version="1.0"?><settings></settings>' > "$settings_path"
  fi
  local args="$settings_path"
  if [ -n "${MAVEN_MIRROR_URL:-}" ]; then
    args="$args --mirror-url $MAVEN_MIRROR_URL"
  fi
  if [ -n "${MAVEN_PROXY_URL:-}" ]; then
    args="$args --proxy-url $MAVEN_PROXY_URL"
  fi
  local scripts_dir
  scripts_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  python3 "$scripts_dir/configure-maven-settings.py" $args --offline
}

provider_cache_key_pattern() { echo "**/*.xml"; }
provider_accepts_build_flags() { return 0; }

provider_purge_stale() {
  local artifact_path="$1"
  shift
  if [ -z "$artifact_path" ] || [ ! -d "$artifact_path" ]; then
    return 0
  fi
  for repo in "$@"; do
    for dir in "$artifact_path"/*-"${repo}"*/ "$artifact_path"/"${repo}"*/; do
      [ -d "$dir" ] || continue
      rm -rf "$dir"
      echo "::notice::Purged stale SNAPSHOT: $(basename "$dir")"
    done
  done
}

provider_warm_dependencies() { :; }
provider_module_exists() { [ -f "$1/pom.xml" ]; }

# ── Build flag assembly ───────────────────────────────────────────

provider_build_flags() {
  local BUILD_MODE="${1:-compile}"
  local FLAGS="--batch-mode -ntp -nsu -DinstallAtEnd=true"
  if [ "$BUILD_MODE" = "compile" ]; then
    FLAGS="$FLAGS -DskipTests"
  fi
  if [ "${OVERUNITY_SKIP_QUALITY_GATES:-false}" = "true" ]; then
    FLAGS="$FLAGS -Dcheckstyle.skip=true -Dformatter.skip=true -Darchunit.skip=true -Dpmd.skip=true -Dspotbugs.skip=true -Dspotless.check.skip=true -Dsurefire.redirectTestOutputToFile=true"
  fi
  echo "$FLAGS"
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

  FLAGS=$(provider_build_flags "$BUILD_MODE")

  echo "build-flags=$FLAGS" >> "$GITHUB_OUTPUT"
  echo "build-args=$BUILD_ARGS" >> "$GITHUB_OUTPUT"

  if [ "$WRITE_ENV" = "true" ]; then
    echo "MVN_COMMON=$FLAGS" >> "$GITHUB_ENV"
    echo "MAVEN_ARGS=$BUILD_ARGS" >> "$GITHUB_ENV"
  fi

  echo "::notice::build-flags=$FLAGS build-args=$BUILD_ARGS"
fi
