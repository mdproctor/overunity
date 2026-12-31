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


def get_provider_sh(provider=None):
    if provider is None:
        provider = os.environ.get('OVERUNITY_BUILD_PROVIDER', 'maven')
    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(scripts_dir, 'providers', provider, 'provider.sh')


def call_provider(fn_call, fatal=False, provider=None):
    provider_sh = get_provider_sh(provider)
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


def discover_modules(repo_dir, provider=None):
    output = call_provider(f'provider_discover_modules "{repo_dir}"', provider=provider)
    return [m for m in output.strip().split('\n') if m]


def build_dependency_graph(repo_dir, modules, group_id, provider=None):
    """Build intra-repo dependency graph using provider_module_graph.

    Returns:
      dependents: maps module → set of modules that depend on it
      deps_of: maps module → set of modules it depends on
    """
    output = call_provider(f'provider_module_graph "{repo_dir}" "{group_id}"', provider=provider)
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


def generate_slice_file(artifact_id, name, modules, repo_dir, group_id, output_path, provider=None):
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('\n'.join(modules) + '\n')
        modules_file = f.name
    try:
        content = call_provider(
            f'provider_generate_slice_file "{artifact_id}" "{name}" '
            f'"{modules_file}" "{repo_dir}" "{group_id}"',
            fatal=True, provider=provider)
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


def has_test_sources(module_dir):
    """Return True if a module has runnable tests.

    Maven modules: check for src/test/ directory (Java convention).
    pnpm/npm packages: check for a 'test' script in package.json.
    Checking src/test/ for pnpm packages detects only Maven-hybrid packages
    (embedded Maven builds) — not the TypeScript tests that live under
    __tests__/, tests/, or *.test.ts files. The correct signal for pnpm is
    the presence of a 'test' script in package.json.
    """
    pkg_json = os.path.join(module_dir, 'package.json')
    if os.path.isfile(pkg_json):
        try:
            import json as _json
            with open(pkg_json) as f:
                pkg = _json.load(f)
            return 'test' in pkg.get('scripts', {})
        except Exception:
            pass
    return os.path.isdir(os.path.join(module_dir, 'src', 'test'))


def assign_test_modules(modules, n_slices, repo_dir):
    """Flat bin-pack by estimated test time for test-only levels.

    For test slices: all JARs are pre-built in ~/.m2 (from augment+assemble).
    Module tests are independent — no -am, no connected components, no base.
    Pure load-balancing by estimated test time.

    Only includes modules that have runnable tests.
    Modules without tests are skipped — there is nothing to run.
    """
    test_modules = [m for m in modules
                    if has_test_sources(os.path.join(repo_dir, m))]

    times = [(m, estimate_build_time(os.path.join(repo_dir, m))) for m in test_modules]
    times.sort(key=lambda x: x[1], reverse=True)

    slices = [[] for _ in range(n_slices)]
    slice_times = [0.0] * n_slices

    for mod, t in times:
        lightest = min(range(n_slices), key=lambda i: slice_times[i])
        slices[lightest].append(mod)
        slice_times[lightest] += t

    return set(), slices, slice_times


def assign_modules(modules, dependents, deps_of, n_slices, repo_dir, pins=None):
    """Assign modules to base + N slices with balanced distribution.

    Strategy:
    1. Base = modules depended on by many others (threshold: >2 direct
       dependents within the repo). These are foundational — platform-api,
       testing, config-core, etc. Also includes their transitive deps.
    2. Pinned modules (from slice-pins: in pipeline.yaml) are pre-assigned
       to their designated slice before auto-balancing runs.
    3. After removing base and pinned modules, find connected components in
       the remaining graph.
    4. Bin-pack components into N slices by total estimated time, starting
       from the already-accumulated time of pinned modules per slice.

    Why connected components: modules in the same component depend on each
    other, so they MUST be in the same slice (slices run on separate runners
    and can't share artifacts). By packing whole components, we guarantee
    each slice is self-contained (plus base).

    The dependent-count threshold (>2) is a balance knob: lower = smaller
    base + more components, higher = larger base + fewer but bigger components.
    With platform's tree, >2 gives a reasonable split.
    """
    module_set = set(modules)
    pins = {m: label for m, label in (pins or {}).items() if m in module_set}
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

    # Warn about pins that landed in base (dependents make them un-sliceable)
    for mod in list(pins):
        if mod in base:
            print(f'    ⚠ slice-pin {mod}→{pins[mod]}: module is in base (has dependents), ignoring',
                  file=sys.stderr)
            del pins[mod]

    # Pre-assign pinned modules to their designated slices
    slices = [[] for _ in range(n_slices)]
    slice_times = [0.0] * n_slices
    pinned_set = set()
    for mod, label in pins.items():
        if label not in SLICE_LABELS[:n_slices]:
            print(f'    ⚠ slice-pin {mod}→{label}: label out of range for {n_slices} slices, skipping',
                  file=sys.stderr)
            continue
        idx = SLICE_LABELS.index(label)
        slices[idx].append(mod)
        slice_times[idx] += estimate_build_time(os.path.join(repo_dir, mod))
        pinned_set.add(mod)

    # Guard: warn if a pinned module has dependents in the unpinned pool.
    # Those slices will rebuild the pinned module as a transitive dep — a silent
    # redundant build that defeats the purpose of pinning.
    free_set = set(m for m in remaining if m not in pinned_set)
    for mod, label in pins.items():
        if mod not in pinned_set:
            continue  # pin was skipped (out-of-range label)
        spill = [child for child in dependents.get(mod, set()) if child in free_set]
        if spill:
            print(f'    ⚠ slice-pin {mod}→{label}: {len(spill)} dependent(s) in unpinned pool '
                  f'({", ".join(sorted(spill)[:3])}{"…" if len(spill) > 3 else ""}) — '
                  f'those slices will rebuild {mod} transitively. '
                  f'Consider pinning dependents or moving {mod} to base.',
                  file=sys.stderr)

    # Build connected components from free (unpinned) remaining modules
    free = [m for m in remaining if m not in pinned_set]

    adj = defaultdict(set)
    for mod in free:
        for dep in deps_of.get(mod, set()):
            if dep in free and dep != mod:
                adj[mod].add(dep)
                adj[dep].add(mod)
        for child in dependents.get(mod, set()):
            if child in free and child != mod:
                adj[mod].add(child)
                adj[child].add(mod)

    visited = set()
    components = []
    for mod in free:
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

    for comp, time in comp_times:
        lightest = min(range(n_slices), key=lambda i: slice_times[i])
        slices[lightest].extend(comp)
        slice_times[lightest] += time

    # Integrity check: no module should appear in more than one slice.
    seen = {}
    for i, sl in enumerate(slices):
        for mod in sl:
            if mod in seen:
                label_a = SLICE_LABELS[seen[mod]]
                label_b = SLICE_LABELS[i]
                print(f'    ✗ BUG: {mod} assigned to both slice-{label_a} and slice-{label_b} '
                      f'— this causes redundant builds. File a bug.',
                      file=sys.stderr)
            else:
                seen[mod] = i

    return base, slices, slice_times


def _build_npm_name_map(repo_dir):
    """Map npm package names to relative directory paths."""
    import glob
    name_to_path = {}
    for pkg_json in glob.glob(os.path.join(repo_dir, '*/*/package.json')):
        try:
            with open(pkg_json) as f:
                pkg = json.load(f)
            name = pkg.get('name', '')
            if name:
                name_to_path[name] = os.path.relpath(os.path.dirname(pkg_json), repo_dir)
        except Exception:
            pass
    return name_to_path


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
    # Per-level provider override: levels can specify provider: npm to use pnpm
    # workspace slicing instead of Maven POM graph analysis.
    level_provider = level.get('provider') or os.environ.get('OVERUNITY_BUILD_PROVIDER', 'maven')

    if not repos or len(repos) != 1 or n_slices <= 0:
        return None

    repo_name = repos[0]
    repo_dir = os.path.join(repo_root, repo_name)

    if not os.path.isdir(repo_dir):
        print(f'  SKIP {level_id}: repo dir {repo_dir} not found')
        return None

    modules = discover_modules(repo_dir, provider=level_provider)
    if not modules:
        print(f'  SKIP {level_id}: no modules discovered in {repo_dir}')
        return None

    mode = level.get('mode', '')
    deps_of = {}
    slice_excludes = level.get('slice-excludes', [])

    if mode == 'test':
        base_modules, slices, slice_times = assign_test_modules(modules, n_slices, repo_dir)
        total_testable = sum(len(s) for s in slices)
        print(f'\n  {level_id} ({repo_name}): {len(modules)} modules → '
              f'{total_testable} with tests → {n_slices} test slices [mode: test]')
    else:
        dependents, deps_of = build_dependency_graph(repo_dir, modules, group_id, provider=level_provider)
        pins = level.get('slice-pins', {})
        base_modules, slices, slice_times = assign_modules(
            modules, dependents, deps_of, n_slices, repo_dir, pins=pins)

    if slice_excludes:
        exclude_paths = set()
        if level_provider in ('npm', 'pnpm'):
            name_to_path = _build_npm_name_map(repo_dir)
            for exc in slice_excludes:
                path = name_to_path.get(exc, exc)
                exclude_paths.add(path)
        else:
            exclude_paths = set(slice_excludes)
        before = len(base_modules)
        base_modules -= exclude_paths
        for sl in slices:
            sl[:] = [m for m in sl if m not in exclude_paths]
        removed = before - len(base_modules) + sum(1 for e in exclude_paths if e not in base_modules)
        if exclude_paths:
            print(f'    slice-excludes: removed {len(exclude_paths)} package(s) from slice assignments')

    result = {
        'level': level_id,
        'repo': repo_name,
        'total_modules': len(modules),
        'base': sorted(list(base_modules)),
        'base_count': len(base_modules),
        'slice_excludes': slice_excludes,
        'slices': {},
    }

    total_slice_time = sum(slice_times)
    mean_time = total_slice_time / n_slices if n_slices > 0 else 0
    if mode != 'test':
        base_time = sum(estimate_build_time(os.path.join(repo_dir, m)) for m in base_modules)
        pins = level.get('slice-pins', {})
        pins_str = f', {len(pins)} pinned' if pins else ''
        print(f'\n  {level_id} ({repo_name}): {len(modules)} modules → '
              f'base({len(base_modules)}, est {base_time:.0f} min) + {n_slices} slices{pins_str}')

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

    if mode == 'test':
        # Test mode: slice-assignments.json is sufficient; build-level.sh uses
        # provider_test_slice_flags(-pl without -am) rather than aggregator XMLs.
        return result

    slice_dir = os.path.join(output_dir, f'{repo_name}-slices')
    os.makedirs(slice_dir, exist_ok=True)

    base_sorted = topo_sort(base_modules, deps_of)
    generate_slice_file(
        f'{org}-{repo_name}-aggregator-base',
        f'{org.title()} :: {repo_name.title()} :: Base',
        base_sorted, repo_name, group_id,
        os.path.join(slice_dir, 'aggregator-base.xml'),
        provider=level_provider)

    for i, slice_mods in enumerate(slices):
        label = SLICE_LABELS[i]
        generate_slice_file(
            f'{org}-{repo_name}-aggregator-slice-{label}',
            f'{org.title()} :: {repo_name.title()} :: Slice {label.upper()}',
            slice_mods, repo_name, group_id,
            os.path.join(slice_dir, f'aggregator-slice-{label}.xml'),
            provider=level_provider)

    print(f'    → wrote {1 + len(slices)} files to {slice_dir}/')
    return result


def collapse_topo_levels(levels, min_modules=10):
    """Merge small topological levels into 2 practical compile levels.

    Many projects have a large root level (depth 0) followed by many small
    chain levels (depths 1-N). Running each chain level as a separate GitHub
    Actions level adds ~30s overhead per level. This function collapses them:

    - Level A: depth 0 (all truly independent root modules) → N runners
    - Level B: depths 1-N merged (all chain modules, Maven sorts internally)
               → N runners, split by connected components within the chain

    Why this is correct: Level B modules only depend on Level A modules
    (which are pre-built). Within Level B, the dependency chains are
    independent of each other (connected components), so splitting across
    runners works without -am.
    """
    if len(levels) <= 2:
        return levels  # Already simple enough

    roots = levels[0]  # Depth 0: truly independent
    chains = []
    for level in levels[1:]:
        chains.extend(level)

    if len(chains) < min_modules:
        return [roots, chains] if chains else [roots]

    return [roots, sorted(chains)]


def compute_topological_levels(modules, deps_of):
    """Compute topological depth levels of the module DAG.

    Returns list of sets: levels[0] = root modules (no deps in module set),
    levels[1] = modules whose only deps are in levels[0], etc.

    Every module appears in exactly one level. Modules at the same level
    are independent of each other — they can be built in parallel with no
    -am flag needed, because all their dependencies are in earlier levels.

    Why this matters: unlike the heuristic 'base + slices' approach, true
    topological levels guarantee zero redundant compilation and zero -am
    overhead. Each level's output is exactly what the next level needs.
    """
    module_set = set(modules)
    built = set()
    remaining = set(modules)
    levels = []

    while remaining:
        # Modules all of whose deps (within the module set) are already built
        ready = {m for m in remaining
                 if all(dep in built for dep in deps_of.get(m, set()) if dep in module_set)}
        if not ready:
            # Cycle or disconnected — place all remaining in one final level
            levels.append(sorted(remaining))
            break
        levels.append(sorted(ready))
        built.update(ready)
        remaining -= ready

    return levels


def emit_pipeline_fragment(repo_name, levels, repo_dir, start_level=1,
                           max_runners=4, pre_built=None):
    """Emit a pipeline.yaml fragment for topological-level-based compilation.

    Each topological level becomes one pipeline level. Within each level,
    modules are split into min(max_runners, len(mods)) parallel stacks.
    No -am flag is needed: each level only depends on the previous level's output.

    Args:
        pre_built: set of module names already handled (sticky modules from a
                   manually-pinned level). These are excluded from the topology
                   and treated as pre-installed by the pipeline.
    """
    pre_built = set(pre_built or [])
    lines = ['# Auto-generated by generate-slices.py --pipeline-fragment',
             '# Paste into your pipeline.yaml and adjust level IDs / flags.',
             '#',
             '# Architecture: topological levels — each level builds modules whose',
             '# dependencies are all in earlier levels. No -am needed. Zero redundancy.',
             '#',
             f'# Repo: {repo_name}  |  Topological levels: {len(levels)}',
             f'# Pre-built (sticky, excluded from topology): {sorted(pre_built) or "none"}',
             '']

    prev_id = None
    for i, level_mods in enumerate(levels):
        level_mods = [m for m in level_mods if m not in pre_built]
        if not level_mods:
            continue
        level_id = f'L{start_level + i}-compile'
        n_runners = min(max_runners, len(level_mods))
        # Distribute modules across runners (round-robin for simplicity)
        runner_groups = [[] for _ in range(n_runners)]
        for j, mod in enumerate(level_mods):
            runner_groups[j % n_runners].append(mod)

        lines.append(f'# Topological level {i}: {len(level_mods)} modules → {n_runners} parallel runner(s)')
        lines.append(f'- id: {level_id}')
        if prev_id:
            lines.append(f'  depends-on: [{prev_id}]')
        lines.append(f'  timeout: 30')
        lines.append(f'  stacks:')
        for k, group in enumerate(runner_groups):
            if not group:
                continue
            pl_arg = ','.join(group)
            name = f'{repo_name}-topo{i}-runner{k}'
            lines.append(f'    - repos: [{repo_name}]')
            lines.append(f'      name: {name}')
            lines.append(f'      extra-args: "-pl {pl_arg}"')
        lines.append('')
        prev_id = level_id

    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description='Generate dynamic slice assignments')
    parser.add_argument('--dry-run', action='store_true',
                        help='Print assignments without writing files')
    parser.add_argument('--pipeline-fragment', action='store_true',
                        help='Compute topological levels and emit a pipeline.yaml fragment')
    parser.add_argument('--collapse', action='store_true',
                        help='Collapse many small topo levels into 2 practical levels (roots + chains)')
    parser.add_argument('--pre-built', type=str, default='',
                        help='Comma-separated modules already built (sticky). Excluded from topology.')
    parser.add_argument('--max-runners', type=int, default=4,
                        help='Max parallel runners per topological level (default: 4)')
    parser.add_argument('--start-level', type=int, default=1,
                        help='Starting level number for fragment IDs (default: 1)')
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
    if not args.dry_run and not args.pipeline_fragment and (not group_id or not org):
        print(f'ERROR: {args.config} must define build.artifact-group '
              f'and org (or use --dry-run / --pipeline-fragment)', file=sys.stderr)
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

    # --- Pipeline fragment mode: compute topological levels and emit YAML ---
    if args.pipeline_fragment:
        pre_built = {m.strip() for m in args.pre_built.split(',') if m.strip()}
        print(f'=== Topological level analysis ===')
        print(f'  pipeline: {args.pipeline}')
        print(f'  repo root: {repo_root}')
        if pre_built:
            print(f'  pre-built (sticky): {sorted(pre_built)}')

        for level in pipeline.get('levels', []):
            if args.level and level['id'] != args.level:
                continue
            repos = level.get('repos', [])
            if not repos and level.get('stacks'):
                # Pick the first single-repo stack for analysis
                for s in level.get('stacks', []):
                    r = s if isinstance(s, list) else s.get('repos', [])
                    if isinstance(r, list) and len(r) == 1:
                        repos = list(r)
                        break
            if not repos:
                continue
            repo_name = repos[0]
            repo_dir = os.path.join(repo_root, repo_name)
            if not os.path.isdir(repo_dir):
                print(f'  SKIP {level["id"]}: repo dir {repo_dir} not found')
                continue

            print(f'\n  Analysing {level["id"]} ({repo_name})...')
            modules = discover_modules(repo_dir)
            modules = [m for m in modules if m not in pre_built]
            if not modules:
                print(f'  No modules discovered')
                continue

            _, deps_of = build_dependency_graph(repo_dir, modules, group_id)
            topo_levels = compute_topological_levels(modules, deps_of)
            if args.collapse:
                topo_levels = collapse_topo_levels(topo_levels)

            print(f'  {len(modules)} modules → {len(topo_levels)} topological levels')
            for i, lmods in enumerate(topo_levels):
                runners = min(args.max_runners, len(lmods))
                print(f'    level {i}: {len(lmods)} modules → {runners} runner(s)')

            fragment = emit_pipeline_fragment(
                repo_name, topo_levels, repo_dir,
                start_level=args.start_level,
                max_runners=args.max_runners,
                pre_built=pre_built)
            print(f'\n--- pipeline.yaml fragment ---\n')
            print(fragment)
            print(f'--- end fragment ---')
        return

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
