#!/usr/bin/env python3
"""
compute-matrices.py — read pipeline.yaml, output GitHub Actions matrix JSON
per level as step outputs.

Called by the 'config' job in reactor.yml. Each output is a JSON string
suitable for fromJSON() in a matrix: definition.

Usage:
  python3 scripts/compute-matrices.py >> "$GITHUB_OUTPUT"
  python3 scripts/compute-matrices.py --preview     # print without GITHUB_OUTPUT format
"""

import json
import os
import sys
import argparse
import subprocess

SLICE_LABELS = 'abcdefghijklmnopqrstuvwxyz'


def matrix_expanded(level, build_mode):
    """Return True if os-matrix/java-matrix should be expanded for this build_mode."""
    matrix_when = level.get('matrix-when')
    if matrix_when is None:
        return True  # always expand if matrix fields declared and no when guard
    return build_mode in matrix_when


def level_runs_in_mode(level, build_mode):
    """Return True if this level should run for the given build_mode.

    Checks the level's run-when list (defaults to mode-appropriate values).
    Compile levels: compile, full, test. Test levels: full, test.
    dry is excluded from all defaults.
    """
    if level.get('mode') == 'test':
        default = ['full', 'test']
    else:
        default = ['compile', 'full', 'test']
    run_when = level.get('run-when', default)
    return build_mode in run_when


def discover_modules(repo_dir):
    """Call provider_discover_modules to list repo modules."""
    provider = os.environ.get('OVERUNITY_BUILD_PROVIDER', 'maven')
    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    provider_sh = os.path.join(scripts_dir, 'providers', provider, 'provider.sh')
    result = subprocess.run(
        ['bash', '-c', f'source "{provider_sh}" && provider_discover_modules "{repo_dir}"'],
        capture_output=True, text=True)
    if result.returncode != 0 and result.stderr:
        print(f'WARN: provider_discover_modules failed for {repo_dir}: {result.stderr.strip()}',
              file=sys.stderr)
    return [m for m in result.stdout.strip().split('\n') if m]


def has_tests(repo_dir, module):
    """Check if a module has test sources."""
    return os.path.isdir(os.path.join(repo_dir, module, 'src', 'test'))


def estimate_test_time(repo_dir, module):
    """Estimate test execution time in minutes.

    QuarkusTest/QuarkusIntegrationTest → 3 min (CDI boot overhead).
    Regular unit tests → 1 min.
    """
    test_dir = os.path.join(repo_dir, module, 'src', 'test')
    for root, dirs, files in os.walk(test_dir):
        for f in files:
            if f.endswith('.java'):
                try:
                    content = open(os.path.join(root, f), 'r').read()
                    if '@QuarkusTest' in content or '@QuarkusIntegrationTest' in content:
                        return 3.0
                except (IOError, UnicodeDecodeError):
                    pass
    return 1.0


def auto_distribute_test_slices(repo_dir, repo_name, n_slices, pin=None, timing_data=None):
    """Discover test modules and bin-pack into N balanced test slices.

    When timing_data is provided (dict: module_name → seconds), uses actual
    times for bin-packing. Falls back to heuristic estimation when timing
    data is missing for a module.

    Returns list of dicts: [{'name': 'repo-tests-a', 'modules': 'mod1,mod2'}, ...]
    """
    all_modules = discover_modules(repo_dir)
    test_modules = [m for m in all_modules if has_tests(repo_dir, m)]

    if not test_modules:
        return []

    repo_timing = timing_data.get(repo_name, {}) if timing_data else {}

    pinned_slices = {}
    remaining = list(test_modules)
    if pin:
        for p in pin:
            idx = p['slice']
            pinned_mods = [m for m in p['modules'] if m in test_modules]
            if pinned_mods:
                pinned_slices[idx] = pinned_mods
                remaining = [m for m in remaining if m not in pinned_mods]

    n_auto = n_slices - len(pinned_slices)
    if n_auto <= 0:
        n_auto = 1

    def get_time(m):
        if m in repo_timing:
            return repo_timing[m] / 60.0
        return estimate_test_time(repo_dir, m)

    times = [(m, get_time(m)) for m in remaining]
    times.sort(key=lambda x: x[1], reverse=True)

    auto_slices = [[] for _ in range(n_auto)]
    auto_times = [0.0] * n_auto
    for mod, t in times:
        lightest = min(range(n_auto), key=lambda i: auto_times[i])
        auto_slices[lightest].append(mod)
        auto_times[lightest] += t

    result = []
    label_idx = 0
    for i in range(n_slices):
        if i in pinned_slices:
            mods = pinned_slices[i]
        elif auto_slices:
            mods = auto_slices.pop(0)
        else:
            continue
        if mods:
            label = SLICE_LABELS[label_idx]
            result.append({
                'name': f'{repo_name}-tests-{label}',
                'modules': ','.join(mods),
            })
            label_idx += 1

    return result


def load_pipeline(path='pipeline.yaml'):
    if not os.path.isfile(path):
        return {'levels': [{'id': 'L1', 'stacks': [['.']], 'timeout': 30}]}
    # custom_build_file is injected post-load for single-repo mode (see main())

    try:
        import yaml
    except ImportError:
        print('ERROR: PyYAML required. pip install pyyaml', file=sys.stderr)
        sys.exit(1)

    with open(path) as f:
        return yaml.safe_load(f)


def _apply_os_java_matrix(level, includes, build_mode):
    """Expand includes by os-matrix × java-matrix when the level and mode call for it.

    Only applies to mode:test levels. Compile levels receive a warning and pass through.
    When matrix is NOT active (matrix-when doesn't match), returns includes unchanged.
    Suppresses depends_on_runners on expanded entries (D4 — avoids exceeding DAG slot limit).
    """
    os_list = level.get('os-matrix', [])
    java_list = level.get('java-matrix', [])
    if not os_list and not java_list:
        return includes

    is_test_level = level.get('mode', '') == 'test'
    if not is_test_level:
        return includes

    if not matrix_expanded(level, build_mode):
        return includes

    # When only one axis is declared, the other defaults to a single value so the
    # cross-product still produces one entry per existing include (not zero).
    # os always appears in expanded entries so reactor.yml matrix.os is consistent.
    expanded = []
    for entry in includes:
        for os_val in (os_list or ['ubuntu-latest']):
            for java_val in (java_list or ['']):
                new_entry = dict(entry)
                os_short = os_val.replace('-latest', '')
                suffix = f'-{os_short}'
                if java_val:
                    suffix += f'-java{java_val}'
                    new_entry['java_version'] = java_val
                new_entry['os'] = os_val
                new_entry['name'] = f"{entry['name']}{suffix}"
                new_entry.pop('depends_on_runners', None)
                expanded.append(new_entry)
    return expanded


def build_matrix(level, repo_name='', build_mode='compile'):
    """Build a GitHub Actions matrix JSON for a level.

    Sliced levels (slices > 0) get a slice matrix: {slice: [a, b, c, ...]}.
    Non-sliced levels get an include matrix from their stacks.
    When repo_name is set, '.' entries get that name for display.
    """
    level_id = level['id']
    stacks = level.get('stacks', [])

    # Warn early for os-matrix/java-matrix on non-test levels (independent of sliced/non-sliced)
    is_test_level = level.get('mode', '') == 'test'
    if not is_test_level and (level.get('os-matrix') or level.get('java-matrix')):
        print(f'WARN: level {level_id}: os-matrix/java-matrix ignored on non-test levels '
              f"(add 'mode: test' to enable)", file=sys.stderr)

    if level.get('slices'):
        n_slices = level['slices']
        if n_slices > 26:
            import sys as _sys
            print(f"ERROR: level {level_id} has slices: {n_slices} > 26 (check-pipeline-consistency.py "
                  f"should have caught this)", file=_sys.stderr)
            raise SystemExit(1)
        slice_repo = (level.get('repos') or [''])[0]
        labels = [chr(ord('a') + i) for i in range(n_slices)]
        level_flags = level.get('level-flags', '')
        extra_args_map = level.get('extra-args', {})
        level_provider = level.get('provider', '')
        artifact_install = level.get('artifact-install', [])
        build_cmd_overrides_map = level.get('build-cmd', {})
        test_cmd_overrides_map = level.get('test-cmd', {})
        # Level-level depends-on-runners: propagated to each slice entry so
        # build_runner_dag can extract them as runner-slots with the right upstream.
        level_dag_deps = level.get('depends-on-runners', [])
        includes = []
        for label in labels:
            entry = {
                'name': f'{slice_repo}-slice-{label}',
                'repos': slice_repo,
                'slice_label': label,
            }
            if level_flags:
                entry['level_flags'] = level_flags
            if slice_repo in extra_args_map:
                entry['extra_args'] = extra_args_map[slice_repo]
            if artifact_install:
                entry['artifact_install'] = json.dumps(artifact_install)
            if slice_repo in build_cmd_overrides_map:
                entry['build_cmd_overrides'] = json.dumps(
                    {slice_repo: build_cmd_overrides_map[slice_repo]})
            if slice_repo in test_cmd_overrides_map:
                entry['test_cmd_overrides'] = json.dumps(
                    {slice_repo: test_cmd_overrides_map[slice_repo]})
            if level_provider:
                entry['level_provider'] = level_provider
            if level_dag_deps:
                entry['depends_on_runners'] = level_dag_deps
            includes.append(entry)
        test_level = level.get('mode', '') == 'test'
        if test_level:
            for entry in includes:
                entry['test_only'] = 'true'
        for extra_stack in level.get('extra-stacks', []):
            repos = extra_stack['repos']
            repos_str = ' '.join(repos)
            name = extra_stack.get('name', ', '.join(repos))
            entry = {'name': name, 'repos': repos_str}
            merged_build_cmds = extra_stack.get('build-cmd', {})
            if merged_build_cmds:
                entry['build_cmd_overrides'] = json.dumps(merged_build_cmds)
            if extra_stack.get('artifact-install'):
                entry['artifact_install'] = json.dumps(extra_stack['artifact-install'])
            effective_provider = extra_stack.get('provider', '') or level_provider
            if effective_provider:
                entry['level_provider'] = effective_provider
            if test_level:
                entry['test_only'] = 'true'
            includes.append(entry)
        includes = _apply_os_java_matrix(level, includes, build_mode)
        return {'include': includes}

    build_file_overrides = level.get('build-file', {})
    extra_args = level.get('extra-args', {})
    name_overrides = level.get('names', {})
    level_provider = level.get('provider', '')
    level_flags = level.get('level-flags', '')
    build_cmd_overrides = level.get('build-cmd', {})
    test_cmd_overrides = level.get('test-cmd', {})
    artifact_install = level.get('artifact-install', [])

    includes = []
    for stack in stacks:
        if isinstance(stack, dict):
            repos = stack['repos']
            repos_str = ' '.join(repos)
            name = stack.get('name', ', '.join(repos))
            entry = {'name': name, 'repos': repos_str}
            extras = []
            if stack.get('extra-args'):
                extras.append(stack['extra-args'])
            for repo in repos:
                if repo in extra_args:
                    extras.append(extra_args[repo])
            if extras:
                entry['extra_args'] = ' '.join(extras)
            stack_bfs = {}
            for repo in repos:
                if repo in build_file_overrides:
                    stack_bfs[repo] = build_file_overrides[repo]
            if stack_bfs:
                entry['build_file_overrides'] = json.dumps(stack_bfs)
            # Stack-level build-cmd merges with level-level (stack takes precedence per-repo)
            merged_build_cmds = {r: build_cmd_overrides[r] for r in repos if r in build_cmd_overrides}
            merged_build_cmds.update(stack.get('build-cmd', {}))
            if merged_build_cmds:
                entry['build_cmd_overrides'] = json.dumps(merged_build_cmds)
            stack_test_cmds = {r: test_cmd_overrides[r] for r in repos if r in test_cmd_overrides}
            if stack_test_cmds:
                entry['test_cmd_overrides'] = json.dumps(stack_test_cmds)
            # Stack-level artifact-install overrides level-level
            effective_ai = stack.get('artifact-install', artifact_install)
            if effective_ai:
                entry['artifact_install'] = json.dumps(effective_ai)
            # Stack-level provider overrides level-level provider
            effective_provider = stack.get('provider', '') or level_provider
            if effective_provider:
                entry['level_provider'] = effective_provider
        else:
            repos_str = ' '.join(stack)
            display_parts = [name_overrides.get(r, r) for r in stack]
            if repo_name:
                display_parts = [repo_name if r == '.' else r for r in display_parts]
            name = ', '.join(display_parts)
            entry = {'name': name, 'repos': repos_str}

            extras = []
            for repo in stack:
                if repo in extra_args:
                    extras.append(extra_args[repo])
            if extras:
                entry['extra_args'] = ' '.join(extras)

            stack_bfs = {}
            for repo in stack:
                if repo in build_file_overrides:
                    stack_bfs[repo] = build_file_overrides[repo]
            if stack_bfs:
                entry['build_file_overrides'] = json.dumps(stack_bfs)
            stack_build_cmds = {r: build_cmd_overrides[r] for r in stack if r in build_cmd_overrides}
            if stack_build_cmds:
                entry['build_cmd_overrides'] = json.dumps(stack_build_cmds)
            stack_test_cmds = {r: test_cmd_overrides[r] for r in stack if r in test_cmd_overrides}
            if stack_test_cmds:
                entry['test_cmd_overrides'] = json.dumps(stack_test_cmds)
            if artifact_install:
                entry['artifact_install'] = json.dumps(artifact_install)
            if level_provider:
                entry['level_provider'] = level_provider

        if level_flags:
            entry['level_flags'] = level_flags
        if level.get('mode', '') == 'test':
            entry['test_only'] = 'true'
        includes.append(entry)

    includes = _apply_os_java_matrix(level, includes, build_mode)
    return {'include': includes}


def build_runner_dag(pipeline, matrices, timeouts):
    """Build runner DAG from depends-on-runners: declarations in pipeline stacks.

    Returns a topologically-sorted list of slot assignments. Only runners
    involved in depends-on-runners: relationships are assigned slots; all
    others remain in the existing level matrix.

    Returns empty list when no depends-on-runners: declarations exist.
    """
    # Build mapping: runner name -> (level_key, matrix entry, timeout)
    name_to_info = {}
    for level_key, matrix in matrices.items():
        if matrix is None:
            continue
        for entry in matrix.get('include', []):
            name = entry.get('name')
            if name:
                name_to_info[name] = {
                    'level': level_key.upper(),
                    'timeout': timeouts.get(level_key, 60),
                    'entry': entry,
                }

    # Collect depends-on-runners declarations from two sources:
    # 1. Pipeline stacks/extra-stacks (original mechanism)
    # 2. Matrix entries that carry depends_on_runners from level-level propagation
    #    (sliced levels with depends-on-runners: at the level, not per-stack)
    dag_deps = {}  # runner_name -> [upstream_runner_names]
    for level in pipeline.get('levels', []):
        for stacks_key in ('stacks', 'extra-stacks'):
            for stack in level.get(stacks_key, []):
                if not isinstance(stack, dict):
                    continue
                deps = stack.get('depends-on-runners', [])
                if deps:
                    name = stack.get('name')
                    if name:
                        dag_deps[name] = deps

    for level_key, matrix in matrices.items():
        if matrix is None:
            continue
        for entry in matrix.get('include', []):
            deps = entry.get('depends_on_runners', [])
            if deps:
                name = entry.get('name')
                if name and name not in dag_deps:
                    dag_deps[name] = deps

    if not dag_deps:
        return []

    # Collect all runner names in the DAG (declared + their upstream references)
    all_dag_names = set(dag_deps.keys())
    MAX_RUNNER_DAG_SLOTS = 8  # must match reactor.yml pre-declared runner-slot-NN count
    for deps in dag_deps.values():
        all_dag_names.update(deps)
    # Keep only names that actually exist as matrix entries
    all_dag_names = {n for n in all_dag_names if n in name_to_info}

    if not all_dag_names:
        return []

    # upstream_map: name -> set of upstream names (within the DAG)
    upstream_map = {n: set(dag_deps.get(n, [])) & all_dag_names for n in all_dag_names}

    # Topological sort via Kahn's algorithm (BFS) for cycle detection + determinism
    rev_edges = {n: set() for n in all_dag_names}  # upstream -> set of downstreams
    in_degree = {n: 0 for n in all_dag_names}
    for name, ups in upstream_map.items():
        in_degree[name] = len(ups)
        for u in ups:
            rev_edges[u].add(name)

    queue = sorted(n for n, d in in_degree.items() if d == 0)
    sorted_names = []
    while queue:
        n = queue.pop(0)
        sorted_names.append(n)
        for downstream in sorted(rev_edges[n]):
            in_degree[downstream] -= 1
            if in_degree[downstream] == 0:
                queue.append(downstream)
                queue.sort()

    if len(sorted_names) != len(all_dag_names):
        raise ValueError('Cycle detected in runner DAG depends-on-runners: declarations')

    if len(sorted_names) > MAX_RUNNER_DAG_SLOTS:
        raise ValueError(
            f'Runner DAG has {len(sorted_names)} runners but reactor.yml only pre-declares '
            f'{MAX_RUNNER_DAG_SLOTS} runner-slot jobs. Add more slots and increase '
            f'MAX_RUNNER_DAG_SLOTS to support larger DAGs.'
        )

    slot_index = {name: i for i, name in enumerate(sorted_names)}

    result = []
    for name in sorted_names:
        info = name_to_info[name]
        upstream_indices = sorted(slot_index[u] for u in upstream_map.get(name, set()))
        # Sentinel-comma format: ',0,2,' allows contains(',0,') checks in GitHub Actions if:
        upstream_slots_str = ',' + ','.join(str(i) for i in upstream_indices) + ',' if upstream_indices else ''
        slot_entry = {
            'slot': slot_index[name],
            'name': name,
            'level': info['level'],
            'timeout': info['timeout'],
            'matrix': {'include': [info['entry']]},
            'upstream_slots': upstream_indices,
            'upstream_slots_str': upstream_slots_str,
        }
        if info['entry'].get('test_only'):
            slot_entry['test_only'] = True
        result.append(slot_entry)

    return result


def build_resume_levels(pipeline):
    """Extract valid resume_from values from pipeline."""
    return [level['id'] for level in pipeline.get('levels', [])
            if level.get('resume')]


def build_all_repos(pipeline):
    """Extract all unique repos from pipeline for submodule init."""
    repos = set()
    for level in pipeline.get('levels', []):
        if level.get('repos'):
            repos.update(level['repos'])
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                repos.update(stack['repos'])
            elif not level.get('slices'):
                repos.update(stack)
    return sorted(repos)


def _stack_repos(stack):
    """Extract repo names from a stack (simple list or object dict)."""
    if isinstance(stack, dict):
        return stack['repos']
    return stack


def filter_pipeline_for_changed_repos(pipeline, changed_repos_str):
    """Filter pipeline to only build changed repos and their downstream dependents.

    Dependency model: levels are sequential — each level depends on ALL previous
    levels' artifacts.  Within a level, stacks are parallel and independent.

    Algorithm:
      1. Find the lowest level containing a changed repo (min_changed).
      2. Levels before min_changed: empty stacks (skip entirely).
      3. Level min_changed: only stacks containing changed repos.
      4. Levels after min_changed: unchanged (full downstream rebuild).

    When no changed repos match any pipeline repo, all stacks are emptied.
    When changed_repos_str is empty/None, the pipeline is returned unchanged.
    """
    if not changed_repos_str:
        return pipeline

    changed_set = set(r.strip() for r in changed_repos_str.split(',') if r.strip())
    if not changed_set:
        return pipeline

    levels = pipeline.get('levels', [])

    def stack_has_changed(stack):
        return any(r in changed_set for r in _stack_repos(stack))

    # Find lowest level index with a changed repo (stacks or sliced repos)
    min_changed = None
    for i, level in enumerate(levels):
        in_stacks = any(stack_has_changed(s) for s in level.get('stacks', []))
        in_slice_repos = any(r in changed_set for r in level.get('repos', []))
        if in_stacks or in_slice_repos:
            min_changed = i
            break

    filtered_levels = []
    for i, level in enumerate(levels):
        if min_changed is None or i < min_changed:
            # No changes found (or level is before first change): empty stacks and slices
            filtered = dict(level)
            filtered['stacks'] = []
            if level.get('slices'):
                filtered['slices'] = 0  # falsy: build_matrix skips the slice path
            filtered_levels.append(filtered)
        elif i == min_changed:
            # First changed level: keep only stacks with changed repos
            filtered = dict(level)
            filtered['stacks'] = [s for s in level.get('stacks', []) if stack_has_changed(s)]
            filtered_levels.append(filtered)
        else:
            # Downstream of changes: include everything
            filtered_levels.append(level)

    result = dict(pipeline)
    result['levels'] = filtered_levels
    return result


def collect_test_slices(pipeline, build_mode, repo_root=None, timing_data=None, default_build_file=''):
    """Collect test slices that should be injected into the next level.

    Supports three formats for test_slices:
      - list of dicts (manual): [{name, modules}, ...] — backward compat
      - integer (auto): N — auto-distribute into N slices
      - object (auto with pinning): {count: N, pin: [{slice, modules}]}

    When timing_data is provided (dict: repo → {module → seconds}), uses
    actual build times for bin-packing instead of heuristic estimation.

    Returns a dict: next_level_key → list of matrix entries.
    Only active when build_mode is full or test.
    """
    injections = {}
    if build_mode not in ('full', 'test'):
        return injections
    if not default_build_file:
        return injections

    levels = pipeline.get('levels', [])
    for i, level in enumerate(levels):
        if i + 1 >= len(levels):
            continue
        next_key = levels[i + 1]['id'].lower()
        for stack in level.get('stacks', []):
            if not isinstance(stack, dict) or 'test_slices' not in stack:
                continue

            repos = stack['repos']
            build_file_overrides = level.get('build-file', {})
            bf = build_file_overrides.get(repos[0], repos[0] + '/' + default_build_file)
            ts_config = stack['test_slices']

            if isinstance(ts_config, list):
                slices = ts_config
            elif isinstance(ts_config, int):
                if repo_root:
                    repo_dir = os.path.join(repo_root, repos[0])
                    slices = auto_distribute_test_slices(
                        repo_dir, repos[0], ts_config, timing_data=timing_data)
                else:
                    slices = []
            elif isinstance(ts_config, dict):
                count = ts_config.get('count', 2)
                pin = ts_config.get('pin')
                if repo_root:
                    repo_dir = os.path.join(repo_root, repos[0])
                    slices = auto_distribute_test_slices(
                        repo_dir, repos[0], count, pin=pin, timing_data=timing_data)
                else:
                    slices = []
            else:
                continue

            for ts in slices:
                entry = {
                    'name': ts['name'],
                    'repos': ' '.join(repos),
                    'test_only': 'true',
                    'extra_args': f"-pl {ts['modules']}",
                }
                if bf != repos[0] + '/' + default_build_file:
                    entry['build_file_overrides'] = json.dumps({repos[0]: bf})
                injections.setdefault(next_key, []).append(entry)
    return injections


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--preview', action='store_true',
                        help='Print outputs in human-readable format')
    parser.add_argument('--pipeline', default='pipeline.yaml')
    parser.add_argument('--resume-from', default='',
                        help='Resume level (e.g. L1)')
    parser.add_argument('--resume-repos', default='',
                        help='Only rebuild these repos at the resume level (comma-separated)')
    parser.add_argument('--build-mode', default='compile',
                        help='Build mode (dry/compile/test/full)')
    parser.add_argument('--repo-root', default=None,
                        help='Root directory containing repo subdirectories (for auto test_slices)')
    parser.add_argument('--timing-json', default=None,
                        help='Path to JSON with per-module timing data (repo → {module → seconds})')
    parser.add_argument('--build-file', default='',
                        help='Default build file name from provider (required for auto test_slices)')
    parser.add_argument('--repo-name', default='',
                        help='Display name for single-repo mode (replaces . in matrix name)')
    parser.add_argument('--custom-build-file', default='',
                        help='Custom build file path from overunity.yaml (single-repo mode)')
    parser.add_argument('--test-timing', default='skip',
                        help='Test timing mode (per-level/after-pipeline/skip)')
    parser.add_argument('--changed-repos', default='',
                        help='Comma-separated repos with changes (PR builds). '
                             'Only these repos and their downstream dependents are built.')
    args = parser.parse_args()

    pipeline = load_pipeline(args.pipeline)
    if args.changed_repos:
        pipeline = filter_pipeline_for_changed_repos(pipeline, args.changed_repos)
    if args.custom_build_file and len(pipeline.get('levels', [])) == 1:
        level = pipeline['levels'][0]
        if level.get('stacks') == [['.']] and 'build-file' not in level:
            level['build-file'] = {'.': args.custom_build_file}
    resume_level = args.resume_from.lower() if args.resume_from else ''
    resume_repos = set(r.strip() for r in args.resume_repos.split(',') if r.strip()) if args.resume_repos else set()

    repo_root = args.repo_root
    if not repo_root:
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(args.pipeline)))

    timing_data = None
    if args.timing_json and os.path.isfile(args.timing_json):
        with open(args.timing_json) as f:
            timing_data = json.load(f)

    test_slices = collect_test_slices(pipeline, args.build_mode,
                                      repo_root=repo_root, timing_data=timing_data,
                                      default_build_file=args.build_file)

    matrices = {}
    timeouts = {}
    for level in pipeline.get('levels', []):
        level_id = level['id']
        key = level_id.lower()

        # Levels absent when build_mode is not in their run-when list.
        # Defaults: test levels run on full/test; compile levels on compile/full/test.
        # Custom run-when enables arbitrary build_mode values (e.g. nightly).
        if not level_runs_in_mode(level, args.build_mode):
            matrices[key] = None
            timeouts[key] = level.get('timeout', 60)
            continue

        if level.get('slices') and level_id != 'L0':
            matrices[key] = build_matrix(level, repo_name=args.repo_name, build_mode=args.build_mode)
        elif not level.get('slices'):
            matrix = build_matrix(level, repo_name=args.repo_name, build_mode=args.build_mode)

            # When build_mode=full and a stack has test_slices, compile-only at this level
            if args.build_mode == 'full':
                for entry in matrix.get('include', []):
                    for stack in level.get('stacks', []):
                        if isinstance(stack, dict) and 'test_slices' in stack:
                            repos_str = ' '.join(stack['repos'])
                            if entry.get('repos') == repos_str:
                                entry['skip_tests'] = 'true'

            if key == resume_level and resume_repos and 'include' in matrix:
                matrix['include'] = [e for e in matrix['include']
                                     if any(r in resume_repos for r in e['repos'].split())]

            # Inject test slices from previous level (not in per-level mode —
            # per-level generates separate test matrices instead)
            if key in test_slices and args.test_timing != 'per-level':
                matrix.setdefault('include', []).extend(test_slices[key])

            matrices[key] = matrix

        timeouts[key] = level.get('timeout', 60)

    if args.build_mode == 'test':
        sliced_repos = set()
        for level in pipeline.get('levels', []):
            for stack in level.get('stacks', []):
                if isinstance(stack, dict) and 'test_slices' in stack:
                    sliced_repos.add(' '.join(stack['repos']))

        for key, matrix in matrices.items():
            if sliced_repos:
                matrix['include'] = [e for e in matrix.get('include', [])
                                     if e.get('repos') not in sliced_repos]
            for entry in matrix.get('include', []):
                entry['test_only'] = 'true'

    test_matrices = {}
    if args.test_timing == 'per-level' and args.build_mode in ('compile', 'full'):
        for level in pipeline.get('levels', []):
            level_id = level['id']
            key = 't_' + level_id.lower()
            matrix = build_matrix(level, repo_name=args.repo_name, build_mode=args.build_mode)
            for entry in matrix.get('include', []):
                entry['test_only'] = 'true'
                entry.pop('skip_tests', None)
            src_key = level_id.lower()
            if src_key in test_slices:
                matrix.setdefault('include', []).extend(test_slices[src_key])
            if matrix.get('include'):
                test_matrices[key] = matrix

    # Build depends-on map: level_key -> list of level_keys it depends on.
    # reactor.yml uses this to determine which prior levels must succeed before
    # starting a level, enabling true parallelism when levels share a common
    # ancestor but don't depend on each other (e.g. augmentation ∥ pnpm tools).
    depends_on_map = {}
    for level in pipeline.get('levels', []):
        key = level['id'].lower()
        raw_deps = level.get('depends-on', [])
        depends_on_map[key] = [d.lower() for d in raw_deps] if raw_deps else None

    # Per-level depends-on outputs: each is the single key a level waits for.
    # Default is the immediately preceding level (sequential chain).
    # reactor.yml uses these to gate each level job on the right predecessor.
    level_keys = ['l1', 'l2', 'l3', 'l4', 'l5', 'l6', 'l7']
    per_level_dep = {}
    for i, key in enumerate(level_keys):
        declared = depends_on_map.get(key)
        if declared:
            # Use the last declared dependency (rightmost in the depends-on list)
            per_level_dep[key] = declared[-1]
        elif i == 0:
            per_level_dep[key] = None  # l1 has no predecessor
        else:
            per_level_dep[key] = level_keys[i - 1]  # default: previous level

    # Build runner DAG for stacks with depends-on-runners: (must run before pruning matrices)
    runner_dag = build_runner_dag(pipeline, matrices, timeouts)

    # Prune DAG-assigned runners from level matrices — they run as named slots in reactor.yml
    matrices_before_prune = set(matrices.keys())  # capture before pruning
    if runner_dag:
        dag_names = {slot['name'] for slot in runner_dag}
        for key in list(matrices.keys()):
            matrix = matrices[key]
            if matrix is None:
                continue  # level excluded by run-when — not a DAG candidate
            if 'include' in matrix:
                pruned = [e for e in matrix['include'] if e.get('name') not in dag_names]
                if pruned:
                    matrix['include'] = pruned
                else:
                    del matrices[key]  # all entries extracted; level matrix becomes empty

        fully_pruned = [key for key in matrices_before_prune if key not in matrices]
        # mode: test levels may be fully pruned into runner-slots by design —
        # test runners depend on specific prior runners (augment+assemble), not
        # the entire level. Test failures don't gate downstream levels.
        test_level_keys = {lvl['id'].lower() for lvl in pipeline.get('levels', [])
                           if lvl.get('mode') == 'test'}
        blocking_pruned = [k for k in fully_pruned if k not in test_level_keys]
        if blocking_pruned:
            raise ValueError(
                f"Level(s) {', '.join(k.upper() for k in blocking_pruned)} fully pruned into "
                "runner slots. Each level must have at least one non-DAG stack alongside DAG "
                "stacks — restructure the pipeline so DAG stacks share a level with real "
                "non-DAG stacks. See docs/reference/pipeline-format.md for the constraint."
            )

    # skip_on_resume: mark slots whose level already completed in the prior run.
    # Slots with skip_on_resume=True are passed skip=true to build-level.yml,
    # which exits early with result='success' so downstream slots proceed.
    level_ids_upper = [lvl['id'].upper() for lvl in pipeline.get('levels', [])]
    resume_upper = (args.resume_from or '').upper()
    resume_level_index = (
        level_ids_upper.index(resume_upper) if resume_upper in level_ids_upper else None
    )
    for slot in runner_dag:
        slot_level_upper = slot['level']  # already upper from build_runner_dag
        slot_level_index = (
            level_ids_upper.index(slot_level_upper)
            if slot_level_upper in level_ids_upper
            else None
        )
        if resume_level_index is not None and slot_level_index is not None:
            slot['skip_on_resume'] = slot_level_index < resume_level_index
        else:
            slot['skip_on_resume'] = False

    # Ensure all level keys exist so reactor.yml fromJSON().l1 returns null (not undefined)
    for key in ['l1', 'l2', 'l3', 'l4', 'l5', 'l6', 'l7']:
        matrices.setdefault(key, None)
        if test_matrices:
            test_matrices.setdefault(key, None)

    outputs = {
        'matrices': json.dumps(matrices),
        'timeouts': json.dumps(timeouts),
        'test_matrices': json.dumps(test_matrices),
        'depends_on': json.dumps(depends_on_map),
        'per_level_dep': json.dumps(per_level_dep),
        'runner_dag': json.dumps(runner_dag),
    }

    if args.preview:
        for key, value in sorted(outputs.items()):
            try:
                parsed = json.loads(value)
                print(f'{key}={json.dumps(parsed, indent=2)}')
            except (json.JSONDecodeError, TypeError):
                print(f'{key}={value}')
            print()
    else:
        for key, value in sorted(outputs.items()):
            print(f'{key}={value}')


if __name__ == '__main__':
    main()
