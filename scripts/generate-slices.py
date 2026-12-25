#!/usr/bin/env python3
"""
generate-slices.py — auto-assign repo modules to parallel build slices.

Reads pipeline.yaml for levels with slices: N, calls the build provider
to discover modules and their dependencies, then bin-packs independent
modules into N balanced slices.

Why this exists:
  Static aggregator files drift when repos add modules. Platform had 243
  modules but static slices only covered 173 — 70 modules silently untested.
  This script runs at build time so every module is always assigned.

Algorithm:
  1. Call provider_discover_modules to list repo modules
  2. Call provider_module_graph to get intra-repo dependencies
  3. Build intra-repo dependency graph
  4. Topological sort: modules depended on by others go to "base"
  5. Remaining modules are independent — bin-pack into N slices
     balanced by estimated build time
  6. Call provider_generate_slice_file to write aggregator files

Build time estimation (when no dashboard history is available):
  - Module has src/main/webui/ or package.json → 10 min (frontend)
  - Module has @QuarkusTest in test sources     → 3 min (integration)
  - Module has test sources                     → 1 min (unit tests)
  - Module has no test sources                  → 0.5 min (compile only)

Usage:
  python3 scripts/generate-slices.py                    # generate for all sliceable levels
  python3 scripts/generate-slices.py --dry-run           # print assignments without writing
  python3 scripts/generate-slices.py --level L0          # generate for one level only
"""

import os
import sys
import json
import argparse
import subprocess
import tempfile
from collections import defaultdict


SLICE_LABELS = 'abcdefghijklmnopqrstuvwxyz'


def get_provider_sh():
    provider = os.environ.get('OVERUNITY_BUILD_PROVIDER', 'maven')
    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(scripts_dir, 'providers', provider, 'provider.sh')


def call_provider(fn_call, fatal=False):
    provider_sh = get_provider_sh()
    result = subprocess.run(
        ['bash', '-c', f'source "{provider_sh}" && {fn_call}'],
        capture_output=True, text=True)
    if result.returncode != 0 and result.stderr:
        print(f'  WARN: provider call failed: {fn_call}', file=sys.stderr)
        print(f'  {result.stderr.strip()}', file=sys.stderr)
        if fatal:
            sys.exit(1)
    return result.stdout


def load_config(config_path):
    """Load artifact-group, artifact-sweep-path, and org from overunity.yaml.

    Returns (group_id, org) where group_id is dot-form (io.myorg).
    For the dependency graph, use artifact-sweep-path (broader) if set,
    so cross-group deps (org.kie → org.drools) are captured correctly.
    artifact-group only covers one Maven group and misses intra-project
    cross-group dependencies in multi-group projects like KIE.
    Returns ('', '') if the file doesn't exist.
    """
    if not os.path.isfile(config_path):
        return '', ''
    try:
        import yaml
    except ImportError:
        return '', ''
    with open(config_path) as f:
        raw = yaml.safe_load(f) or {}
    build = raw.get('build', {})
    artifact_group = build.get('artifact-group', '')
    # Use sweep-path for dependency graph so cross-group deps are included.
    sweep_path = build.get('artifact-sweep-path', artifact_group)
    group_id = sweep_path.replace('/', '.') if sweep_path else ''
    org = raw.get('org', '')
    return group_id, org


def discover_modules(repo_dir):
    output = call_provider(f'provider_discover_modules "{repo_dir}"')
    return [m for m in output.strip().split('\n') if m]


def build_dependency_graph(repo_dir, modules, group_id):
    """Build intra-repo dependency graph using provider_module_graph.

    Returns:
      dependents: maps module → set of modules that depend on it
      deps_of: maps module → set of modules it depends on
    """
    output = call_provider(f'provider_module_graph "{repo_dir}" "{group_id}"')
    module_set = set(modules)
    dependents = defaultdict(set)
    deps_of = defaultdict(set)

    for line in output.strip().split('\n'):
        if not line:
            continue
        parts = line.split('\t')
        mod = parts[0]
        dep_dirs = [d for d in (parts[1].split(',') if len(parts) > 1 and parts[1] else []) if d]
        for dep in dep_dirs:
            if dep != mod and dep in module_set:
                dependents[dep].add(mod)
                deps_of[mod].add(dep)

    return dependents, deps_of


def generate_slice_file(artifact_id, name, modules, repo_dir, group_id, output_path):
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('\n'.join(modules) + '\n')
        modules_file = f.name
    try:
        content = call_provider(
            f'provider_generate_slice_file "{artifact_id}" "{name}" '
            f'"{modules_file}" "{repo_dir}" "{group_id}"',
            fatal=True)
        with open(output_path, 'w') as out:
            out.write(content)
    finally:
        os.unlink(modules_file)


def estimate_build_time(module_dir):
    """Estimate build time in minutes based on module characteristics.

    Why these heuristics: without dashboard history (first run, new module),
    we need a reasonable estimate. Frontend modules with node_modules take
    ~10 min. Quarkus integration tests boot the container (~3 min).
    Plain unit tests are fast (~1 min). Compile-only is trivial (~0.5 min).
    """
    if (os.path.isfile(os.path.join(module_dir, 'package.json')) or
            os.path.isdir(os.path.join(module_dir, 'src', 'main', 'webui'))):
        return 10.0

    test_dir = os.path.join(module_dir, 'src', 'test')
    if not os.path.isdir(test_dir):
        return 0.5

    has_quarkus_test = False
    for root, dirs, files in os.walk(test_dir):
        for f in files:
            if f.endswith('.java'):
                try:
                    content = open(os.path.join(root, f), 'r').read()
                    if '@QuarkusTest' in content or '@QuarkusIntegrationTest' in content:
                        has_quarkus_test = True
                        break
                except (IOError, UnicodeDecodeError):
                    pass
        if has_quarkus_test:
            break

    return 3.0 if has_quarkus_test else 1.0


def assign_modules(modules, dependents, deps_of, n_slices, repo_dir):
    """Assign modules to base + N slices with balanced distribution.

    Strategy:
    1. Base = modules depended on by many others (threshold: >2 direct
       dependents within the repo). These are foundational — platform-api,
       testing, config-core, etc. Also includes their transitive deps.
    2. After removing base, find connected components in the remaining graph.
    3. Bin-pack components into N slices by total estimated time.

    Why connected components: modules in the same component depend on each
    other, so they MUST be in the same slice (slices run on separate runners
    and can't share artifacts). By packing whole components, we guarantee
    each slice is self-contained (plus base).

    The dependent-count threshold (>2) is a balance knob: lower = smaller
    base + more components, higher = larger base + fewer but bigger components.
    With platform's tree, >2 gives a reasonable split.
    """
    base = set()
    for mod in modules:
        if len(dependents.get(mod, set())) > 2:
            base.add(mod)

    # Generator-pinning heuristic: modules using code generators (e.g.
    # Jandex-based generators in Maven/Quarkus) must be in the same build
    # invocation as their dependencies. Check for generator plugins in
    # build files — only fires when pom.xml exists (Maven repos).
    for mod in modules:
        pom_path = os.path.join(repo_dir, mod, 'pom.xml')
        if not os.path.isfile(pom_path):
            continue
        try:
            import xml.etree.ElementTree as ET
            ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
            tree = ET.parse(pom_path)
            for plugin in tree.findall('.//m:plugin', ns):
                aid = plugin.find('m:artifactId', ns)
                if aid is not None and aid.text and 'generator' in aid.text:
                    base.add(mod)
                    for dep in deps_of.get(mod, set()):
                        base.add(dep)
                    break
        except Exception:
            pass

    changed = True
    while changed:
        changed = False
        for mod in list(base):
            for dep in deps_of.get(mod, set()):
                if dep not in base:
                    base.add(dep)
                    changed = True

    remaining = [m for m in modules if m not in base]
    if not remaining:
        return base, [[] for _ in range(n_slices)], [0.0] * n_slices

    adj = defaultdict(set)
    for mod in remaining:
        for dep in deps_of.get(mod, set()):
            if dep in remaining and dep != mod:
                adj[mod].add(dep)
                adj[dep].add(mod)
        for child in dependents.get(mod, set()):
            if child in remaining and child != mod:
                adj[mod].add(child)
                adj[child].add(mod)

    visited = set()
    components = []
    for mod in remaining:
        if mod in visited:
            continue
        component = []
        queue = [mod]
        while queue:
            m = queue.pop()
            if m in visited:
                continue
            visited.add(m)
            component.append(m)
            for neighbor in adj.get(m, set()):
                if neighbor not in visited:
                    queue.append(neighbor)
        components.append(component)

    comp_times = []
    for comp in components:
        total = sum(estimate_build_time(os.path.join(repo_dir, m)) for m in comp)
        comp_times.append((comp, total))
    comp_times.sort(key=lambda x: x[1], reverse=True)

    slices = [[] for _ in range(n_slices)]
    slice_times = [0.0] * n_slices

    for comp, time in comp_times:
        lightest = min(range(n_slices), key=lambda i: slice_times[i])
        slices[lightest].extend(comp)
        slice_times[lightest] += time

    return base, slices, slice_times


def topo_sort(modules, deps_of):
    """Topological sort of modules respecting dependencies."""
    visited = set()
    result = []

    def visit(mod):
        if mod in visited:
            return
        visited.add(mod)
        for dep in deps_of.get(mod, set()):
            if dep in modules:
                visit(dep)
        result.append(mod)

    for mod in sorted(modules):
        visit(mod)
    return result


def process_level(level, repo_root, output_dir, dry_run=False, group_id='', org=''):
    """Process a single sliceable level."""
    level_id = level['id']
    repos = level.get('repos', [])
    n_slices = level.get('slices', 0)

    if not repos or len(repos) != 1 or n_slices <= 0:
        return None

    repo_name = repos[0]
    repo_dir = os.path.join(repo_root, repo_name)

    if not os.path.isdir(repo_dir):
        print(f'  SKIP {level_id}: repo dir {repo_dir} not found')
        return None

    modules = discover_modules(repo_dir)
    if not modules:
        print(f'  SKIP {level_id}: no modules discovered in {repo_dir}')
        return None

    dependents, deps_of = build_dependency_graph(repo_dir, modules, group_id)

    base_modules, slices, slice_times = assign_modules(
        modules, dependents, deps_of, n_slices, repo_dir)

    result = {
        'level': level_id,
        'repo': repo_name,
        'total_modules': len(modules),
        'base': sorted(list(base_modules)),
        'base_count': len(base_modules),
        'slices': {},
    }

    total_slice_time = sum(slice_times)
    mean_time = total_slice_time / n_slices if n_slices > 0 else 0
    base_time = sum(estimate_build_time(os.path.join(repo_dir, m)) for m in base_modules)

    print(f'\n  {level_id} ({repo_name}): {len(modules)} modules → '
          f'base({len(base_modules)}, est {base_time:.0f} min) + {n_slices} slices')

    for i, slice_mods in enumerate(slices):
        label = SLICE_LABELS[i]
        result['slices'][label] = sorted(slice_mods)
        print(f'    slice {label}: {len(slice_mods)} modules, '
              f'est {slice_times[i]:.1f} min')

        if mean_time > 0 and slice_times[i] > mean_time * 1.3:
            print(f'    ⚠ slice {label} is {slice_times[i]/mean_time:.0%} of mean '
                  f'— consider increasing slice count')

    if dry_run:
        return result

    slice_dir = os.path.join(output_dir, f'{repo_name}-slices')
    os.makedirs(slice_dir, exist_ok=True)

    base_sorted = topo_sort(base_modules, deps_of)
    generate_slice_file(
        f'{org}-{repo_name}-aggregator-base',
        f'{org.title()} :: {repo_name.title()} :: Base',
        base_sorted, repo_name, group_id,
        os.path.join(slice_dir, 'aggregator-base.xml'))

    for i, slice_mods in enumerate(slices):
        label = SLICE_LABELS[i]
        generate_slice_file(
            f'{org}-{repo_name}-aggregator-slice-{label}',
            f'{org.title()} :: {repo_name.title()} :: Slice {label.upper()}',
            slice_mods, repo_name, group_id,
            os.path.join(slice_dir, f'aggregator-slice-{label}.xml'))

    print(f'    → wrote {1 + len(slices)} files to {slice_dir}/')
    return result


def main():
    parser = argparse.ArgumentParser(description='Generate dynamic slice assignments')
    parser.add_argument('--dry-run', action='store_true',
                        help='Print assignments without writing files')
    parser.add_argument('--level', type=str, default=None,
                        help='Process only this level (e.g. L0)')
    parser.add_argument('--pipeline', type=str, default='docs/pipeline.yaml',
                        help='Path to pipeline.yaml')
    parser.add_argument('--output', type=str, default='build',
                        help='Output directory for slice files')
    parser.add_argument('--config', type=str, default='overunity.yaml',
                        help='Path to overunity.yaml')
    parser.add_argument('--provider', type=str, default=None,
                        help='Provider name (default: from OVERUNITY_BUILD_PROVIDER env)')
    args = parser.parse_args()

    if args.provider:
        os.environ['OVERUNITY_BUILD_PROVIDER'] = args.provider

    group_id, org = load_config(args.config)
    if not args.dry_run and (not group_id or not org):
        print(f'ERROR: {args.config} must define build.artifact-group '
              f'and org (or use --dry-run)', file=sys.stderr)
        sys.exit(1)

    try:
        import yaml
    except ImportError:
        print('ERROR: PyYAML not installed. Run: pip install pyyaml', file=sys.stderr)
        sys.exit(1)

    if not os.path.isfile(args.pipeline):
        print(f'ERROR: {args.pipeline} not found', file=sys.stderr)
        sys.exit(1)

    with open(args.pipeline) as f:
        pipeline = yaml.safe_load(f)

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(args.pipeline)))
    if not repo_root:
        repo_root = '.'

    print(f'=== Dynamic slice assignment ===')
    print(f'  pipeline: {args.pipeline}')
    print(f'  repo root: {repo_root}')
    if args.dry_run:
        print(f'  mode: DRY RUN (no files written)')

    results = []
    for level in pipeline.get('levels', []):
        if args.level and level['id'] != args.level:
            continue
        if level.get('slices'):
            result = process_level(level, repo_root, args.output, dry_run=args.dry_run, group_id=group_id, org=org)
            if result:
                results.append(result)

    if not results:
        print('\n  No sliceable levels found (need repos: [name] + slices: N)')
        return

    if not args.dry_run:
        summary_path = os.path.join(args.output, 'slice-assignments.json')
        with open(summary_path, 'w') as f:
            json.dump(results, f, indent=2)
        print(f'\n  → summary: {summary_path}')

    print(f'\n=== Done: {len(results)} levels processed ===')


if __name__ == '__main__':
    main()
