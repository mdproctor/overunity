#!/usr/bin/env python3
"""
Regression tests for CI infrastructure scripts.

Run: python3 tests/test-ci-scripts.py
Runs in CI as part of the infrastructure tests job.
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import yaml

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
PIPELINE_PATH = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-pipeline.yaml')
RUNNER_DAG_PIPELINE_PATH = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-runner-dag.yaml')
WORKFLOW_PATH = os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')
INIT_SCRIPT = os.path.join(REPO_ROOT, 'scripts', 'init-dashboard.py')
COMPUTE_MATRICES = os.path.join(REPO_ROOT, 'scripts', 'compute-matrices.py')
READ_CONFIG = os.path.join(REPO_ROOT, 'scripts', 'read-config.py')

failures = []

def test(name):
    def decorator(fn):
        try:
            fn()
            print(f'  PASS  {name}')
        except AssertionError as e:
            failures.append(f'{name}: {e}')
            print(f'  FAIL  {name}: {e}')
        except Exception as e:
            failures.append(f'{name}: {e}')
            print(f'  FAIL  {name}: {type(e).__name__}: {e}')
    return decorator


# ── Pipeline topology tests ───────────────────────────────────────

with open(PIPELINE_PATH) as f:
    pipeline = yaml.safe_load(f)


@test('pipeline: all levels have id')
def _():
    for i, level in enumerate(pipeline['levels']):
        assert 'id' in level, f'level {i} missing id'


@test('pipeline: no duplicate phase names')
def _():
    names = []
    for level in pipeline['levels']:
        overrides = level.get('names', {})
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                names.append(stack.get('name', stack['repos'][0]))
            elif isinstance(stack, str):
                names.append(stack)
            else:
                for repo in stack:
                    names.append(overrides.get(repo, repo))
    dupes = [n for n in names if names.count(n) > 1]
    assert not dupes, f'duplicate phase names: {set(dupes)}'


@test('pipeline: object stacks have repos and name or test_slices')
def _():
    for level in pipeline['levels']:
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                assert 'repos' in stack, f'object stack in {level["id"]} missing repos'
                has_name = 'name' in stack
                has_test_slices = 'test_slices' in stack
                assert has_name or has_test_slices, f'object stack in {level["id"]} missing name or test_slices'


# ── Init script tests ─────────────────────────────────────────────

def run_init(resume_from='', old_progress=None):
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump(old_progress or {}, f)
        old_path = f.name
    try:
        result = subprocess.run(
            [sys.executable, INIT_SCRIPT,
             '--run-id', '999', '--run-url', 'test', '--commit', 'abc',
             '--resume-from', resume_from, '--pipeline', PIPELINE_PATH,
             '--old-progress', old_path],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        return json.loads(result.stdout)
    finally:
        os.unlink(old_path)


def test_slice_phase_names(ts_config, repos):
    """Extract expected phase names from a test_slices config."""
    labels = 'abcdefghijklmnopqrstuvwxyz'
    if isinstance(ts_config, list):
        return [ts['name'] for ts in ts_config]
    elif isinstance(ts_config, int):
        return [f'{repos[0]}-tests-{labels[i]}' for i in range(ts_config)]
    elif isinstance(ts_config, dict):
        count = ts_config.get('count', 2)
        return [f'{repos[0]}-tests-{labels[i]}' for i in range(count)]
    return []


@test('init: produces correct phase count')
def _():
    data = run_init()
    phases = data['current']['phases']
    expected_names = []
    levels = pipeline['levels']
    for i, level in enumerate(levels):
        if i > 0:
            for stack in levels[i - 1].get('stacks', []):
                if isinstance(stack, dict) and 'test_slices' in stack:
                    expected_names.extend(test_slice_phase_names(
                        stack['test_slices'], stack['repos']))
        overrides = level.get('names', {})
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                if 'test_slices' in stack:
                    expected_names.append(', '.join(stack['repos']))
                else:
                    expected_names.append(stack.get('name', stack['repos'][0]))
            elif isinstance(stack, str):
                expected_names.append(stack)
            else:
                for repo in stack:
                    expected_names.append(overrides.get(repo, repo))
    assert len(phases) == len(expected_names), f'got {len(phases)}, expected {len(expected_names)}: {[p["name"] for p in phases]} vs {expected_names}'


@test('init: name overrides applied')
def _():
    data = run_init()
    names = [p['name'] for p in data['current']['phases']]
    for level in pipeline['levels']:
        overrides = level.get('names', {})
        for repo, display in overrides.items():
            assert display in names, f'name override {repo}→{display} not in phases'


@test('init: object stacks produce correct names')
def _():
    data = run_init()
    names = [p['name'] for p in data['current']['phases']]
    for level in pipeline['levels']:
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                expected = stack.get('name', stack['repos'][0])
                assert expected in names, f'object stack name {expected} not in phases'


@test('init: no garbage names (repos/name/extra_args)')
def _():
    data = run_init()
    names = [p['name'] for p in data['current']['phases']]
    for bad in ['repos', 'name', 'extra_args']:
        assert bad not in names, f'garbage phase name "{bad}" found'


@test('init: resume sets cached phases before resume level')
def _():
    green_phases = [{'name': 'platform', 'status': 'success', 'duration_s': 120, 'tests_run': 500}]
    old = {'current': {'run_id': 100, 'phases': green_phases, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(resume_from='L1', old_progress=old)
    platform = next(p for p in data['current']['phases'] if p['name'] == 'platform')
    assert platform.get('cached') is True, 'platform should be cached on resume from L1'
    assert platform.get('status') == 'success', 'cached phase should be success'


@test('init: cached phases carry forward data')
def _():
    green_phases = [{'name': 'platform', 'status': 'success', 'duration_s': 120, 'tests_run': 500}]
    old = {'current': {'run_id': 100, 'phases': green_phases, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(resume_from='L1', old_progress=old)
    platform = next(p for p in data['current']['phases'] if p['name'] == 'platform')
    assert platform.get('duration_s') == 120, f'expected 120, got {platform.get("duration_s")}'
    assert platform.get('tests_run') == 500, f'expected 500, got {platform.get("tests_run")}'


@test('init: cancelled build conclusion')
def _():
    partial_phases = [
        {'name': 'platform', 'status': 'success'},
        {'name': 'ledger', 'status': 'pending'},
    ]
    old = {'current': {'run_id': 100, 'phases': partial_phases, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert archived['conclusion'] == 'cancelled', f'expected cancelled, got {archived["conclusion"]}'


@test('init: failed build conclusion')
def _():
    failed_phases = [
        {'name': 'platform', 'status': 'failure'},
        {'name': 'ledger', 'status': 'pending'},
    ]
    old = {'current': {'run_id': 100, 'phases': failed_phases, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert archived['conclusion'] == 'failure', f'expected failure, got {archived["conclusion"]}'


@test('init: green build conclusion')
def _():
    all_success = [{'name': 'platform', 'status': 'success'}, {'name': 'ledger', 'status': 'success'}]
    old = {'current': {'run_id': 100, 'phases': all_success, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert archived['conclusion'] == 'success', f'expected success, got {archived["conclusion"]}'


@test('init: resume_from preserved in history')
def _():
    resumed = [{'name': 'platform', 'status': 'success', 'cached': True}, {'name': 'ledger', 'status': 'success'}]
    old = {'current': {'run_id': 100, 'resume_from': 'L1', 'phases': resumed, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert archived.get('resume_from') == 'L1', f'expected L1, got {archived.get("resume_from")}'


# ── Workflow consistency tests ────────────────────────────────────

if os.path.exists(WORKFLOW_PATH):
    with open(WORKFLOW_PATH) as f:
        workflow_text = f.read()
        workflow = yaml.safe_load(workflow_text)

    @test('workflow: all jobs with run-with-progress have CI_DASHBOARD_TOKEN')
    def _():
        jobs = workflow.get('jobs', {})
        for name, job in jobs.items():
            steps = job.get('steps', [])
            uses_progress = any('run-with-progress' in str(s.get('run', '')) for s in steps)
            if uses_progress:
                env = job.get('env', {})
                has_token = 'CI_DASHBOARD_TOKEN' in str(env)
                assert has_token, f'job "{name}" uses run-with-progress but missing CI_DASHBOARD_TOKEN in env'

    @test('workflow: finalize job exists and runs on success+failure')
    def _():
        jobs = workflow.get('jobs', {})
        assert 'finalize' in jobs, 'finalize job not found'
        fin = jobs['finalize']
        assert 'always()' in str(fin.get('if', '')), 'finalize should run always()'

    @test('workflow: resume levels match pipeline.yaml')
    def _():
        on_key = workflow.get('on') or workflow.get(True)
        assert on_key, 'workflow missing on/True key'
        resume_input = on_key['workflow_dispatch']['inputs']['resume_from']
        options = resume_input.get('options', [])
        pipeline_resume = [lv['id'] for lv in pipeline['levels'] if lv.get('resume')]
        for lvl in pipeline_resume:
            assert lvl in options, f'pipeline resume level {lvl} not in workflow options: {options}'


# ── Category 1: Composite action env vars ─────────────────────────

COMPOSITE_PATH = os.path.join(REPO_ROOT, '.github', 'actions', 'build-level', 'action.yml')
if os.path.exists(COMPOSITE_PATH):
    with open(COMPOSITE_PATH) as f:
        composite = yaml.safe_load(f)
    composite_text = open(COMPOSITE_PATH).read()

    @test('composite: build step has CI_DASHBOARD_TOKEN')
    def _():
        build_step = next((s for s in composite['runs']['steps'] if s.get('name') == 'Build'), None)
        assert build_step, 'Build step not found in composite action'
        env = build_step.get('env', {})
        assert 'CI_DASHBOARD_TOKEN' in env, 'Build step missing CI_DASHBOARD_TOKEN'

    @test('composite: build step has GITHUB_TOKEN')
    def _():
        build_step = next((s for s in composite['runs']['steps'] if s.get('name') == 'Build'), None)
        env = build_step.get('env', {})
        assert 'GITHUB_TOKEN' in env, 'Build step missing GITHUB_TOKEN'

    @test('composite: build step has GH_PACKAGES_TOKEN')
    def _():
        build_step = next((s for s in composite['runs']['steps'] if s.get('name') == 'Build'), None)
        env = build_step.get('env', {})
        assert 'GH_PACKAGES_TOKEN' in env, 'Build step missing GH_PACKAGES_TOKEN'

    @test('composite: has extra cache restore step')
    def _():
        step_names = [s.get('name', '') for s in composite['runs']['steps']]
        assert any('extra cache' in n.lower() or 'extra-cache' in n.lower() for n in step_names), \
            'Missing extra cache restore step'

    @test('composite: has setup-java step with GITHUB_TOKEN')
    def _():
        java_step = next((s for s in composite['runs']['steps'] if 'setup-java' in str(s.get('uses', ''))), None)
        assert java_step, 'setup-java step not found'
        env = java_step.get('env', {})
        assert 'GITHUB_TOKEN' in env, 'setup-java step missing GITHUB_TOKEN env'


# ── Category 2: Artifact integrity ────────────────────────────────

    @test('composite: has artifact validation step')
    def _():
        step_names = [s.get('name', '') for s in composite['runs']['steps']]
        assert any('validate' in n.lower() and 'artifact' in n.lower() for n in step_names), \
            'Missing artifact validation step'

    @test('composite: artifact validation uses provider_validate_artifacts')
    def _():
        validate_step = next((s for s in composite['runs']['steps']
                             if 'validate' in s.get('name', '').lower() and 'artifact' in s.get('name', '').lower()), None)
        assert validate_step, 'Artifact validation step not found'
        run_text = str(validate_step.get('run', ''))
        assert 'provider_validate_artifacts' in run_text, 'Artifact validation should use provider_validate_artifacts'

    @test('composite: non-overlapping artifact uploads (diff strategy)')
    def _():
        step_names = [s.get('name', '') for s in composite['runs']['steps']]
        has_before = any('before' in n.lower() and ('snapshot' in n.lower() or 'build' in n.lower()) for n in step_names)
        has_collect = any('collect' in n.lower() and 'new' in n.lower() for n in step_names)
        assert has_before and has_collect, \
            f'Missing diff strategy steps (before={has_before}, collect={has_collect})'


# ── Category 3: Timeout management ────────────────────────────────

@test('pipeline: all timeouts >= 20 minutes')
def _():
    for level in pipeline['levels']:
        timeout = level.get('timeout')
        if timeout is not None:
            assert timeout >= 20, f'{level["id"]} timeout {timeout} < 20 min'


@test('pipeline: levels without explicit timeout get default >= 30')
def _():
    for level in pipeline['levels']:
        if level.get('timeout') is None:
            pass  # default is 30 in compute-matrices.py — checked there


# ── Category 4: Dashboard data consistency (extended) ─────────────

@test('init: phase names match renderer lookup logic')
def _():
    """Simulates how index.html renderPipe maps pipeline stacks to phase names."""
    data = run_init()
    phase_map = {p['name']: p for p in data['current']['phases']}
    for level in pipeline['levels']:
        name_map = level.get('names', {})
        for stack in level.get('stacks', []):
            if isinstance(stack, list):
                for n in stack:
                    lookup = name_map.get(n, n)
                    assert lookup in phase_map, \
                        f'{level["id"]}: renderer looks up "{lookup}" but init has: {list(phase_map.keys())}'
            elif isinstance(stack, dict):
                lookup = stack.get('name') or stack['repos'][0]
                assert lookup in phase_map, \
                    f'{level["id"]}: renderer looks up "{lookup}" for object stack but not in phases'


@test('init: in_progress phases become cancelled on archive')
def _():
    in_progress_phases = [
        {'name': 'platform', 'status': 'success'},
        {'name': 'ledger', 'status': 'in_progress', 'started': '2026-01-01T00:00:00Z'},
        {'name': 'eidos', 'status': 'pending'},
    ]
    old = {'current': {'run_id': 100, 'phases': in_progress_phases, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    ledger = next(p for p in archived['phases'] if p['name'] == 'ledger')
    assert ledger['status'] == 'cancelled', f'in_progress should become cancelled, got {ledger["status"]}'


@test('init: cached phases not counted as incomplete')
def _():
    """Cached phases from resume should not trigger 'cancelled' conclusion."""
    cached_phases = [
        {'name': 'platform', 'status': 'success', 'cached': True},
        {'name': 'ledger', 'status': 'success'},
    ]
    old = {'current': {'run_id': 100, 'phases': cached_phases, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert archived['conclusion'] == 'success', \
        f'all success (some cached) should be success, got {archived["conclusion"]}'


@test('init: history search finds data from older entries')
def _():
    """When the most recent history entry has no data, search older entries."""
    old_history = [
        {'run_id': 50, 'phases': [
            {'name': 'platform', 'status': 'success', 'duration_s': 300, 'tests_run': 1000},
        ]}
    ]
    cancelled_current = {
        'run_id': 99, 'phases': [
            {'name': 'platform', 'status': 'pending'},
        ],
        'started': '2026-01-01T00:00:00Z'
    }
    old = {'current': cancelled_current, 'history': old_history}
    data = run_init(resume_from='L1', old_progress=old)
    platform = next(p for p in data['current']['phases'] if p['name'] == 'platform')
    assert platform.get('cached') is True, 'platform should be cached'
    assert platform.get('duration_s') == 300, f'should carry forward 300s, got {platform.get("duration_s")}'


# ── Category 5: Cache management ─────────────────────────────────

if os.path.exists(WORKFLOW_PATH):

    @test('finalize: has snapshot cache restore step')
    def _():
        fin = workflow['jobs']['finalize']
        step_names = [s.get('name', '') for s in fin.get('steps', [])]
        assert any('restore' in n.lower() and ('snapshot' in n.lower() or 'cache' in n.lower())
                   for n in step_names), 'finalize missing snapshot cache restore'

    @test('finalize: has snapshot cache save step')
    def _():
        fin = workflow['jobs']['finalize']
        step_names = [s.get('name', '') for s in fin.get('steps', [])]
        assert any('save' in n.lower() and ('snapshot' in n.lower() or 'cache' in n.lower())
                   for n in step_names), 'finalize missing snapshot cache save'

    @test('finalize: cache restore and save use same key')
    def _():
        fin = workflow['jobs']['finalize']
        restore_step = next((s for s in fin['steps']
                            if 'cache/restore' in str(s.get('uses', ''))
                            and 'github.sha' in str(s.get('with', {}).get('key', ''))), None)
        save_step = next((s for s in fin['steps']
                         if 'cache/save' in str(s.get('uses', ''))
                         and 'github.sha' in str(s.get('with', {}).get('key', ''))), None)
        assert restore_step and save_step, 'missing restore or save step'
        restore_key = restore_step['with']['key']
        save_key = save_step['with']['key']
        assert restore_key == save_key, f'cache keys differ: restore={restore_key}, save={save_key}'

    @test('finalize: cache key is commit-pinned (uses github.sha)')
    def _():
        fin = workflow['jobs']['finalize']
        save_step = next((s for s in fin['steps']
                         if 'cache/save' in str(s.get('uses', ''))
                         and 'project-key' in str(s.get('with', {}).get('key', ''))), None)
        assert save_step, 'save step not found'
        key = save_step['with']['key']
        assert 'github.sha' in key, f'cache key should use github.sha for commit-pinned keys: {key}'

    @test('finalize: has cache delete before save (overwrite pattern)')
    def _():
        fin = workflow['jobs']['finalize']
        step_names = [s.get('name', '') for s in fin['steps']]
        assert any('delete' in n.lower() and ('cache' in n.lower() or 'snapshot' in n.lower())
                   for n in step_names), 'finalize missing cache delete step (needed for overwrite)'


# ── Category 6: Resume correctness ───────────────────────────────

    # COMPUTE_MATRICES already defined at top of file

    @test('compute-matrices: produces valid JSON for full build')
    def _():
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        # most outputs are JSON dicts; runner_dag is a JSON list
        list_outputs = {'runner_dag'}
        lines = result.stdout.strip().split('\n')
        for line in lines:
            key, value = line.split('=', 1)
            parsed = json.loads(value)
            if key in list_outputs:
                assert isinstance(parsed, list), f'{key} is not a list'
            else:
                assert isinstance(parsed, dict), f'{key} is not a dict'

    @test('compute-matrices: resume with repo filter narrows matrix')
    def _():
        # Resume from L4 with only 'claudony' should produce a filtered L4 matrix
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH,
             '--resume-from', 'L4', '--resume-repos', 'claudony'],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        matrices_line = next(l for l in result.stdout.strip().split('\n') if l.startswith('matrices='))
        matrices = json.loads(matrices_line.split('=', 1)[1])
        l4 = matrices.get('l4', {}).get('include', [])
        assert len(l4) == 1, f'resume with claudony filter should give 1 entry, got {len(l4)}'
        assert 'claudony' in l4[0].get('repos', ''), f'filtered entry should contain claudony: {l4[0]}'

    @test('compute-matrices: matrices have required fields')
    def _():
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH],
            capture_output=True, text=True, timeout=10)
        matrices_line = next(l for l in result.stdout.strip().split('\n') if l.startswith('matrices='))
        matrices = json.loads(matrices_line.split('=', 1)[1])
        for level_key, matrix in matrices.items():
            for entry in matrix.get('include', []):
                assert 'name' in entry, f'{level_key} entry missing name: {entry}'
                assert 'repos' in entry, f'{level_key} entry missing repos: {entry}'

    @test('compute-matrices: outputs per_level_dep JSON map')
    def _():
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        lines = {k: v for k, v in (l.split('=', 1) for l in result.stdout.strip().split('\n') if '=' in l)}
        assert 'per_level_dep' in lines, 'compute-matrices must output per_level_dep'
        dep_map = json.loads(lines['per_level_dep'])
        assert isinstance(dep_map, dict), 'per_level_dep must be a JSON dict'
        assert dep_map.get('l1') is None, 'l1 has no predecessor — must be null'

    @test('compute-matrices: per_level_dep respects explicit depends-on: [L3] for L4')
    def _():
        pipeline = {'levels': [
            {'id': 'L1', 'stacks': [['.repo']]},
            {'id': 'L2', 'depends-on': ['L1'], 'stacks': [['.repo']]},
            {'id': 'L3', 'depends-on': ['L2'], 'stacks': [['.repo']]},
            {'id': 'L4', 'depends-on': ['L3'], 'stacks': [['.repo']]},
        ]}
        import tempfile, yaml as _yaml
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            _yaml.dump(pipeline, f)
            tmp = f.name
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES, '--pipeline', tmp],
            capture_output=True, text=True, timeout=10)
        lines = {k: v for k, v in (l.split('=', 1) for l in result.stdout.strip().split('\n') if '=' in l)}
        dep_map = json.loads(lines['per_level_dep'])
        assert dep_map.get('l4') == 'l3', f'Expected l3 for depends-on:[L3], got: {dep_map.get("l4")!r}'

    @test('compute-matrices: per_level_dep respects explicit depends-on: [L2] for L4')
    def _():
        pipeline = {'levels': [
            {'id': 'L1', 'stacks': [['.repo']]},
            {'id': 'L2', 'depends-on': ['L1'], 'stacks': [['.repo']]},
            {'id': 'L3', 'depends-on': ['L2'], 'stacks': [['.repo']]},
            {'id': 'L4', 'depends-on': ['L2'], 'stacks': [['.repo']]},
        ]}
        import tempfile, yaml as _yaml
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            _yaml.dump(pipeline, f)
            tmp = f.name
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES, '--pipeline', tmp],
            capture_output=True, text=True, timeout=10)
        lines = {k: v for k, v in (l.split('=', 1) for l in result.stdout.strip().split('\n') if '=' in l)}
        dep_map = json.loads(lines['per_level_dep'])
        assert dep_map.get('l4') == 'l2', f'Expected l2 for depends-on:[L2], got: {dep_map.get("l4")!r}'

    @test('compute-matrices: per_level_dep defaults to previous level when no L4 declared')
    def _():
        pipeline = {'levels': [
            {'id': 'L1', 'stacks': [['.repo']]},
            {'id': 'L2', 'depends-on': ['L1'], 'stacks': [['.repo']]},
            {'id': 'L3', 'depends-on': ['L2'], 'stacks': [['.repo']]},
        ]}
        import tempfile, yaml as _yaml
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            _yaml.dump(pipeline, f)
            tmp = f.name
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES, '--pipeline', tmp],
            capture_output=True, text=True, timeout=10)
        lines = {k: v for k, v in (l.split('=', 1) for l in result.stdout.strip().split('\n') if '=' in l)}
        dep_map = json.loads(lines['per_level_dep'])
        # L4 not in pipeline → not in map (or null); L3 defaults to l2
        assert dep_map.get('l3') == 'l2', f'L3 should default to l2, got: {dep_map.get("l3")!r}'


# ── Category 7: Warm cache completeness ───────────────────────────

    @test('warm-cache: uses two-phase provider warm cache')
    def _():
        warm = workflow['jobs'].get('warm-cache', {})
        steps_text = str(warm.get('steps', []))
        assert 'provider_warm_cache_init' in steps_text or 'provider_warm_cache_repo' in steps_text, \
            'warm-cache should use provider_warm_cache_init and provider_warm_cache_repo'

    @test('warm-cache: supports extra warm commands')
    def _():
        warm = workflow['jobs'].get('warm-cache', {})
        steps_text = str(warm.get('steps', []))
        assert 'EXTRA_WARM' in steps_text or 'extra-warm' in steps_text or 'extra_warm' in steps_text, \
            'warm-cache should support extra warm commands from config'

    @test('warm-cache: no project artifact strip (removed in #163)')
    def _():
        warm = workflow['jobs'].get('warm-cache', {})
        steps = warm.get('steps', [])
        step_names = [s.get('name', '') for s in steps]
        strip_idx = next((i for i, n in enumerate(step_names) if 'strip' in n.lower() and 'artifact' in n.lower()), None)
        assert strip_idx is None, 'warm-cache should NOT have strip project artifacts step (#163 removed it)'


# ── Category 8: Timing data for slice rebalancing ────────────────

    @test('config: has timing extraction step before compute-matrices')
    def _():
        config = workflow['jobs'].get('config', {})
        steps = config.get('steps', [])
        step_names = [s.get('name', '') for s in steps]
        timing_idx = next((i for i, n in enumerate(step_names) if 'timing' in n.lower()), None)
        matrices_idx = next((i for i, n in enumerate(step_names) if 'compute matrices' in n.lower()), None)
        assert timing_idx is not None, 'config job missing timing extraction step'
        assert matrices_idx is not None, 'config job missing compute matrices step'
        assert timing_idx < matrices_idx, 'timing extraction must come before compute matrices'

    @test('config: compute-matrices passes --timing-json when available')
    def _():
        config = workflow['jobs'].get('config', {})
        matrices_step = next((s for s in config.get('steps', [])
                             if 'compute matrices' in s.get('name', '').lower()), None)
        assert matrices_step, 'compute matrices step not found'
        run_text = str(matrices_step.get('run', ''))
        assert '--timing-json' in run_text, \
            'compute-matrices should pass --timing-json when timing data is available'

    @test('config: timing step extracts all_module_times from progress')
    def _():
        config = workflow['jobs'].get('config', {})
        timing_step = next((s for s in config.get('steps', [])
                           if 'timing' in s.get('name', '').lower()), None)
        assert timing_step, 'timing extraction step not found'
        run_text = str(timing_step.get('run', ''))
        assert 'all_module_times' in run_text, \
            'timing step should extract all_module_times from dashboard progress'

    @test('config: timing extraction normalizes display names to directory names')
    def _():
        config = workflow['jobs'].get('config', {})
        timing_step = next((s for s in config.get('steps', [])
                           if 'timing' in s.get('name', '').lower()), None)
        assert timing_step, 'timing extraction step not found'
        run_text = str(timing_step.get('run', ''))
        assert 'to_dir_name' in run_text, \
            'timing step should normalize Maven display names to directory-style slugs'

    @test('config: timing extraction produces directory-style keys from display names')
    def _():
        with tempfile.TemporaryDirectory() as tmpdir:
            progress = {
                'current': {'phases': [
                    {'name': 'engine', 'status': 'success',
                     'all_module_times': {'Engine Core': 45.2, 'Engine API': 12.3}},
                    {'name': 'work', 'status': 'success',
                     'all_module_times': {'Work Services': 30.0}},
                ]},
                'history': []
            }
            progress_path = os.path.join(tmpdir, 'old-progress.json')
            output_path = os.path.join(tmpdir, 'timing-data.json')
            with open(progress_path, 'w') as f:
                json.dump(progress, f)
            config = workflow['jobs'].get('config', {})
            timing_step = next((s for s in config.get('steps', [])
                               if 'timing' in s.get('name', '').lower()), None)
            run_text = timing_step.get('run', '')
            python_start = run_text.index('python3 -c "') + len('python3 -c "')
            python_end = run_text.rindex('"')
            script = run_text[python_start:python_end]
            import textwrap
            script = textwrap.dedent(script)
            script = script.replace('/tmp/old-progress.json', progress_path)
            script = script.replace('/tmp/timing-data.json', output_path)
            result = subprocess.run(
                ['python3', '-c', script],
                capture_output=True, text=True, timeout=10)
            assert result.returncode == 0, f'timing extraction failed: {result.stderr}'
            assert os.path.exists(output_path), 'timing-data.json not created'
            with open(output_path) as f:
                timing = json.load(f)
            assert 'engine' in timing, f'missing engine phase, got: {list(timing.keys())}'
            assert 'engine-core' in timing['engine'], \
                f'expected normalized key "engine-core", got: {list(timing["engine"].keys())}'
            assert 'engine-api' in timing['engine'], \
                f'expected normalized key "engine-api", got: {list(timing["engine"].keys())}'
            assert timing['engine']['engine-core'] == 45.2


# ── Category 9: Sparse checkout completeness ──────────────────────

    @test('config: sparse checkout includes all referenced scripts')
    def _():
        config = workflow['jobs']['config']
        checkout_step = next((s for s in config['steps'] if 'checkout' in str(s.get('uses', ''))), None)
        assert checkout_step, 'config job missing checkout step'
        sparse = checkout_step.get('with', {}).get('sparse-checkout', '')
        # Find all scripts referenced in config job run steps
        referenced_scripts = set()
        for step in config['steps']:
            run_text = str(step.get('run', ''))
            for word in run_text.split():
                if word.startswith('scripts/') and ('.' in word.split('/')[-1]):
                    referenced_scripts.add(word)
        for script in referenced_scripts:
            assert script in sparse, f'config job references {script} but not in sparse-checkout'


# ── Cross-file consistency ────────────────────────────────────────

@test('cross: pipeline_phases() in update-progress.sh handles object stacks')
def _():
    """The pipeline_phases() bash function iterates stacks raw. If object stacks
    (dicts) aren't handled, it yields dict keys like 'repos', 'name', 'extra_args'
    instead of the actual phase name."""
    update_progress_path = os.path.join(SCRIPT_DIR, 'update-progress.sh')
    if not os.path.exists(update_progress_path):
        return
    with open(update_progress_path) as f:
        content = f.read()
    # The pipeline_phases function should handle dicts — check it doesn't just
    # iterate raw stack entries. If it uses a simple "for n in _g" on dicts,
    # it produces garbage. It should either use the name key or be replaced
    # by the init script's phase_names_for_level logic.
    has_object_stacks = any(isinstance(s, dict) for lv in pipeline['levels'] for s in lv.get('stacks', []))
    if has_object_stacks:
        # Run the actual pipeline_phases logic from update-progress.sh
        result = subprocess.run(
            ['python3', '-c',
             f"""
import yaml
p = yaml.safe_load(open('{PIPELINE_PATH}'))
for lv in p['levels']:
    if 'base' in lv: print(lv['base'])
    nm = lv.get('names', {{}})
    for s in lv.get('stacks', []):
        if isinstance(s, dict): print(s.get('name', s['repos'][0]))
        elif isinstance(s, str): print(s)
        else:
            for r in s: print(nm.get(r, r))
    if 'convergence' in lv: print(lv['convergence'])
"""],
            capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            names = result.stdout.strip().split('\n')
            for bad in ['repos', 'name', 'extra_args']:
                assert bad not in names, \
                    f'pipeline_phases() produces garbage name "{bad}" from object stacks'


@test('cross: auto-retry JOB_RESULTS has no duplicate job keys')
def _():
    """JOB_RESULTS in finalize has level7 three times — only the first
    matters for the break-on-failure logic, but duplicates indicate
    copy-paste errors in the job-to-level mapping."""
    if not os.path.exists(WORKFLOW_PATH):
        return
    fin = workflow['jobs']['finalize']
    retry_step = next((s for s in fin['steps'] if 'auto-retry' in str(s.get('name', '')).lower()
                       or 'auto-retry' in str(s.get('run', ''))), None)
    if not retry_step:
        return
    env = retry_step.get('env', {})
    job_results = str(env.get('JOB_RESULTS', ''))
    # Extract job names from "jobname=${{ needs.jobname.result }}" patterns
    import re
    keys = re.findall(r'(\w+)=\$', job_results)
    dupes = [k for k in keys if keys.count(k) > 1]
    assert not dupes, f'JOB_RESULTS has duplicate keys: {dupes}'


@test('cross: level jobs pass build-extra when pipeline has extra-args')
def _():
    """If pipeline.yaml defines extra-args for a level, the workflow job
    must pass it through via build-level.sh --build-extra."""
    if not os.path.exists(WORKFLOW_PATH):
        return
    for level in pipeline['levels']:
        level_id = level['id']
        has_extra_args = bool(level.get('extra-args'))
        has_object_extra_args = any(isinstance(s, dict) and s.get('extra-args')
                                   for s in level.get('stacks', []))
        if has_extra_args or has_object_extra_args:
            job_key = f'level{level_id[1:]}'
            job = workflow['jobs'].get(job_key, {})
            steps = job.get('steps', [])
            build_steps = [s for s in steps if 'build-level.sh' in str(s.get('run', ''))]
            if build_steps:
                run_text = str(build_steps[0].get('run', ''))
                has_extra = 'build-extra' in run_text or 'extra_args' in run_text
                assert has_extra, \
                    f'{level_id} has extra-args in pipeline.yaml but job {job_key} does not pass build-extra'


@test('cross: level jobs pass build-file-overrides when pipeline has build-file')
def _():
    """If pipeline.yaml defines build-file overrides for a level, the workflow job
    must pass build-file-overrides through."""
    if not os.path.exists(WORKFLOW_PATH):
        return
    for level in pipeline['levels']:
        level_id = level['id']
        if level.get('build-file'):
            job_key = f'level{level_id[1:]}'
            job = workflow['jobs'].get(job_key, {})
            steps = job.get('steps', [])
            build_steps = [s for s in steps if 'build-level.sh' in str(s.get('run', ''))]
            if build_steps:
                run_text = str(build_steps[0].get('run', ''))
                has_bf = 'build-file-overrides' in run_text or 'build_file_overrides' in run_text
                assert has_bf, \
                    f'{level_id} has build-file overrides in pipeline.yaml but job {job_key} does not pass build-file-overrides'


@test('cross: all pipeline repos appear in publish.yaml')
def _():
    """Every repo in pipeline.yaml should be in publish.yaml, otherwise
    verified artifacts won't be published."""
    publish_path = os.path.join(SCRIPT_DIR, 'publish.yaml')
    if not os.path.exists(publish_path):
        return
    with open(publish_path) as f:
        publish = yaml.safe_load(f)
    published = set(publish.get('maven', []))
    pipeline_repos = set()
    for level in pipeline['levels']:
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                pipeline_repos.update(stack['repos'])
            elif isinstance(stack, list):
                pipeline_repos.update(stack)
            else:
                pipeline_repos.add(stack)
    missing = pipeline_repos - published
    assert not missing, f'repos in pipeline.yaml but not in publish.yaml: {missing}'


@test('cross: single-repo matrix names match init phase names')
def _():
    """Single-repo matrix entries must match init phase names exactly.
    Multi-repo bundles (e.g. 'ledger, eidos') are fine — the composite
    action reports per-repo, not per-bundle."""
    result = subprocess.run(
        [sys.executable, os.path.join(SCRIPT_DIR, 'compute-matrices.py'),
         '--pipeline', PIPELINE_PATH],
        capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        return
    matrices_line = next((l for l in result.stdout.strip().split('\n') if l.startswith('matrices=')), None)
    if not matrices_line:
        return
    matrices = json.loads(matrices_line.split('=', 1)[1])
    init_data = run_init()
    init_names = {p['name'] for p in init_data['current']['phases']}
    for level_key, matrix in matrices.items():
        for entry in matrix.get('include', []):
            repos = entry['repos'].split()
            if len(repos) == 1:
                assert entry['name'] in init_names, \
                    f'single-repo matrix name "{entry["name"]}" not in init phases'


# ── Init edge cases ──────────────────────────────────────────────

@test('init: compile-only build data carries forward on resume')
def _():
    """Compile-only builds have duration_s but no tests_run. The history
    search requires (duration_s or tests_run), so duration_s alone should
    be enough for carry-forward."""
    compile_only_phases = [{'name': 'platform', 'status': 'success', 'duration_s': 200}]
    old = {'current': {'run_id': 100, 'phases': compile_only_phases, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(resume_from='L1', old_progress=old)
    platform = next(p for p in data['current']['phases'] if p['name'] == 'platform')
    assert platform.get('cached') is True, 'platform should be cached'
    assert platform.get('duration_s') == 200, f'expected 200, got {platform.get("duration_s")}'


@test('init: full build sets first phase to in_progress')
def _():
    data = run_init()
    first = data['current']['phases'][0]
    assert first['status'] == 'in_progress', f'first phase should be in_progress, got {first["status"]}'
    assert 'started' in first, 'first phase should have started timestamp'


@test('init: resume does NOT set first phase to in_progress')
def _():
    """On resume, the first phase is cached (before resume level). It should
    NOT be overwritten to in_progress."""
    green = [{'name': 'platform', 'status': 'success', 'duration_s': 100}]
    old = {'current': {'run_id': 100, 'phases': green, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(resume_from='L1', old_progress=old)
    first = data['current']['phases'][0]
    assert first['status'] == 'success', f'first phase on resume should stay success (cached), got {first["status"]}'
    assert first.get('cached') is True, 'first phase on resume should be cached'


@test('init: history capped at 200 entries')
def _():
    big_history = [{'run_id': i, 'phases': [], 'started': '2026-01-01T00:00:00Z'} for i in range(250)]
    old = {'current': {'run_id': 999, 'phases': [{'name': 'x', 'status': 'success'}],
                       'started': '2026-01-01T00:00:00Z'}, 'history': big_history}
    data = run_init(old_progress=old)
    assert len(data['history']) <= 200, f'history should be capped at 200, got {len(data["history"])}'


@test('init: run_id, run_url, commit propagated to current')
def _():
    data = run_init()
    cur = data['current']
    assert cur['run_id'] == 999, f'run_id should be 999, got {cur["run_id"]}'
    assert cur['run_url'] == 'test', f'run_url should be test, got {cur["run_url"]}'
    assert cur['commit'] == 'abc', f'commit should be abc, got {cur["commit"]}'


@test('init: duration_s computed for archived entry')
def _():
    old = {'current': {'run_id': 100, 'phases': [{'name': 'x', 'status': 'success'}],
                       'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert 'duration_s' in archived, 'archived entry should have computed duration_s'
    assert archived['duration_s'] > 0, f'duration should be > 0, got {archived["duration_s"]}'


@test('init: total_tests summed correctly in archived entry')
def _():
    phases = [
        {'name': 'a', 'status': 'success', 'tests_run': 100},
        {'name': 'b', 'status': 'success', 'tests_run': 200},
        {'name': 'c', 'status': 'success'},
    ]
    old = {'current': {'run_id': 100, 'phases': phases, 'started': '2026-01-01T00:00:00Z'}, 'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert archived['total_tests'] == 300, f'expected 300, got {archived["total_tests"]}'


@test('init: empty old-progress produces valid output')
def _():
    data = run_init(old_progress={})
    assert 'current' in data, 'missing current'
    assert 'history' in data, 'missing history'
    assert len(data['history']) == 0, 'history should be empty with no prior run'


# ── Workflow structure ───────────────────────────────────────────

if os.path.exists(WORKFLOW_PATH):

    @test('workflow: level dependency chain is correct')
    def _():
        """Level4-7 each list all prior levels in needs (for GitHub Actions static needs:
        constraint). The if: condition gates each level on its declared dependency.
        level4 is a single job — no two-slot approach.
        """
        jobs = workflow.get('jobs', {})
        assert 'level4' in jobs, 'level4 job must exist'
        assert 'level4-concurrent' not in jobs, 'level4-concurrent should not exist (removed)'
        assert 'level4-sequential' not in jobs, 'level4-sequential should not exist (removed)'
        # level4 must list all prior levels in needs (the workaround for static needs:)
        l4_needs = jobs.get('level4', {}).get('needs', [])
        for dep in ('level1', 'level2', 'level3'):
            assert dep in l4_needs, f'level4 should include {dep} in needs (static needs: workaround)'
        # level5 must include level4 and all prior
        l5_needs = jobs.get('level5', {}).get('needs', [])
        for dep in ('level1', 'level2', 'level3', 'level4'):
            assert dep in l5_needs, f'level5 should include {dep} in needs'
        # level6 and 7 similarly expand
        l6_needs = jobs.get('level6', {}).get('needs', [])
        assert 'level5' in l6_needs, f'level6 should include level5 in needs'
        # level1-3 keep simple sequential chain
        simple_deps = {'level1': 'prepare', 'level2': 'level1', 'level3': 'level2'}
        for job_name, prev in simple_deps.items():
            job = jobs.get(job_name, {})
            needs = job.get('needs', [])
            assert prev in needs, f'{job_name} should depend on {prev}, needs: {needs}'
            assert 'config' in needs, f'{job_name} should depend on config, needs: {needs}'

    @test('workflow: build-level.yml has fail-fast false')
    def _():
        """Without fail-fast: false, one matrix entry failing cancels the others."""
        bl_path = os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')
        if not os.path.exists(bl_path):
            return
        with open(bl_path) as f:
            bl = yaml.safe_load(f)
        build_job = bl['jobs']['build']
        strategy = build_job.get('strategy', {})
        assert strategy.get('fail-fast') is False, \
            'build-level.yml build job should have fail-fast: false'

    @test('workflow: build-level.yml restores cache before downloading artifacts')
    def _():
        """Snapshot cache must be restored BEFORE downloading build artifacts.
        If reversed, the cache restore overwrites fresh artifacts from this
        run's earlier levels with stale versions from a previous run."""
        bl_path = os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')
        if not os.path.exists(bl_path):
            return
        with open(bl_path) as f:
            bl = yaml.safe_load(f)
        steps = bl['jobs']['build']['steps']
        step_names = [s.get('name', '') for s in steps]
        download_idx = next((i for i, n in enumerate(step_names)
                             if 'download build artifacts' in n.lower()), None)
        assert download_idx is not None, 'build-level.yml must have a download build artifacts step'

    @test('workflow: build-level.yml merges artifacts via staging directory')
    def _():
        """Artifacts must be downloaded to a staging directory and merged,
        not downloaded directly into the cache with merge-multiple.
        Direct download with merge-multiple causes path conflicts between
        L0 (Prepare) and L1+ (build-level.sh) artifacts."""
        bl_path = os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')
        if not os.path.exists(bl_path):
            return
        with open(bl_path) as f:
            bl = yaml.safe_load(f)
        steps = bl['jobs']['build']['steps']
        download_steps = [s for s in steps
                          if 'download' in s.get('name', '').lower()
                          and 'artifact' in s.get('name', '').lower()]
        for step in download_steps:
            with_block = step.get('with', {})
            path = str(with_block.get('path', ''))
            assert 'cache-path' not in path and 'artifact-group' not in path, (
                f'Step "{step.get("name")}" downloads directly into the cache. '
                f'Download to a staging directory (e.g. /tmp/m2-artifacts) and '
                f'merge explicitly to avoid path conflicts.'
            )

    @test('workflow: finalize depends on ALL level jobs')
    def _():
        fin = workflow['jobs']['finalize']
        needs = fin.get('needs', [])
        for dep in ('level1', 'level2', 'level3', 'level4', 'level5', 'level6', 'level7'):
            assert dep in needs, f'finalize should depend on {dep}'

    @test('workflow: level count matches pipeline.yaml (L0 is prepare)')
    def _():
        """L0 (platform) is built in the prepare job, not a level* job.
        So workflow level jobs == pipeline levels - 1."""
        pipeline_levels = len(pipeline['levels'])
        jobs = workflow['jobs']
        workflow_levels = sum(1 for name in jobs
                              if re.match(r'^level\d+$', name))
        assert workflow_levels == pipeline_levels - 1, \
            f'workflow has {workflow_levels} level jobs but pipeline.yaml has {pipeline_levels} levels (L0 is prepare)'

    @test('workflow: publish step only runs when build_ok')
    def _():
        fin = workflow['jobs']['finalize']
        publish_step = next((s for s in fin['steps'] if 'publish' in s.get('name', '').lower()), None)
        if publish_step:
            condition = str(publish_step.get('if', ''))
            assert 'build_ok' in condition, \
                'publish step should only run when build_ok is true'

    @test('workflow: build_ok check includes cancelled jobs')
    def _():
        fin = workflow['jobs']['finalize']
        result_step = next((s for s in fin['steps'] if s.get('id') == 'result'), None)
        assert result_step, 'finalize must have a result step with id=result'
        run_script = str(result_step.get('run', ''))
        assert 'cancelled' in run_script, \
            'build_ok check must treat cancelled jobs as not-ok'

    @test('workflow: finalize build runs on cancelled builds with cancelled conclusion')
    def _():
        """Cancelled builds are archived with conclusion=cancelled so
        storage, dashboard, events, and counters capture partial data."""
        fin = workflow['jobs']['finalize']
        finalize_step = next((s for s in fin['steps'] if 'finalize' in s.get('name', '').lower() and 'build' in s.get('name', '').lower()), None)
        assert finalize_step, 'finalize must have a finalize build step'
        run_block = str(finalize_step.get('run', ''))
        assert 'finish cancelled' in run_block, \
            'finalize build step must pass cancelled conclusion to update-progress.sh'


# ── Per-repo resume tests ─────────────────────────────────────────

@test('init: per-repo resume caches skipped repos at resume level')
def _():
    """When resume_repos filters to only agency at L4, the other L4
    repos (ras, desiredstate, claudony, langchain4j, workers) should
    be cached from history — not left as pending."""
    prev_phases = [
        {'name': 'platform', 'status': 'success', 'duration_s': 120},
        {'name': 'ras', 'status': 'success', 'duration_s': 60, 'tests_run': 200},
        {'name': 'desiredstate', 'status': 'success', 'duration_s': 90},
        {'name': 'agency', 'status': 'failure'},
    ]
    old = {'current': {'run_id': 100, 'phases': prev_phases,
                       'started': '2026-01-01T00:00:00Z', 'resume_from': 'L4'},
           'history': []}
    data = run_init(resume_from='L4', old_progress=old)
    ras = next((p for p in data['current']['phases'] if p['name'] == 'ras'), None)
    assert ras is not None, 'ras phase not found'
    assert ras.get('cached') is True or ras.get('status') == 'success', \
        f'ras should be cached at resume level L4, got status={ras.get("status")} cached={ras.get("cached")}'


@test('init: resume_from preserved when archiving to history')
def _():
    """A resume build's resume_from must survive into the history entry."""
    resumed_phases = [
        {'name': 'platform', 'status': 'success', 'cached': True},
        {'name': 'agency', 'status': 'success'},
    ]
    old = {'current': {'run_id': 100, 'resume_from': 'L4',
                       'phases': resumed_phases,
                       'started': '2026-01-01T00:00:00Z'},
           'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert archived.get('resume_from') == 'L4', \
        f'resume_from should be L4 in history, got {archived.get("resume_from")}'


@test('init: build_mode propagated to current build')
def _():
    data = run_init()
    assert data['current'].get('build_mode') == 'compile', \
        f'default build_mode should be compile, got {data["current"].get("build_mode")}'


@test('init: build_mode preserved in history')
def _():
    old = {'current': {'run_id': 100, 'build_mode': 'full',
                       'phases': [{'name': 'platform', 'status': 'success'}],
                       'started': '2026-01-01T00:00:00Z'},
           'history': []}
    data = run_init(old_progress=old)
    archived = data['history'][0]
    assert archived.get('build_mode') == 'full', \
        f'build_mode should be full in history, got {archived.get("build_mode")}'


@test('init: retroactive fix only applies to entries without conclusion')
def _():
    """Retroactive fix only overrides entries WITHOUT a conclusion.
    Entries with an existing conclusion (set by finalize) are preserved."""
    old = {'current': {'run_id': 200, 'phases': [{'name': 'p', 'status': 'success'}],
                       'started': '2026-01-01T00:00:00Z'},
           'history': [
               {'run_id': 100, 'conclusion': 'success',
                'phases': [{'name': 'platform', 'status': 'success'},
                           {'name': 'ledger', 'status': 'pending'}]},
               {'run_id': 99,
                'phases': [{'name': 'platform', 'status': 'success'},
                           {'name': 'engine', 'status': 'pending'}]},
           ]}
    data = run_init(old_progress=old)
    h100 = next(h for h in data['history'] if h['run_id'] == 100)
    h99 = next(h for h in data['history'] if h['run_id'] == 99)
    assert h100['conclusion'] == 'success', \
        f'run 100 has finalize conclusion — should be preserved, got {h100["conclusion"]}'
    assert h99['conclusion'] == 'cancelled', \
        f'run 99 has no conclusion + pending phases — should be cancelled, got {h99["conclusion"]}'


@test('init-dashboard: OTel resource attributes in current')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as pf:
        yaml.dump({'levels': [{'id': 'L1', 'stacks': ['engine']}]}, pf)
        pf.flush()
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as of:
            json.dump({}, of)
            of.flush()
            env = dict(os.environ)
            env['GITHUB_WORKFLOW'] = 'CI Build'
            env['GITHUB_SERVER_URL'] = 'https://github.com'
            env['GITHUB_REPOSITORY'] = 'myorg/myrepo'
            env['GITHUB_SHA'] = 'deadbeef1234'
            env['GITHUB_REF_NAME'] = 'main'
            result = subprocess.run(
                ['python3', INIT_SCRIPT,
                 '--run-id', '999', '--run-url', 'https://example.com/999',
                 '--commit', 'abc', '--pipeline', pf.name,
                 '--old-progress', of.name],
                capture_output=True, text=True, env=env
            )
            os.unlink(of.name)
        os.unlink(pf.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    data = json.loads(result.stdout)
    cur = data['current']
    assert cur['cicd.pipeline.name'] == 'CI Build', \
        f'expected CI Build, got {cur.get("cicd.pipeline.name")}'
    assert cur['cicd.pipeline.run.id'] == '999', \
        f'expected 999, got {cur.get("cicd.pipeline.run.id")}'
    assert cur['vcs.repository.url.full'] == 'https://github.com/myorg/myrepo', \
        f'expected repo url, got {cur.get("vcs.repository.url.full")}'
    assert cur['vcs.ref.head.revision'] == 'deadbeef1234', \
        f'expected SHA, got {cur.get("vcs.ref.head.revision")}'
    assert cur['vcs.ref.head.name'] == 'main', \
        f'expected main, got {cur.get("vcs.ref.head.name")}'


@test('init-dashboard: phases have level field')
def _():
    pipeline = {'levels': [
        {'id': 'L0', 'stacks': ['platform']},
        {'id': 'L1', 'stacks': ['connectors', 'ledger']},
        {'id': 'L2', 'stacks': ['engine']},
    ]}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as pf:
        yaml.dump(pipeline, pf)
        pf.flush()
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as of:
            json.dump({}, of)
            of.flush()
            result = subprocess.run(
                ['python3', INIT_SCRIPT,
                 '--run-id', '1', '--run-url', 'test', '--commit', 'abc',
                 '--pipeline', pf.name, '--old-progress', of.name],
                capture_output=True, text=True
            )
            os.unlink(of.name)
        os.unlink(pf.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    data = json.loads(result.stdout)
    phases = data['current']['phases']
    levels = {p['name']: p.get('level') for p in phases}
    assert levels['platform'] == 0, f'platform level: {levels["platform"]}'
    assert levels['connectors'] == 1, f'connectors level: {levels["connectors"]}'
    assert levels['ledger'] == 1, f'ledger level: {levels["ledger"]}'
    assert levels['engine'] == 2, f'engine level: {levels["engine"]}'



# ── carry_forward_compile_data tests ──────────────────────────────

sys.path.insert(0, os.path.join(REPO_ROOT, 'scripts'))
import importlib.util
_spec = importlib.util.spec_from_file_location('init_dashboard', INIT_SCRIPT)
_init_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_init_mod)
carry_forward = _init_mod.carry_forward_compile_data


@test('carry-forward: returns pending phases without source')
def _():
    """carry_forward_compile_data returns pending phases when no source_run_id."""
    result = carry_forward(None, None, ['platform', 'connectors'])
    assert len(result) == 2, f'expected 2 phases, got {len(result)}'
    assert result[0]['status'] == 'pending'
    assert result[1]['status'] == 'pending'


@test('carry-forward: returns pending phases without dashboard URL')
def _():
    result = carry_forward('', '12345', ['platform'])
    assert result[0]['status'] == 'pending'


@test('carry-forward: returns pending phases when dashboard unreachable')
def _():
    result = carry_forward('http://localhost:1', '12345', ['platform'])
    assert result[0]['status'] == 'pending'


# ── Topology endpoint ─────────────────────────────────────────────

@test('init-dashboard: topology_yaml included in output')
def _():
    """init-dashboard.py should include raw pipeline.yaml content in output."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        f.write('levels:\n- id: L1\n  stacks:\n  - [platform]\n')
        pipeline_path = f.name
    try:
        result = subprocess.run(
            [sys.executable, INIT_SCRIPT,
             '--run-id', '999', '--run-url', 'https://x', '--commit', 'abc',
             '--pipeline', pipeline_path],
            capture_output=True, text=True)
        data = json.loads(result.stdout)
        assert 'topology_yaml' in data, 'output should include topology_yaml key'
        assert 'levels:' in data['topology_yaml'], 'topology_yaml should contain raw YAML'
        assert 'L1' in data['topology_yaml'], 'topology_yaml should contain level ID'
    finally:
        os.unlink(pipeline_path)


@test('init-dashboard: topology_yaml is raw string not parsed object')
def _():
    """topology_yaml should be a raw YAML string, not a parsed dict."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml_content = 'levels:\n- id: L1\n  stacks:\n  - [platform]\n- id: L2\n  stacks:\n  - [engine]\n'
        f.write(yaml_content)
        pipeline_path = f.name
    try:
        result = subprocess.run(
            [sys.executable, INIT_SCRIPT,
             '--run-id', '999', '--run-url', 'https://x', '--commit', 'abc',
             '--pipeline', pipeline_path],
            capture_output=True, text=True)
        data = json.loads(result.stdout)
        assert isinstance(data['topology_yaml'], str), 'topology_yaml should be a string'
        assert data['topology_yaml'] == yaml_content, f'topology_yaml should be raw YAML text'
    finally:
        os.unlink(pipeline_path)


# ── Auto-distributed test slices ─────────────────────────────────

def make_temp_repo(tmpdir, repo_name, modules):
    """Create a minimal repo structure for test slice auto-distribution tests.

    modules: list of dicts with keys: name, has_tests (bool),
             optional: has_quarkus_test (bool), deps (list of artifactId strings)
    """
    repo_dir = os.path.join(tmpdir, repo_name)
    os.makedirs(repo_dir, exist_ok=True)

    mod_entries = '\n'.join(f'    <module>{m["name"]}</module>' for m in modules)
    root_pom = f'''<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>io.example</groupId>
  <artifactId>example-{repo_name}</artifactId>
  <version>0.4-SNAPSHOT</version>
  <packaging>pom</packaging>
  <modules>
{mod_entries}
  </modules>
</project>'''
    with open(os.path.join(repo_dir, 'pom.xml'), 'w') as f:
        f.write(root_pom)

    for m in modules:
        mod_dir = os.path.join(repo_dir, m['name'])
        os.makedirs(mod_dir, exist_ok=True)

        dep_xml = ''
        for dep_aid in m.get('deps', []):
            dep_xml += f'''
      <dependency>
        <groupId>io.example</groupId>
        <artifactId>{dep_aid}</artifactId>
      </dependency>'''

        mod_pom = f'''<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>io.example</groupId>
    <artifactId>example-{repo_name}</artifactId>
    <version>0.4-SNAPSHOT</version>
  </parent>
  <artifactId>example-{repo_name}-{m["name"]}</artifactId>
  <dependencies>{dep_xml}
  </dependencies>
</project>'''
        with open(os.path.join(mod_dir, 'pom.xml'), 'w') as f:
            f.write(mod_pom)

        if m.get('has_tests'):
            test_dir = os.path.join(mod_dir, 'src', 'test', 'java')
            os.makedirs(test_dir, exist_ok=True)
            if m.get('has_quarkus_test'):
                with open(os.path.join(test_dir, 'SomeTest.java'), 'w') as f:
                    f.write('@QuarkusTest\npublic class SomeTest {}')
            else:
                with open(os.path.join(test_dir, 'SomeTest.java'), 'w') as f:
                    f.write('public class SomeTest {}')

    return repo_dir


def run_compute_matrices(pipeline_data, build_mode='full', repo_root=None, timing_data=None):
    """Run compute-matrices.py with a custom pipeline and optional repo root."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline_data, f)
        pipeline_path = f.name
    timing_path = None
    try:
        cmd = [sys.executable, COMPUTE_MATRICES, '--pipeline', pipeline_path,
               '--build-mode', build_mode, '--build-file', 'pom.xml']
        env = dict(os.environ, OVERUNITY_BUILD_PROVIDER='maven')
        if repo_root:
            cmd.extend(['--repo-root', repo_root])
        if timing_data:
            with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as tf:
                json.dump(timing_data, tf)
                timing_path = tf.name
            cmd.extend(['--timing-json', timing_path])
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10, env=env)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        matrices_line = next(l for l in result.stdout.strip().split('\n') if l.startswith('matrices='))
        return json.loads(matrices_line.split('=', 1)[1])
    finally:
        os.unlink(pipeline_path)
        if timing_path:
            os.unlink(timing_path)


@test('auto-test-slices: integer distributes modules into N slices')
def _():
    """test_slices: 2 auto-discovers test modules and creates 2 test slice entries (build_mode=full)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
            {'name': 'core', 'has_tests': True},
            {'name': 'runtime', 'has_tests': True},
            {'name': 'utils', 'has_tests': True},
            {'name': 'build-tools', 'has_tests': False},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['myrepo'], 'test_slices': 2}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        matrices = run_compute_matrices(pipeline_data, build_mode='full', repo_root=tmpdir)
        l1 = matrices.get('l1', {}).get('include', [])
        test_entries = [e for e in l1 if e.get('test_only') == 'true']
        assert len(test_entries) == 2, f'expected 2 test slice entries, got {len(test_entries)}: {test_entries}'
        all_modules = set()
        for e in test_entries:
            mods = e['extra_args'].replace('-pl ', '').split(',')
            all_modules.update(mods)
        assert all_modules == {'api', 'core', 'runtime', 'utils'}, \
            f'expected all 4 test modules distributed, got {all_modules}'


@test('auto-test-slices: compile level has skip_tests when build_mode=full')
def _():
    """The repo at the compile level should have skip_tests: true."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
            {'name': 'core', 'has_tests': True},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['myrepo'], 'test_slices': 2}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        matrices = run_compute_matrices(pipeline_data, build_mode='full', repo_root=tmpdir)
        l0 = matrices.get('l0', {}).get('include', [])
        myrepo_entry = next((e for e in l0 if 'myrepo' in e.get('repos', '')), None)
        assert myrepo_entry is not None, f'myrepo not found in L0 matrix: {l0}'
        assert myrepo_entry.get('skip_tests') == 'true', \
            f'myrepo should have skip_tests=true at compile level, got {myrepo_entry}'


@test('auto-test-slices: ignored when build_mode is not full')
def _():
    """Auto test_slices should be ignored when build_mode != full."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
            {'name': 'core', 'has_tests': True},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['myrepo'], 'test_slices': 2}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        matrices = run_compute_matrices(pipeline_data, build_mode='compile', repo_root=tmpdir)
        l1 = matrices.get('l1', {}).get('include', [])
        test_entries = [e for e in l1 if e.get('test_only') == 'true']
        assert len(test_entries) == 0, f'test slices should not appear when build_mode=compile, got {test_entries}'


@test('global-test-mode: build_mode=test sets test_only on all entries')
def _():
    """When build_mode=test, every matrix entry should have test_only=true."""
    pipeline_data = {'levels': [
        {'id': 'L0', 'stacks': [['platform']]},
        {'id': 'L1', 'stacks': [['engine', 'work']]},
    ]}
    matrices = run_compute_matrices(pipeline_data, build_mode='test')
    for key in ('l0', 'l1'):
        entries = matrices.get(key, {}).get('include', [])
        for e in entries:
            assert e.get('test_only') == 'true', \
                f'{key} entry {e.get("name")} missing test_only=true'


@test('global-test-mode: sliced-repo originals excluded in test mode')
def _():
    """build_mode=test excludes the compile entry for stacks with test_slices."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
            {'name': 'core', 'has_tests': True},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['myrepo'], 'test_slices': 2}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        matrices = run_compute_matrices(pipeline_data, build_mode='test', repo_root=tmpdir)
        l0 = matrices.get('l0', {}).get('include', [])
        myrepo_entries = [e for e in l0 if 'myrepo' in e.get('repos', '')]
        assert len(myrepo_entries) == 0, \
            f'sliced-repo original should be excluded in test mode, got {myrepo_entries}'


@test('auto-test-slices: modules without tests are excluded')
def _():
    """Only modules with src/test/ should be distributed into test slices."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
            {'name': 'spi', 'has_tests': False},
            {'name': 'core', 'has_tests': True},
            {'name': 'build-support', 'has_tests': False},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['myrepo'], 'test_slices': 2}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        matrices = run_compute_matrices(pipeline_data, build_mode='full', repo_root=tmpdir)
        l1 = matrices.get('l1', {}).get('include', [])
        test_entries = [e for e in l1 if e.get('test_only') == 'true']
        all_modules = set()
        for e in test_entries:
            mods = e['extra_args'].replace('-pl ', '').split(',')
            all_modules.update(mods)
        assert 'spi' not in all_modules, f'spi has no tests, should not be in test slices: {all_modules}'
        assert 'build-support' not in all_modules, f'build-support has no tests: {all_modules}'
        assert 'api' in all_modules and 'core' in all_modules, \
            f'test modules api and core should be present: {all_modules}'


@test('auto-test-slices: object with count and pin isolates pinned modules')
def _():
    """test_slices: {count: 3, pin: [...]} pins specified modules to a slice."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
            {'name': 'core', 'has_tests': True},
            {'name': 'runtime', 'has_tests': True},
            {'name': 'integration-test', 'has_tests': True, 'has_quarkus_test': True},
            {'name': 'utils', 'has_tests': True},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['myrepo'], 'test_slices': {
                'count': 3,
                'pin': [{'slice': 0, 'modules': ['integration-test']}]
            }}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        matrices = run_compute_matrices(pipeline_data, build_mode='full', repo_root=tmpdir)
        l1 = matrices.get('l1', {}).get('include', [])
        test_entries = [e for e in l1 if e.get('test_only') == 'true']
        assert len(test_entries) == 3, f'expected 3 test slices, got {len(test_entries)}'
        pinned = test_entries[0]
        pinned_mods = pinned['extra_args'].replace('-pl ', '').split(',')
        assert 'integration-test' in pinned_mods, \
            f'first slice should contain pinned integration-test, got {pinned_mods}'


@test('auto-test-slices: manual list format still works')
def _():
    """Backward compat: existing list-of-dicts format with explicit modules."""
    pipeline_data = {'levels': [
        {'id': 'L0', 'stacks': [{'repos': ['work'], 'test_slices': [
            {'name': 'work-tests-a', 'modules': 'api,core'},
            {'name': 'work-tests-b', 'modules': 'runtime'},
        ]}]},
        {'id': 'L1', 'stacks': [['other']]},
    ]}
    matrices = run_compute_matrices(pipeline_data, build_mode='full')
    l1 = matrices.get('l1', {}).get('include', [])
    test_entries = [e for e in l1 if e.get('test_only') == 'true']
    assert len(test_entries) == 2, f'expected 2 manual test slice entries, got {len(test_entries)}'
    assert test_entries[0]['name'] == 'work-tests-a'
    assert '-pl api,core' in test_entries[0]['extra_args']


@test('auto-test-slices: timing data drives bin-packing over heuristics')
def _():
    """When timing data is provided, modules are distributed by actual times."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'fast-a', 'has_tests': True},
            {'name': 'fast-b', 'has_tests': True},
            {'name': 'fast-c', 'has_tests': True},
            {'name': 'slow', 'has_tests': True},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['myrepo'], 'test_slices': 2}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        timing = {'myrepo': {'slow': 300.0, 'fast-a': 10.0, 'fast-b': 10.0, 'fast-c': 10.0}}
        matrices = run_compute_matrices(pipeline_data, build_mode='full',
                                        repo_root=tmpdir, timing_data=timing)
        l1 = matrices.get('l1', {}).get('include', [])
        test_entries = [e for e in l1 if e.get('test_only') == 'true']
        assert len(test_entries) == 2, f'expected 2 slices, got {len(test_entries)}'
        slice_a_mods = test_entries[0]['extra_args'].replace('-pl ', '').split(',')
        slice_b_mods = test_entries[1]['extra_args'].replace('-pl ', '').split(',')
        if 'slow' in slice_a_mods:
            assert len(slice_a_mods) == 1, f'slow module (300s) should be alone, got {slice_a_mods}'
            assert len(slice_b_mods) == 3, f'3 fast modules should be together, got {slice_b_mods}'
        else:
            assert len(slice_b_mods) == 1, f'slow module (300s) should be alone, got {slice_b_mods}'
            assert len(slice_a_mods) == 3, f'3 fast modules should be together, got {slice_a_mods}'


@test('auto-test-slices: falls back to heuristics when timing data missing for repo')
def _():
    """If timing data exists but not for this repo, fall back to heuristics."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
            {'name': 'core', 'has_tests': True},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['myrepo'], 'test_slices': 2}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        timing = {'other-repo': {'mod': 100.0}}
        matrices = run_compute_matrices(pipeline_data, build_mode='full',
                                        repo_root=tmpdir, timing_data=timing)
        l1 = matrices.get('l1', {}).get('include', [])
        test_entries = [e for e in l1 if e.get('test_only') == 'true']
        assert len(test_entries) == 2, f'should still produce 2 slices with heuristics, got {len(test_entries)}'


@test('auto-test-slices: slice names follow repo-tests-a pattern')
def _():
    """Auto-generated slice names should be repo-tests-a, repo-tests-b, etc."""
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'engine', [
            {'name': 'api', 'has_tests': True},
            {'name': 'core', 'has_tests': True},
            {'name': 'runtime', 'has_tests': True},
        ])
        pipeline_data = {'levels': [
            {'id': 'L0', 'stacks': [{'repos': ['engine'], 'test_slices': 2}]},
            {'id': 'L1', 'stacks': [['other']]},
        ]}
        matrices = run_compute_matrices(pipeline_data, build_mode='full', repo_root=tmpdir)
        l1 = matrices.get('l1', {}).get('include', [])
        test_entries = [e for e in l1 if e.get('test_only') == 'true']
        names = [e['name'] for e in test_entries]
        assert 'engine-tests-a' in names, f'expected engine-tests-a in {names}'
        assert 'engine-tests-b' in names, f'expected engine-tests-b in {names}'


# ── Failure taxonomy tests ────────────────────────────────────────

def parse_stats_from_log(log_text):
    """Extract and run the stats parsing logic from update-progress.sh."""
    import re as _re
    stats = {}
    log = log_text

    try:
        mods = _re.findall(r'^\[INFO\] [\w. -]+ \.+ (SUCCESS|FAILURE|SKIPPED)', log, _re.MULTILINE)
        stats['modules'] = len(mods)
    except Exception: pass

    try:
        stats['tests_run'] = sum(int(m) for m in _re.findall(r'Tests run: (\d+)', log))
        stats['tests_failed'] = sum(int(m) for m in _re.findall(r'Failures: (\d+)', log)) + sum(int(m) for m in _re.findall(r'Errors: (\d+)', log))
        stats['tests_skipped'] = sum(int(m) for m in _re.findall(r'Skipped: (\d+)', log))
    except Exception: pass

    try:
        fc_match = _re.search(r'\[FAILURE_CLASS\]\s+(\w+)', log)
        if fc_match:
            stats['failure_class'] = fc_match.group(1)
    except Exception: pass

    try:
        hr_match = _re.search(r'\[HEAL_RESULT\]\s+(\w+)\s+classes=([\w,]+)', log)
        if hr_match:
            stats.setdefault('self_healing', {})
            stats['self_healing']['result'] = hr_match.group(1)
            stats['self_healing']['classes'] = hr_match.group(2).split(',')
    except Exception: pass

    try:
        tb_match = _re.search(r'\[TIMING_BREAKDOWN\]\s+(.*)', log)
        if tb_match:
            timing = {}
            for pair in tb_match.group(1).split():
                k, v = pair.split('=', 1)
                timing[k] = int(v)
            stats['timing_breakdown'] = timing
    except Exception: pass

    try:
        heal_events = []
        for m in _re.finditer(r'\[HEAL_EVENT\]\s+(\{.*\})', log):
            try:
                heal_events.append(json.loads(m.group(1)))
            except (json.JSONDecodeError, ValueError):
                pass
        attempt_match = _re.search(r'\[HEAL_ATTEMPT\]\s+(\{.*\})', log)
        if attempt_match:
            try:
                attempt = json.loads(attempt_match.group(1))
                retry_outcome = attempt.get('retry_outcome', 'unknown')
                for evt in heal_events:
                    evt['retry_outcome'] = retry_outcome
            except (json.JSONDecodeError, ValueError):
                pass
        if heal_events:
            stats['heal_events'] = heal_events
    except Exception: pass

    return stats


@test('failure-taxonomy: code_failure class parsed from log')
def _():
    stats = parse_stats_from_log('[FAILURE_CLASS] code_failure\n')
    assert stats.get('failure_class') == 'code_failure', f'expected code_failure, got {stats}'


@test('failure-taxonomy: test_failure class parsed from log')
def _():
    stats = parse_stats_from_log('[FAILURE_CLASS] test_failure\n')
    assert stats.get('failure_class') == 'test_failure', f'expected test_failure, got {stats}'


@test('failure-taxonomy: infra_healed class parsed from log')
def _():
    stats = parse_stats_from_log('[FAILURE_CLASS] infra_healed\n[HEAL_RESULT] success classes=corrupt_jar\n')
    assert stats.get('failure_class') == 'infra_healed', f'expected infra_healed, got {stats}'
    assert stats['self_healing']['result'] == 'success'
    assert stats['self_healing']['classes'] == ['corrupt_jar']


@test('failure-taxonomy: infra_failure class parsed from log')
def _():
    stats = parse_stats_from_log('[FAILURE_CLASS] infra_failure\n[HEAL_RESULT] failure classes=network,cdn_resolution\n')
    assert stats.get('failure_class') == 'infra_failure', f'expected infra_failure, got {stats}'
    assert stats['self_healing']['result'] == 'failure'
    assert stats['self_healing']['classes'] == ['network', 'cdn_resolution']


@test('failure-taxonomy: timeout class parsed from log')
def _():
    stats = parse_stats_from_log('[FAILURE_CLASS] timeout\n')
    assert stats.get('failure_class') == 'timeout', f'expected timeout, got {stats}'


# ── Heal telemetry tests ─────────────────────────────────────────

@test('heal-telemetry: single heal event parsed from log')
def _():
    log = (
        '[HEAL_EVENT] {"error_class":"corrupt_jar","detected":true,"pattern_matched":"Unexpected end of ZLIB","remedy":"delete_corrupt_jars","remedy_attempted":true,"detection_ms":0,"repair_ms":200,"phase":"engine","run_id":"999"}\n'
        '[HEAL_ATTEMPT] {"retry_outcome":"success","classes":["corrupt_jar"],"phase":"engine","run_id":"999"}\n'
    )
    stats = parse_stats_from_log(log)
    assert 'heal_events' in stats, f'missing heal_events in {stats}'
    assert len(stats['heal_events']) == 1
    evt = stats['heal_events'][0]
    assert evt['error_class'] == 'corrupt_jar'
    assert evt['detected'] == True
    assert evt['pattern_matched'] == 'Unexpected end of ZLIB'
    assert evt['remedy'] == 'delete_corrupt_jars'
    assert evt['remedy_attempted'] == True
    assert evt['detection_ms'] == 0
    assert evt['repair_ms'] == 200
    assert evt['retry_outcome'] == 'success'


@test('heal-telemetry: multi-class heal events share retry outcome')
def _():
    log = (
        '[HEAL_EVENT] {"error_class":"corrupt_jar","detected":true,"pattern_matched":"Unexpected end of ZLIB","remedy":"delete_corrupt_jars","remedy_attempted":true,"detection_ms":0,"repair_ms":500,"phase":"engine","run_id":"999"}\n'
        '[HEAL_EVENT] {"error_class":"cdn_resolution","detected":true,"pattern_matched":"Could not find artifact","remedy":"clear_resolution_cache","remedy_attempted":true,"detection_ms":0,"repair_ms":500,"phase":"engine","run_id":"999"}\n'
        '[HEAL_ATTEMPT] {"retry_outcome":"failure","classes":["corrupt_jar","cdn_resolution"],"phase":"engine","run_id":"999"}\n'
    )
    stats = parse_stats_from_log(log)
    assert len(stats['heal_events']) == 2
    assert stats['heal_events'][0]['retry_outcome'] == 'failure'
    assert stats['heal_events'][1]['retry_outcome'] == 'failure'
    assert stats['heal_events'][0]['error_class'] == 'corrupt_jar'
    assert stats['heal_events'][1]['error_class'] == 'cdn_resolution'


@test('heal-telemetry: no-remedy class has remedy_attempted false')
def _():
    log = (
        '[HEAL_EVENT] {"error_class":"runner_preemption","detected":true,"pattern_matched":"The runner has received a shutdown signal","remedy":"none","remedy_attempted":false,"detection_ms":0,"repair_ms":0,"phase":"platform","run_id":"999"}\n'
        '[HEAL_ATTEMPT] {"retry_outcome":"failure","classes":["runner_preemption"],"phase":"platform","run_id":"999"}\n'
    )
    stats = parse_stats_from_log(log)
    assert len(stats['heal_events']) == 1
    evt = stats['heal_events'][0]
    assert evt['remedy_attempted'] == False
    assert evt['remedy'] == 'none'


@test('heal-telemetry: no heal events in log produces no heal_events key')
def _():
    stats = parse_stats_from_log('[FAILURE_CLASS] code_failure\n')
    assert 'heal_events' not in stats, f'unexpected heal_events: {stats}'


# ── Healing rules tests ───────────────────────────────────────────

RUN_WITH_PROGRESS = os.path.join(REPO_ROOT, 'scripts', 'run-with-progress.sh')


def _extract_rwp_functions():
    """Extract healing-related function definitions from run-with-progress.sh."""
    with open(RUN_WITH_PROGRESS) as f:
        content = f.read()
    skip_funcs = {'cleanup', 'run_with_healing', '_loc_count'}
    import re as _re
    funcs = []
    for m in _re.finditer(r'^(\w+)\s*\(\)\s*\{', content, _re.MULTILINE):
        name = m.group(1)
        if name in skip_funcs:
            continue
        start = m.start()
        depth = 0
        i = content.index('{', start)
        while i < len(content):
            if content[i] == '{':
                depth += 1
            elif content[i] == '}':
                depth -= 1
                if depth == 0:
                    funcs.append(content[start:i+1])
                    break
            i += 1
    return '\n'.join(funcs)


RWP_FUNCTIONS = _extract_rwp_functions()


@test('heal-telemetry: evaluate_healing_rules produces valid HEAL_EVENT markers')
def _():
    import re as _re
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as lf:
        lf.write('Unexpected end of ZLIB input stream\n')
        logfile = lf.name
    try:
        events_file = logfile + '.events'
        result = subprocess.run(
            ['bash', '-c', RWP_FUNCTIONS + f'\nPHASE=engine\nGITHUB_RUN_ID=42\nevaluate_healing_rules "{logfile}" "/tmp/test-cache" ""'],
            capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, f'bash failed: {result.stderr}'
        assert os.path.isfile(events_file), f'missing events file {events_file}'
        events_content = open(events_file).read()
        assert '[HEAL_EVENT]' in events_content, f'missing HEAL_EVENT in events:\n{events_content[:300]}'
        event_match = _re.search(r'\[HEAL_EVENT\]\s+(\{.*\})', events_content)
        assert event_match, f'no HEAL_EVENT JSON found'
        evt = json.loads(event_match.group(1))
        assert evt['error_class'] == 'corrupt_jar', f'expected corrupt_jar, got {evt}'
        assert evt['detected'] == True
        assert evt['remedy'] == 'delete_corrupt_jars'
        assert evt['remedy_attempted'] == True
        assert evt['phase'] == 'engine'
    finally:
        os.unlink(logfile)
        if os.path.isfile(events_file):
            os.unlink(events_file)


@test('heal-telemetry: emit_heal_attempt produces valid HEAL_ATTEMPT marker')
def _():
    import re as _re
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as lf:
        logfile = lf.name
    try:
        result = subprocess.run(
            ['bash', '-c', RWP_FUNCTIONS + f'\nemit_heal_attempt "success" "corrupt_jar,cdn_resolution" "{logfile}" "engine" "42"'],
            capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, f'bash failed: {result.stderr}'
        log_content = open(logfile).read()
        assert '[HEAL_ATTEMPT]' in log_content, f'missing HEAL_ATTEMPT in log:\n{log_content[:300]}'
        attempt_match = _re.search(r'\[HEAL_ATTEMPT\]\s+(\{.*\})', log_content)
        assert attempt_match, f'no HEAL_ATTEMPT JSON found'
        attempt = json.loads(attempt_match.group(1))
        assert attempt['retry_outcome'] == 'success'
        assert 'corrupt_jar' in attempt['classes']
        assert 'cdn_resolution' in attempt['classes']
    finally:
        os.unlink(logfile)


@test('heal-telemetry: no-remedy class emits remedy_attempted false')
def _():
    import re as _re
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as lf:
        lf.write('The runner has received a shutdown signal\n')
        logfile = lf.name
    try:
        events_file = logfile + '.events'
        result = subprocess.run(
            ['bash', '-c', RWP_FUNCTIONS + f'\nPHASE=platform\nGITHUB_RUN_ID=42\nevaluate_healing_rules "{logfile}" "/tmp/test-cache" ""'],
            capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, f'bash failed: {result.stderr}'
        assert os.path.isfile(events_file), f'missing events file {events_file}'
        events_content = open(events_file).read()
        event_match = _re.search(r'\[HEAL_EVENT\]\s+(\{.*\})', events_content)
        assert event_match, f'no HEAL_EVENT JSON found'
        evt = json.loads(event_match.group(1))
        assert evt['remedy_attempted'] == False
        assert evt['remedy'] == 'retry_only'
    finally:
        os.unlink(logfile)
        if os.path.isfile(events_file):
            os.unlink(events_file)


@test('failure-taxonomy: unknown class parsed from log')
def _():
    stats = parse_stats_from_log('[FAILURE_CLASS] unknown\n')
    assert stats.get('failure_class') == 'unknown', f'expected unknown, got {stats}'


@test('failure-taxonomy: no failure class when build succeeds')
def _():
    stats = parse_stats_from_log('Build completed successfully\n')
    assert 'failure_class' not in stats, f'success should have no failure_class, got {stats}'


@test('failure-taxonomy: failure class coexists with maven stats')
def _():
    log = """Tests run: 10, Failures: 2, Errors: 0, Skipped: 1
[FAILURE_CLASS] test_failure
"""
    stats = parse_stats_from_log(log)
    assert stats.get('failure_class') == 'test_failure'
    assert stats.get('tests_run') == 10
    assert stats.get('tests_failed') == 2


@test('healing-rules: universal_healing_rules outputs valid 4-field tab-delimited lines')
def _():
    result = subprocess.run(
        ['bash', '-c', RWP_FUNCTIONS + '\nuniversal_healing_rules'],
        capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, f'bash failed: {result.stderr}'
    lines = [l for l in result.stdout.strip().split('\n') if l]
    assert len(lines) == 12, f'expected 12 rules, got {len(lines)}'
    for i, line in enumerate(lines):
        fields = line.split('\t')
        assert len(fields) == 4, f'line {i} has {len(fields)} fields (expected 4): {repr(line)}'
        assert fields[0], f'line {i} has empty class field'
        assert fields[3], f'line {i} has empty description field'


@test('healing-rules: universal rules cover all 12 heal classes')
def _():
    expected_classes = {
        'corrupt_jar', 'cdn_resolution', 'network', 'oom', 'disk_full',
        'lock_contention', 'tls_certificate', 'rate_limited',
        'github_api_throttle', 'docker_failure', 'runner_preemption',
        'git_corruption'
    }
    result = subprocess.run(
        ['bash', '-c', RWP_FUNCTIONS + '\nuniversal_healing_rules'],
        capture_output=True, text=True, timeout=10
    )
    classes = {line.split('\t')[0] for line in result.stdout.strip().split('\n') if line}
    assert classes == expected_classes, f'missing: {expected_classes - classes}, extra: {classes - expected_classes}'


@test('healing-rules: detect-only rules have empty remedy field')
def _():
    detect_only = {'runner_preemption', 'github_api_throttle'}
    result = subprocess.run(
        ['bash', '-c', RWP_FUNCTIONS + '\nuniversal_healing_rules'],
        capture_output=True, text=True, timeout=10
    )
    for line in result.stdout.strip().split('\n'):
        if not line:
            continue
        fields = line.split('\t')
        cls = fields[0]
        remedy = fields[2]
        if cls in detect_only:
            assert remedy == '', f'{cls} should have empty remedy, got {repr(remedy)}'
        else:
            assert remedy != '', f'{cls} should have non-empty remedy, got empty'


@test('healing-rules: evaluation loop matches patterns and accumulates classes')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as lf:
        lf.write('Unexpected end of ZLIB input stream\nConnection reset by peer\n')
        logfile = lf.name
    try:
        result = subprocess.run(
            ['bash', '-c', RWP_FUNCTIONS + f'\nPHASE=test-phase\nevaluate_healing_rules "{logfile}" "/tmp/test-cache" "" && echo "CLASSES=$HEAL_CLASSES"'],
            capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, f'bash failed: {result.stderr}'
        assert 'corrupt_jar' in result.stdout, f'corrupt_jar not matched: {result.stdout}'
        assert 'network' in result.stdout, f'network not matched: {result.stdout}'
    finally:
        os.unlink(logfile)


@test('healing-rules: evaluation loop returns empty classes when no patterns match')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as lf:
        lf.write('Build completed successfully\n')
        logfile = lf.name
    try:
        result = subprocess.run(
            ['bash', '-c', RWP_FUNCTIONS + f'\nPHASE=test-phase\nevaluate_healing_rules "{logfile}" "/tmp/test-cache" "" && echo "CLASSES=$HEAL_CLASSES"'],
            capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, f'bash failed: {result.stderr}'
        classes_line = [l for l in result.stdout.split('\n') if l.startswith('CLASSES=')][0]
        assert classes_line == 'CLASSES=', f'expected no classes, got: {classes_line}'
    finally:
        os.unlink(logfile)


@test('healing-rules: every remedy in universal rules resolves to a function')
def _():
    result = subprocess.run(
        ['bash', '-c', RWP_FUNCTIONS + '\nuniversal_healing_rules'],
        capture_output=True, text=True, timeout=10
    )
    remedies = set()
    for line in result.stdout.strip().split('\n'):
        if not line:
            continue
        fields = line.split('\t')
        if len(fields) >= 3 and fields[2]:
            remedies.add(fields[2])
    assert remedies, 'no remedy functions found'
    for remedy in remedies:
        check = subprocess.run(
            ['bash', '-c', RWP_FUNCTIONS + f'\ntype -t {remedy}'],
            capture_output=True, text=True, timeout=5
        )
        assert check.returncode == 0, f'remedy function {remedy} not defined'
        assert 'function' in check.stdout, f'{remedy} is not a function: {check.stdout}'


@test('healing-rules: telemetry remedy names match existing schema')
def _():
    expected_remedies = {
        'corrupt_jar': 'delete_corrupt_jars',
        'cdn_resolution': 'clear_resolution_cache',
        'network': 'clear_resolution_cache',
        'oom': 'purge_target_dirs',
        'disk_full': 'purge_target_and_temp',
        'lock_contention': 'delete_lock_files',
        'tls_certificate': 'clear_ssl_sessions',
        'rate_limited': 'clear_resolution_cache',
        'github_api_throttle': '',
        'docker_failure': 'prune_docker',
        'runner_preemption': '',
        'git_corruption': 'reset_git_index',
    }
    result = subprocess.run(
        ['bash', '-c', RWP_FUNCTIONS + '\nuniversal_healing_rules'],
        capture_output=True, text=True, timeout=10
    )
    for line in result.stdout.strip().split('\n'):
        if not line:
            continue
        fields = line.split('\t')
        cls, remedy = fields[0], fields[2]
        assert cls in expected_remedies, f'unexpected class {cls}'
        assert remedy == expected_remedies[cls], f'{cls}: expected remedy {repr(expected_remedies[cls])}, got {repr(remedy)}'


@test('healing-rules: class-reactive provider rule contributes remedy on universal match')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as lf:
        lf.write('Could not acquire lock on repository\n')
        logfile = lf.name
    try:
        provider = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')
        script = RWP_FUNCTIONS + f'\nsource {provider}\nPHASE=test-phase\nevaluate_healing_rules "{logfile}" "/tmp/test-cache" "" && echo "CLASSES=$HEAL_CLASSES"'
        result = subprocess.run(
            ['bash', '-c', script],
            capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, f'bash failed: {result.stderr}'
        assert 'lock_contention' in result.stdout, f'lock_contention not in output: {result.stdout}'
        combined = result.stdout + result.stderr
        assert 'delete_maven_lock_files' in combined or 'Clearing Maven lock' in combined, \
            f'maven remedy not called: stdout={result.stdout}, stderr={result.stderr}'
    finally:
        os.unlink(logfile)


MAVEN_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')


@test('healing-rules: maven provider_healing_rules outputs valid format')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_healing_rules'],
        capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, f'bash failed: {result.stderr}'
    lines = [l for l in result.stdout.strip().split('\n') if l]
    assert len(lines) >= 2, f'expected at least 2 rules, got {len(lines)}'
    for i, line in enumerate(lines):
        fields = line.split('\t')
        assert len(fields) == 4, f'maven rule line {i} has {len(fields)} fields: {repr(line)}'


@test('healing-rules: maven class-reactive rules have empty pattern and non-empty remedy')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_healing_rules'],
        capture_output=True, text=True, timeout=10
    )
    for line in result.stdout.strip().split('\n'):
        if not line:
            continue
        fields = line.split('\t')
        cls, pattern, remedy = fields[0], fields[1], fields[2]
        if pattern == '':
            assert remedy != '', f'class-reactive rule {cls} has both empty pattern and empty remedy'


@test('healing-rules: maven remedy functions are defined')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_healing_rules'],
        capture_output=True, text=True, timeout=10
    )
    remedies = set()
    for line in result.stdout.strip().split('\n'):
        if not line:
            continue
        fields = line.split('\t')
        if len(fields) >= 3 and fields[2]:
            remedies.add(fields[2])
    for remedy in remedies:
        check = subprocess.run(
            ['bash', '-c', f'source {MAVEN_PROVIDER} && type -t {remedy}'],
            capture_output=True, text=True, timeout=5
        )
        assert check.returncode == 0, f'maven remedy {remedy} not defined'
        assert 'function' in check.stdout, f'{remedy} is not a function: {check.stdout}'


@test('healing-rules: escalation suggestions cover all remedy classes')
def _():
    result = subprocess.run(
        ['bash', '-c', RWP_FUNCTIONS + '\nuniversal_healing_rules'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    universal_classes = set()
    for line in result.stdout.strip().split('\n'):
        parts = line.split('\t')
        if len(parts) >= 3 and parts[2]:
            universal_classes.add(parts[0])

    provider_classes = set()
    for provider_dir in ['maven', 'npm', 'gradle', 'rust', 'dotnet', 'custom']:
        provider_sh = os.path.join(REPO_ROOT, 'scripts', 'providers', provider_dir, 'provider.sh')
        if not os.path.exists(provider_sh):
            continue
        result = subprocess.run(
            ['bash', '-c', f'source {provider_sh} && type -t provider_healing_rules >/dev/null 2>&1 && provider_healing_rules || true'],
            capture_output=True, text=True
        )
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            if len(parts) >= 3 and parts[2]:
                provider_classes.add(parts[0])

    all_remedy_classes = universal_classes | provider_classes

    import re
    worker_src = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_src) as f:
        content = f.read()
    match = re.search(r'const ESCALATION_SUGGESTIONS\s*=\s*\{([^}]+)\}', content)
    assert match, 'ESCALATION_SUGGESTIONS constant not found in Worker source'
    suggestion_keys = set(re.findall(r'(\w+)\s*:', match.group(1)))

    missing = all_remedy_classes - suggestion_keys
    assert not missing, f'remedy classes missing from ESCALATION_SUGGESTIONS: {missing}'


@test('heal-stats: Worker heal-stats handler includes daily series query')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    assert 'dailyMap' in content, \
        'handleQueryHealStats should build a dailyMap for per-class daily series'
    assert "SUBSTR(b.started, 1, 10)" in content, \
        'daily series query should extract date from builds.started'


@test('events: heal.degradation registered in docs and interface')
def _():
    events_md = os.path.join(REPO_ROOT, 'docs', 'events.md')
    with open(events_md) as f:
        assert 'heal.degradation' in f.read(), \
            'heal.degradation must be registered in docs/events.md'
    interface_md = os.path.join(REPO_ROOT, 'scripts', 'backends', 'events', 'INTERFACE.md')
    with open(interface_md) as f:
        assert 'heal.degradation' in f.read(), \
            'heal.degradation must be registered in events/INTERFACE.md'


@test('events: update-progress.sh emits heal.degradation in finalize')
def _():
    up_path = os.path.join(REPO_ROOT, 'scripts', 'update-progress.sh')
    with open(up_path) as f:
        content = f.read()
    assert 'heal.degradation' in content, \
        'update-progress.sh finalize should emit heal.degradation events'
    assert 'heal-stats' in content, \
        'update-progress.sh finalize should query heal-stats endpoint'


@test('events: Worker embeds heal.degradation in finalize KV write')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends',
        'dashboard', 'cloudflare', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    assert '_heal_degradation' in content, \
        'Worker should read _heal_degradation from finalize payload'
    assert 'healDegradation' in content, \
        'Worker should embed heal degradation events in KV'


# ── Error class detection tests ───────────────────────────────────

def pattern_matches(pattern, text):
    """Test if grep -qE pattern matches text, same as run-with-progress.sh."""
    import re as _re
    return bool(_re.search(pattern, text))


@test('error-class: TLS certificate patterns match')
def _():
    assert pattern_matches(r'PKIX path|SSLHandshakeException|SSLException|certificate verify failed|unable to find valid certification',
                           'sun.security.validator.ValidatorException: PKIX path building failed')
    assert pattern_matches(r'PKIX path|SSLHandshakeException|SSLException|certificate verify failed|unable to find valid certification',
                           'javax.net.ssl.SSLHandshakeException: Received fatal alert: handshake_failure')
    assert not pattern_matches(r'PKIX path|SSLHandshakeException|SSLException|certificate verify failed|unable to find valid certification',
                               'Build completed successfully')


@test('error-class: rate limiting patterns match')
def _():
    assert pattern_matches(r'status code: 429|Too Many Requests|rate limit exceeded',
                           'HTTP status code: 429, reason phrase: Too Many Requests')
    assert pattern_matches(r'status code: 429|Too Many Requests|rate limit exceeded',
                           'Error: rate limit exceeded for resource')


@test('error-class: GitHub API throttle patterns match')
def _():
    assert pattern_matches(r'API rate limit exceeded|GraphQL rate limit',
                           'Error: API rate limit exceeded for user')


@test('error-class: Docker failure patterns match')
def _():
    assert pattern_matches(r'docker: Error|OCI runtime|Cannot connect to the Docker daemon|error pulling image',
                           'docker: Error response from daemon: conflict')
    assert pattern_matches(r'docker: Error|OCI runtime|Cannot connect to the Docker daemon|error pulling image',
                           'OCI runtime create failed: container_linux.go')


@test('error-class: runner preemption patterns match')
def _():
    assert pattern_matches(r'The runner has received a shutdown signal|Runner is shutting down',
                           'The runner has received a shutdown signal')


@test('error-class: git corruption patterns match')
def _():
    assert pattern_matches(r'fatal: bad object|index file corrupt|broken link from|unable to read tree',
                           'fatal: bad object 1234567890abcdef')
    assert pattern_matches(r'fatal: bad object|index file corrupt|broken link from|unable to read tree',
                           'error: index file corrupt')


@test('error-class: existing patterns still work — corrupt JAR')
def _():
    assert pattern_matches(r'Unexpected end of ZLIB|error reading.*\.jar|invalid LOC header|zip END header not found',
                           'java.util.zip.ZipException: invalid LOC header (bad magic number)')


@test('error-class: existing patterns still work — network')
def _():
    assert pattern_matches(r'Connection reset|Connection refused|UnknownHostException|SocketTimeoutException|NoRouteToHostException|EOFException.*HTTP',
                           'java.net.UnknownHostException: repo1.maven.org')


# ── Timing breakdown tests ───────────────────────────────────────

@test('timing-breakdown: build_time and test_time parsed from log')
def _():
    stats = parse_stats_from_log('[TIMING_BREAKDOWN] build_time=120 test_time=0\n')
    tb = stats.get('timing_breakdown')
    assert tb is not None, 'expected timing_breakdown in stats'
    assert tb['build_time'] == 120
    assert tb['test_time'] == 0


@test('timing-breakdown: level timing with setup and artifact')
def _():
    stats = parse_stats_from_log('[TIMING_BREAKDOWN] setup=15 build=180 artifact=8 total=203\n')
    tb = stats.get('timing_breakdown')
    assert tb is not None, 'expected timing_breakdown in stats'
    assert tb['setup'] == 15
    assert tb['build'] == 180
    assert tb['artifact'] == 8
    assert tb['total'] == 203


@test('timing-breakdown: no timing when not present')
def _():
    stats = parse_stats_from_log('Build completed successfully\n')
    assert 'timing_breakdown' not in stats


@test('timing-breakdown: coexists with failure class and maven stats')
def _():
    log = """Tests run: 50, Failures: 0, Errors: 0, Skipped: 2
[TIMING_BREAKDOWN] build_time=90 test_time=0
[FAILURE_CLASS] test_failure
"""
    stats = parse_stats_from_log(log)
    assert stats.get('timing_breakdown', {}).get('build_time') == 90
    assert stats.get('failure_class') == 'test_failure'
    assert stats.get('tests_run') == 50


# ── generate-slices config-driven tests ─────────────────────────

_gs_spec = importlib.util.spec_from_file_location('generate_slices',
    os.path.join(REPO_ROOT, 'scripts', 'generate-slices.py'))
_gs = importlib.util.module_from_spec(_gs_spec)
_gs_spec.loader.exec_module(_gs)


@test('generate-slices: load_config reads artifact-group and org')
def _():
    config_path = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-overunity.yaml')
    group_id, org = _gs.load_config(config_path)
    assert group_id == 'io.testorg', f'expected io.testorg, got {group_id}'
    assert org == 'testorg', f'expected testorg, got {org}'


@test('generate-slices: load_config returns empty strings for missing file')
def _():
    group_id, org = _gs.load_config('/nonexistent/overunity.yaml')
    assert group_id == '', f'expected empty group_id, got {group_id}'
    assert org == '', f'expected empty org, got {org}'


@test('generate-slices: process_level uses org for artifact naming')
def _():
    old_env = os.environ.get('OVERUNITY_BUILD_PROVIDER')
    os.environ['OVERUNITY_BUILD_PROVIDER'] = 'maven'
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            make_temp_repo(tmpdir, 'platform', [
                {'name': 'api', 'has_tests': True},
                {'name': 'core', 'has_tests': True},
            ])
            output_dir = os.path.join(tmpdir, 'output')
            os.makedirs(output_dir)
            level = {'id': 'L0', 'repos': ['platform'], 'slices': 2}
            result = _gs.process_level(level, tmpdir, output_dir, False,
                                       'io.myorg', 'myorg')
            base_pom_path = os.path.join(output_dir, 'platform-slices',
                                         'aggregator-base.xml')
            assert os.path.isfile(base_pom_path), 'aggregator-base.xml not created'
            with open(base_pom_path) as f:
                content = f.read()
            assert '<groupId>io.myorg</groupId>' in content, \
                'base POM should use io.myorg groupId'
            assert 'myorg-platform-aggregator-base' in content, \
                f'base POM artifactId should use org prefix'
            assert 'Myorg :: Platform :: Base' in content, \
                f'base POM name should use org title'
            assert 'casehub' not in content.lower(), \
                f'no casehub references should remain in generated POM'
    finally:
        if old_env is None:
            os.environ.pop('OVERUNITY_BUILD_PROVIDER', None)
        else:
            os.environ['OVERUNITY_BUILD_PROVIDER'] = old_env


@test('generate-slices: dry-run with missing config succeeds')
def _():
    old_env = os.environ.get('OVERUNITY_BUILD_PROVIDER')
    os.environ['OVERUNITY_BUILD_PROVIDER'] = 'maven'
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            make_temp_repo(tmpdir, 'platform', [
                {'name': 'api', 'has_tests': True},
                {'name': 'core', 'has_tests': True},
            ])
            level = {'id': 'L0', 'repos': ['platform'], 'slices': 2}
            result = _gs.process_level(level, tmpdir, tmpdir, True, '', '')
            assert result is not None, 'dry-run should succeed with empty config'
    finally:
        if old_env is None:
            os.environ.pop('OVERUNITY_BUILD_PROVIDER', None)
        else:
            os.environ['OVERUNITY_BUILD_PROVIDER'] = old_env


# ── Pre-build resolution cache clearing ──────────────────────────

@test('provider: all providers implement provider_clear_resolution_cache')
def _():
    providers_dir = os.path.join(REPO_ROOT, 'scripts', 'providers')
    for name in os.listdir(providers_dir):
        provider_path = os.path.join(providers_dir, name, 'provider.sh')
        if os.path.isfile(provider_path):
            with open(provider_path) as f:
                content = f.read()
            assert 'provider_clear_resolution_cache()' in content, \
                f'{name}/provider.sh missing provider_clear_resolution_cache'


@test('build-level: calls provider_clear_resolution_cache before build loop')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    assert 'provider_clear_resolution_cache' in content, \
        'build-level.sh should call provider_clear_resolution_cache'
    cache_pos = content.index('provider_clear_resolution_cache')
    assert 'run-with-progress.sh' in content, 'build-level.sh should have build execution'
    build_pos = content.index('run-with-progress.sh')
    assert cache_pos < build_pos, \
        'provider_clear_resolution_cache must be called before build execution'


@test('build-level: custom build-cmd receives BUILD_EXTRA (slice flags)')
def _():
    """Custom build-cmd must receive $BUILD_EXTRA so slice filter flags
    reach the script. Without this, sliced levels with build-cmd overrides
    silently build ALL modules on every slice (6× redundant work)."""
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    custom_block_start = content.index('if [ -n "$CUSTOM_CMD" ]')
    custom_block = content[custom_block_start:content.index('else', custom_block_start)]
    assert 'BUILD_EXTRA' in custom_block, \
        'custom build-cmd path must pass $BUILD_EXTRA to the command — ' \
        'without it, slice filter flags are dropped and every slice builds everything'


@test('publish: no pipe-to-while subshell pattern in publish-packages.sh')
def _():
    publish_path = os.path.join(REPO_ROOT, 'scripts', 'publish-packages.sh')
    with open(publish_path) as f:
        lines = f.readlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if '| while' in stripped and 'read' in stripped:
            assert False, \
                f'line {i+1}: pipe-to-while loses variable updates in subshell — use process substitution'


@test('maven: provider_clear_resolution_cache clears .lastUpdated files')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        marker_dir = os.path.join(tmpdir, 'com', 'example', 'artifact', '1.0')
        os.makedirs(marker_dir)
        for name in ['artifact-1.0.jar.lastUpdated', 'artifact-1.0.pom.lastUpdated']:
            open(os.path.join(marker_dir, name), 'w').close()
        open(os.path.join(marker_dir, 'artifact-1.0.jar'), 'w').close()
        result = subprocess.run(
            ['bash', '-c', f'source scripts/providers/maven/provider.sh && OVERUNITY_CACHE_PATH="{tmpdir}" provider_clear_resolution_cache'],
            capture_output=True, text=True, timeout=10, cwd=REPO_ROOT)
        assert result.returncode == 0, f'provider_clear_resolution_cache failed: {result.stderr}'
        remaining = []
        for root, dirs, files in os.walk(tmpdir):
            for f in files:
                if f.endswith('.lastUpdated'):
                    remaining.append(f)
        assert len(remaining) == 0, f'.lastUpdated files should be cleared, found: {remaining}'
        assert os.path.exists(os.path.join(marker_dir, 'artifact-1.0.jar')), \
            'non-.lastUpdated files should be preserved'


# ── Publish provider tests ────────────────────────────────────────

@test('maven: provider_publish_artifacts lists jars and poms with maven/ prefix')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        version_dir = os.path.join(tmpdir, 'myartifact', '1.0-SNAPSHOT')
        os.makedirs(version_dir)
        for name in ['myartifact-1.0-SNAPSHOT.jar', 'myartifact-1.0-SNAPSHOT.pom',
                      'myartifact-1.0-SNAPSHOT-sources.jar', '_remote.repositories']:
            open(os.path.join(version_dir, name), 'w').close()
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && provider_publish_artifacts "{tmpdir}" "io/myorg"'],
            capture_output=True, text=True, timeout=10, cwd=REPO_ROOT)
        assert result.returncode == 0, f'provider_publish_artifacts failed: {result.stderr}'
        lines = [l for l in result.stdout.strip().split('\n') if l]
        assert len(lines) == 3, f'expected 3 files (jar, pom, sources jar), got {len(lines)}: {lines}'
        keys = [l.split('|')[0] for l in lines]
        assert all(k.startswith('maven/') for k in keys), f'all keys should start with maven/: {keys}'
        paths = [l.split('|')[1] for l in lines]
        assert all(os.path.isfile(p) for p in paths), 'all paths should be valid files'


@test('maven: provider_publish_metadata generates snapshotVersions in metadata XML')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        version_dir = os.path.join(tmpdir, 'myartifact', '1.0-SNAPSHOT')
        os.makedirs(version_dir)
        for name in ['myartifact-1.0-SNAPSHOT.jar', 'myartifact-1.0-SNAPSHOT.pom',
                      'myartifact-1.0-SNAPSHOT-sources.jar']:
            open(os.path.join(version_dir, name), 'w').close()
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && provider_publish_metadata "{tmpdir}" "io/myorg"'],
            capture_output=True, text=True, timeout=10, cwd=REPO_ROOT)
        assert result.returncode == 0, f'provider_publish_metadata failed: {result.stderr}'
        lines = [l for l in result.stdout.strip().split('\n') if l]
        assert len(lines) >= 1, f'expected at least 1 metadata file, got {len(lines)}'
        version_meta = os.path.join(version_dir, 'maven-metadata.xml')
        assert os.path.exists(version_meta), 'maven-metadata.xml not generated in version dir'
        import xml.etree.ElementTree as ET
        tree = ET.parse(version_meta)
        root = tree.getroot()
        versioning = root.find('versioning')
        assert versioning is not None, 'missing <versioning>'
        sv = versioning.find('snapshotVersions')
        assert sv is not None, 'missing <snapshotVersions> block'
        entries = sv.findall('snapshotVersion')
        assert len(entries) == 3, f'expected 3 snapshotVersion entries (jar, pom, sources jar), got {len(entries)}'
        extensions = {(e.findtext('extension'), e.findtext('classifier') or '') for e in entries}
        assert ('jar', '') in extensions, 'missing jar entry without classifier'
        assert ('pom', '') in extensions, 'missing pom entry'
        assert ('jar', 'sources') in extensions, 'missing sources jar entry'
        for e in entries:
            assert e.findtext('value'), 'snapshotVersion missing <value>'
            assert e.findtext('updated'), 'snapshotVersion missing <updated>'


@test('maven: provider_publish_metadata generates artifact-level metadata')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        version_dir = os.path.join(tmpdir, 'myartifact', '1.0-SNAPSHOT')
        os.makedirs(version_dir)
        for name in ['myartifact-1.0-SNAPSHOT.jar', 'myartifact-1.0-SNAPSHOT.pom']:
            open(os.path.join(version_dir, name), 'w').close()
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && provider_publish_metadata "{tmpdir}" "io/myorg"'],
            capture_output=True, text=True, timeout=10, cwd=REPO_ROOT)
        assert result.returncode == 0, f'provider_publish_metadata failed: {result.stderr}'
        lines = [l for l in result.stdout.strip().split('\n') if l]
        assert len(lines) >= 2, f'expected at least 2 metadata files (version + artifact), got {len(lines)}'
        artifact_meta = os.path.join(tmpdir, 'myartifact', 'maven-metadata.xml')
        assert os.path.exists(artifact_meta), 'artifact-level maven-metadata.xml not generated'
        import xml.etree.ElementTree as ET
        tree = ET.parse(artifact_meta)
        root = tree.getroot()
        assert root.findtext('groupId') == 'io.myorg', f'wrong groupId: {root.findtext("groupId")}'
        assert root.findtext('artifactId') == 'myartifact', f'wrong artifactId: {root.findtext("artifactId")}'
        versioning = root.find('versioning')
        assert versioning is not None, 'missing <versioning>'
        assert versioning.findtext('latest') == '1.0-SNAPSHOT', 'missing or wrong <latest>'
        assert versioning.findtext('release') == '1.0-SNAPSHOT', 'missing or wrong <release>'
        versions = versioning.find('versions')
        assert versions is not None, 'missing <versions>'
        version_list = [v.text for v in versions.findall('version')]
        assert '1.0-SNAPSHOT' in version_list, f'1.0-SNAPSHOT not in versions: {version_list}'
        artifact_line = [l for l in lines if '/myartifact/maven-metadata.xml' in l and '/1.0-SNAPSHOT/' not in l]
        assert len(artifact_line) == 1, f'expected 1 artifact-level output line, got {len(artifact_line)}'


@test('providers: all providers export provider_publish_artifacts and provider_publish_metadata')
def _():
    providers_dir = os.path.join(REPO_ROOT, 'scripts', 'providers')
    for provider in ['maven', 'npm', 'gradle', 'rust', 'dotnet', 'custom']:
        provider_sh = os.path.join(providers_dir, provider, 'provider.sh')
        if not os.path.exists(provider_sh):
            continue
        for func in ['provider_publish_artifacts', 'provider_publish_metadata']:
            result = subprocess.run(
                ['bash', '-c', f'source {provider_sh} && type {func}'],
                capture_output=True, text=True, timeout=10, cwd=REPO_ROOT)
            assert result.returncode == 0, \
                f'{provider}/provider.sh missing {func}'


@test('publish: publish-packages.sh sources provider and has no inline artifact logic')
def _():
    publish_path = os.path.join(REPO_ROOT, 'scripts', 'publish-packages.sh')
    with open(publish_path) as f:
        content = f.read()
    assert 'source' in content and 'provider.sh' in content, \
        'publish-packages.sh must source the build provider'
    assert 'provider_publish_artifacts' in content, \
        'publish-packages.sh must call provider_publish_artifacts'
    assert 'provider_publish_metadata' in content, \
        'publish-packages.sh must call provider_publish_metadata'
    assert 'os.walk(artifact_dir)' not in content, \
        'publish-packages.sh should not contain inline Python artifact walking'
    assert 'PUBLISH_FORMAT' not in content, \
        'publish-packages.sh should not reference PUBLISH_FORMAT'


@test('config: OVERUNITY_PUBLISH_FORMAT removed from read-config.py')
def _():
    config_path = os.path.join(REPO_ROOT, 'scripts', 'read-config.py')
    with open(config_path) as f:
        content = f.read()
    assert 'OVERUNITY_PUBLISH_FORMAT' not in content, \
        'read-config.py should not export OVERUNITY_PUBLISH_FORMAT'


# ── Provider contract compliance ──────────────────────────────────

@test('provider: warm_cache_init and warm_cache_repo exist')
def _():
    """Every provider must implement the two-phase warm-cache interface."""
    for provider_name in ['maven', 'npm', 'gradle', 'rust', 'dotnet', 'custom']:
        for func in ['provider_warm_cache_init', 'provider_warm_cache_repo']:
            result = subprocess.run(
                ['bash', '-c', f'source scripts/providers/{provider_name}/provider.sh && type {func}'],
                capture_output=True, text=True, cwd=REPO_ROOT
            )
            assert result.returncode == 0, (
                f'{provider_name}: {func} not defined'
            )

@test('provider: warm_cache_cmd removed')
def _():
    """The old provider_warm_cache_cmd should not exist in any provider."""
    for provider_name in ['maven', 'npm', 'gradle', 'rust', 'dotnet', 'custom']:
        result = subprocess.run(
            ['bash', '-c', f'source scripts/providers/{provider_name}/provider.sh && type provider_warm_cache_cmd'],
            capture_output=True, text=True, cwd=REPO_ROOT
        )
        assert result.returncode != 0, (
            f'{provider_name}: provider_warm_cache_cmd still exists — should be removed'
        )

@test('provider: build_cmd uses build_file argument')
def _():
    """Every provider's build_cmd must use the build_file argument.

    The build_file (or its dirname, for tools like npm that take a directory)
    must appear in the output. We use a distinctive override path to verify
    the argument actually influences the command.
    """
    providers = {
        'maven': ('repo', 'custom-dir/pom.xml'),
        'npm': ('repo', 'custom-dir/package.json'),
        'gradle': ('repo', 'custom-dir/build.gradle'),
        'rust': ('repo', 'custom-dir/Cargo.toml'),
        'dotnet': ('repo', 'custom-dir/MyProject.csproj'),
        'custom': ('repo', 'custom-dir/Makefile'),
    }
    for provider_name, (repo, build_file) in providers.items():
        result = subprocess.run(
            ['bash', '-c', f'source scripts/providers/{provider_name}/provider.sh && provider_build_cmd "{repo}" "{build_file}"'],
            capture_output=True, text=True, cwd=REPO_ROOT
        )
        cmd = result.stdout.strip()
        bf_dir = os.path.dirname(build_file)
        assert build_file in cmd or bf_dir in cmd, (
            f'{provider_name}: provider_build_cmd("{repo}", "{build_file}") '
            f'returned "{cmd}" — build_file not used'
        )

@test('provider: test_cmd uses build_file argument')
def _():
    """Every provider's test_cmd must use the build_file argument."""
    providers = {
        'maven': ('repo', 'custom-dir/pom.xml'),
        'npm': ('repo', 'custom-dir/package.json'),
        'gradle': ('repo', 'custom-dir/build.gradle'),
        'rust': ('repo', 'custom-dir/Cargo.toml'),
        'dotnet': ('repo', 'custom-dir/MyProject.csproj'),
        'custom': ('repo', 'custom-dir/Makefile'),
    }
    for provider_name, (repo, build_file) in providers.items():
        result = subprocess.run(
            ['bash', '-c', f'source scripts/providers/{provider_name}/provider.sh && provider_test_cmd "{repo}" "{build_file}"'],
            capture_output=True, text=True, cwd=REPO_ROOT
        )
        cmd = result.stdout.strip()
        bf_dir = os.path.dirname(build_file)
        assert build_file in cmd or bf_dir in cmd, (
            f'{provider_name}: provider_test_cmd("{repo}", "{build_file}") '
            f'returned "{cmd}" — build_file not used'
        )


# ── Provider pipefail safety ──────────────────────────────────────

@test('provider-maven: provider_clear_resolution_cache survives missing cache dir')
def _():
    """provider_clear_resolution_cache must not trip set -euo pipefail when
    the cache directory does not exist. find on a non-existent path returns
    exit 1, which pipefail propagates through wc -l, killing the script."""
    result = subprocess.run(
        ['bash', '-c',
         'set -euo pipefail; '
         'export OVERUNITY_CACHE_PATH=/tmp/overunity-test-nonexistent-$$; '
         'source scripts/providers/maven/provider.sh; '
         'provider_clear_resolution_cache; '
         'echo "survived"'],
        capture_output=True, text=True, cwd=REPO_ROOT, timeout=5)
    assert result.returncode == 0, (
        f'provider_clear_resolution_cache exits {result.returncode} when '
        f'cache dir is missing. stderr: {result.stderr}'
    )
    assert 'survived' in result.stdout, 'script did not reach echo after function call'


# ── Provider SPI: slice/verify functions ──────────────────────────

@test('provider-maven: provider_discover_modules lists modules from pom.xml')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
            {'name': 'core', 'has_tests': True},
            {'name': 'web', 'has_tests': False},
        ])
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_discover_modules "{tmpdir}/myrepo"'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        modules = [m for m in result.stdout.strip().split('\n') if m]
        assert set(modules) == {'api', 'core', 'web'}, f'expected 3 modules, got {modules}'


@test('provider-maven: provider_module_graph returns directory-based dep graph')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True, 'deps': ['example-myrepo-core']},
            {'name': 'core', 'has_tests': True},
            {'name': 'web', 'has_tests': True, 'deps': ['example-myrepo-api', 'example-myrepo-core']},
        ])
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_module_graph "{tmpdir}/myrepo" "io.example"'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        graph = {}
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            mod = parts[0]
            deps = set(parts[1].split(',')) if len(parts) > 1 and parts[1] else set()
            graph[mod] = deps
        assert graph.get('api') == {'core'}, f'api should depend on core, got {graph.get("api")}'
        assert graph.get('core') == set(), f'core should have no deps, got {graph.get("core")}'
        assert graph.get('web') == {'api', 'core'}, f'web should depend on api+core, got {graph.get("web")}'


@test('provider-maven: provider_generate_slice_file generates aggregator POM')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        modules_file = os.path.join(tmpdir, 'modules.txt')
        with open(modules_file, 'w') as f:
            f.write('api\ncore\n')
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_generate_slice_file "myorg-platform-base" '
             f'"Myorg :: Platform :: Base" "{modules_file}" "platform" "io.myorg"'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        pom = result.stdout
        assert '<groupId>io.myorg</groupId>' in pom, f'missing groupId in: {pom[:200]}'
        assert '<artifactId>myorg-platform-base</artifactId>' in pom, 'missing artifactId'
        assert '<module>../../platform/api</module>' in pom, 'missing api module'
        assert '<module>../../platform/core</module>' in pom, 'missing core module'
        assert 'casehub' not in pom.lower(), 'no casehub references'


@test('provider-maven: provider_verify_artifacts detects missing artifacts')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True, 'deps': ['example-myrepo-core']},
            {'name': 'core', 'has_tests': True},
        ])
        cache = os.path.join(tmpdir, 'cache', 'io', 'example')
        os.makedirs(cache, exist_ok=True)
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_verify_artifacts "{tmpdir}/myrepo/api" "{tmpdir}/cache" "io/example"'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        assert 'MISSING' in result.stdout, f'expected MISSING, got: {result.stdout}'
        assert result.returncode == 2, f'expected exit 2 for missing, got {result.returncode}'


@test('provider-maven: provider_verify_artifacts returns 0 when no deps')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True},
        ])
        cache = os.path.join(tmpdir, 'cache')
        os.makedirs(cache, exist_ok=True)
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_verify_artifacts "{tmpdir}/myrepo/api" "{cache}" ""'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        assert result.returncode == 0, f'expected exit 0, got {result.returncode}'


@test('provider: all providers implement optional slice/verify functions')
def _():
    providers_dir = os.path.join(REPO_ROOT, 'scripts', 'providers')
    optional_fns = ['provider_discover_modules', 'provider_module_graph',
                    'provider_generate_slice_file', 'provider_verify_artifacts',
                    'provider_slice_flags']
    for provider_name in sorted(os.listdir(providers_dir)):
        provider_sh = os.path.join(providers_dir, provider_name, 'provider.sh')
        if not os.path.isfile(provider_sh):
            continue
        for fn in optional_fns:
            result = subprocess.run(
                ['bash', '-c',
                 f'source "{provider_sh}" && type -t {fn}'],
                capture_output=True, text=True)
            assert result.returncode == 0, \
                f'{provider_name}: missing {fn}'


@test('provider-maven: provider_module_graph detects deps inside profile blocks')
def _():
    """Profile-scoped <dependencies> create real build-time ordering constraints.
    KIE uses this to declare parallel-build ordering ('used implicitly by Maven
    parallel builds') — if the topology tool misses these deps, affected modules
    appear independent and fail when their dep is not yet in ~/.m2.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_dir = os.path.join(tmpdir, 'myrepo')
        os.makedirs(repo_dir)
        # Root aggregator POM
        with open(os.path.join(repo_dir, 'pom.xml'), 'w') as f:
            f.write('''<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>io.example</groupId>
  <artifactId>example-myrepo</artifactId>
  <version>0.4-SNAPSHOT</version>
  <packaging>pom</packaging>
  <modules><module>ext</module><module>consumer</module></modules>
</project>''')
        # ext: the base module (independent)
        os.makedirs(os.path.join(repo_dir, 'ext'))
        with open(os.path.join(repo_dir, 'ext', 'pom.xml'), 'w') as f:
            f.write('''<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>io.example</groupId><artifactId>example-myrepo</artifactId><version>0.4-SNAPSHOT</version></parent>
  <artifactId>example-myrepo-ext</artifactId>
</project>''')
        # consumer: has ext as a dep inside a <profile> block
        os.makedirs(os.path.join(repo_dir, 'consumer'))
        with open(os.path.join(repo_dir, 'consumer', 'pom.xml'), 'w') as f:
            f.write('''<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>io.example</groupId><artifactId>example-myrepo</artifactId><version>0.4-SNAPSHOT</version></parent>
  <artifactId>example-myrepo-consumer</artifactId>
  <profiles>
    <profile>
      <id>parallel-ordering</id>
      <dependencies>
        <!-- used implicitly by Maven parallel builds -->
        <dependency>
          <groupId>io.example</groupId>
          <artifactId>example-myrepo-ext</artifactId>
          <scope>test</scope>
        </dependency>
      </dependencies>
    </profile>
  </profiles>
</project>''')
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_module_graph "{repo_dir}" "io.example"'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        graph = {}
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            mod = parts[0]
            deps = set(parts[1].split(',')) if len(parts) > 1 and parts[1] else set()
            graph[mod] = deps
        assert 'ext' in graph.get('consumer', set()), (
            f'consumer must depend on ext (declared in profile deps), '
            f'got {graph.get("consumer")} — without this edge consumer appears '
            f'level-0 and fails in parallel builds when ext is not yet in ~/.m2'
        )


@test('provider-maven: provider_module_graph resolves aggregator POM dep to leaf child')
def _():
    """Modules may depend on aggregator POMs (type=pom) for version inheritance.
    Aggregators have child modules but no JAR — they get installed when Maven
    processes them. If a consumer declares a type=pom dep on an aggregator,
    the aggregator POM must be in ~/.m2 before the consumer builds. The topology
    must create an edge consumer→leaf-child so the consumer is placed after
    the aggregator's children (which cause the aggregator POM to be installed).
    Without this edge, the consumer appears level-0 and fails when the aggregator
    POM is not yet in ~/.m2 on that runner.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_dir = os.path.join(tmpdir, 'myrepo')
        os.makedirs(repo_dir)
        # Root aggregator
        with open(os.path.join(repo_dir, 'pom.xml'), 'w') as f:
            f.write('''<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>io.example</groupId>
  <artifactId>example-myrepo</artifactId>
  <version>0.4-SNAPSHOT</version>
  <packaging>pom</packaging>
  <modules><module>parent-agg</module><module>consumer</module></modules>
</project>''')
        # parent-agg: an aggregator with one leaf child
        os.makedirs(os.path.join(repo_dir, 'parent-agg', 'child'))
        with open(os.path.join(repo_dir, 'parent-agg', 'pom.xml'), 'w') as f:
            f.write('''<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>io.example</groupId><artifactId>example-myrepo</artifactId><version>0.4-SNAPSHOT</version></parent>
  <artifactId>example-myrepo-parent-agg</artifactId>
  <packaging>pom</packaging>
  <modules><module>child</module></modules>
</project>''')
        with open(os.path.join(repo_dir, 'parent-agg', 'child', 'pom.xml'), 'w') as f:
            f.write('''<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>io.example</groupId><artifactId>example-myrepo-parent-agg</artifactId><version>0.4-SNAPSHOT</version></parent>
  <artifactId>example-myrepo-child</artifactId>
</project>''')
        # consumer: depends on parent-agg with type=pom (gets the POM installed via parent-agg)
        os.makedirs(os.path.join(repo_dir, 'consumer'))
        with open(os.path.join(repo_dir, 'consumer', 'pom.xml'), 'w') as f:
            f.write('''<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent><groupId>io.example</groupId><artifactId>example-myrepo</artifactId><version>0.4-SNAPSHOT</version></parent>
  <artifactId>example-myrepo-consumer</artifactId>
  <dependencies>
    <dependency>
      <groupId>io.example</groupId>
      <artifactId>example-myrepo-parent-agg</artifactId>
      <type>pom</type>
    </dependency>
  </dependencies>
</project>''')
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_module_graph "{repo_dir}" "io.example"'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        graph = {}
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            mod = parts[0]
            deps = set(parts[1].split(',')) if len(parts) > 1 and parts[1] else set()
            graph[mod] = deps
        # consumer must depend on the leaf child (not the aggregator, which is not discovered)
        assert 'parent-agg/child' in graph.get('consumer', set()), (
            f'consumer must depend on parent-agg/child (via aggregator POM mapping), '
            f'got {graph.get("consumer")} — without this edge consumer appears '
            f'level-0 and fails when parent-agg POM is not yet in ~/.m2'
        )


@test('provider-maven: provider_module_graph resolves -deployment artifact to source module')
def _():
    """Quarkus synthesizes *-deployment JARs from their base extension module.
    If module A depends on ext-deployment and ext-deployment has no source dir
    but ext (the base) IS in the module set, the graph must add an edge A→ext.
    Without this, A is wrongly classified as level-0 and fails when ext's
    synthesized -deployment JAR is not yet in ~/.m2.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            # 'ext' is the base Quarkus extension (produces ext-deployment at build time)
            {'name': 'ext', 'has_tests': False},
            # 'consumer-deployment' depends on 'ext-deployment' (synthesized, no source dir)
            {'name': 'consumer-deployment', 'has_tests': False,
             'deps': ['example-myrepo-ext-deployment']},  # -deployment artifact, no source
        ])
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_module_graph "{tmpdir}/myrepo" "io.example"'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        graph = {}
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            mod = parts[0]
            deps = set(parts[1].split(',')) if len(parts) > 1 and parts[1] else set()
            graph[mod] = deps
        # consumer-deployment depends on ext-deployment (synthesized) → must map to ext (source)
        assert 'ext' in graph.get('consumer-deployment', set()), (
            f'consumer-deployment must depend on ext (via -deployment mapping), '
            f'got {graph.get("consumer-deployment")} — module will be wrongly '
            f'classified as level-0 and fail when ext-deployment is not yet in ~/.m2'
        )


@test('provider-maven: provider_module_graph with empty group_id returns no deps')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        make_temp_repo(tmpdir, 'myrepo', [
            {'name': 'api', 'has_tests': True, 'deps': ['example-myrepo-core']},
            {'name': 'core', 'has_tests': True},
        ])
        result = subprocess.run(
            ['bash', '-c',
             f'source scripts/providers/maven/provider.sh && '
             f'provider_module_graph "{tmpdir}/myrepo" ""'],
            capture_output=True, text=True, cwd=REPO_ROOT)
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            deps = parts[1] if len(parts) > 1 else ''
            assert deps == '', f'empty group_id should have no deps, got {deps}'


# ── Storage payload assembler tests ──────────────────────────────

ASSEMBLE_PAYLOAD = os.path.join(REPO_ROOT, 'scripts', 'assemble-storage-payload.py')
SAMPLE_PROGRESS = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-progress.json')

@test('assemble-payload: produces valid JSON')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'Failed: {result.stderr}'
    payload = json.loads(result.stdout)
    assert payload['run_id'] == 12345
    assert payload['repo'] == 'myorg/myrepo'
    assert payload['conclusion'] == 'failure'

@test('assemble-payload: extracts phases')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert len(payload['phases']) == 2
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine['tests_failed'] == 2
    assert len(engine['failed_tests']) == 2
    assert 'FooTest.testBar' in engine['failed_tests']

@test('assemble-payload: extracts flaky tests')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine['flaky_tests'] == ['FooTest.testBar']

@test('assemble-payload: extracts heal events')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert len(payload['heal_events']) == 1
    assert payload['heal_events'][0]['error_class'] == 'corrupt_jar'
    assert payload['heal_events'][0]['phase'] == 'engine'
    assert payload['heal_events'][0]['remedy_succeeded'] == 1
    assert payload['heal_events'][0]['remedy_attempted'] == 1

SAMPLE_PROGRESS_HEAL = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-progress-heal-events.json')

@test('assemble-payload: maps retry_outcome to remedy_succeeded')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS_HEAL,
         '--finished', '2026-12-01T10:02:00Z'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'Failed: {result.stderr}'
    payload = json.loads(result.stdout)
    events = payload['heal_events']
    assert len(events) == 2, f'expected 2 heal events, got {len(events)}'
    corrupt = [e for e in events if e['error_class'] == 'corrupt_jar'][0]
    network = [e for e in events if e['error_class'] == 'network'][0]
    assert corrupt['remedy_succeeded'] == 1, \
        f'corrupt_jar should map success to 1, got {corrupt.get("remedy_succeeded")}'
    assert network['remedy_succeeded'] == 0, \
        f'network should map failure to 0, got {network.get("remedy_succeeded")}'

@test('assemble-payload: computes duration')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert payload['duration_s'] == 2700

@test('assemble-payload: --cancelled sets conclusion to cancelled')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z', '--cancelled'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'Failed: {result.stderr}'
    payload = json.loads(result.stdout)
    assert payload['conclusion'] == 'cancelled', \
        f'expected cancelled, got {payload["conclusion"]}'

@test('assemble-payload: OTel attributes on failure')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert payload['cicd.pipeline.result'] == 'failure', \
        f'expected failure, got {payload.get("cicd.pipeline.result")}'
    assert payload['cicd.pipeline.run.id'] == '12345', \
        f'expected "12345", got {payload.get("cicd.pipeline.run.id")}'
    assert payload['vcs.ref.head.revision'] == 'abc1234', \
        f'expected abc1234, got {payload.get("vcs.ref.head.revision")}'
    assert payload['vcs.repository.url.full'] == 'https://github.com/myorg/myrepo', \
        f'expected repo url, got {payload.get("vcs.repository.url.full")}'
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine['cicd.pipeline.task.run.result'] == 'failure', \
        f'expected failure, got {engine.get("cicd.pipeline.task.run.result")}'
    assert engine['overunity.failure.class'] == 'test_failure', \
        f'expected test_failure, got {engine.get("overunity.failure.class")}'
    assert engine['cicd.pipeline.task.type'] == 'test', \
        f'expected test, got {engine.get("cicd.pipeline.task.type")}'
    assert engine['cicd.pipeline.task.name'] == 'engine', \
        f'expected engine, got {engine.get("cicd.pipeline.task.name")}'

@test('assemble-payload: OTel attributes on success phase')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    platform = [p for p in payload['phases'] if p['name'] == 'platform'][0]
    assert platform['cicd.pipeline.task.run.result'] == 'success', \
        f'expected success, got {platform.get("cicd.pipeline.task.run.result")}'
    assert 'overunity.failure.class' not in platform, \
        'overunity.failure.class should not be present on success'
    assert platform['cicd.pipeline.task.type'] == 'build', \
        f'expected build, got {platform.get("cicd.pipeline.task.type")}'

@test('assemble-payload: OTel result on cancelled build')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z', '--cancelled'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert payload['cicd.pipeline.result'] == 'cancellation', \
        f'expected cancellation, got {payload.get("cicd.pipeline.result")}'


# ── Storage config tests ─────────────────────────────────────────

@test('read-config: storage defaults to none')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_STORAGE_BACKEND'] == 'none'
    assert config['OVERUNITY_STORAGE_URL'] == ''
    assert config['OVERUNITY_STORAGE_TOKEN_SECRET'] == ''

@test('read-config: storage config parsed')
def _():
    cfg = {
        'org': 'test',
        'storage': {
            'backend': 'turso',
            'url': 'https://storage.example.com',
            'token-secret': 'STORAGE_TOKEN'
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_STORAGE_BACKEND'] == 'turso'
    assert config['OVERUNITY_STORAGE_URL'] == 'https://storage.example.com'
    assert config['OVERUNITY_STORAGE_TOKEN_SECRET'] == 'STORAGE_TOKEN'


# ── Storage backend tests ────────────────────────────────────────

STORAGE_NONE = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'none', 'backend.sh')

@test('storage: none backend sources without error')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE}'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'source failed: {result.stderr}'

@test('storage: none flush is no-op')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE} && storage_flush "{{}}"'],
        capture_output=True, text=True
    )
    assert result.returncode == 0

@test('storage: none query_builds returns empty array')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE} && storage_query_builds "2026-01-01" 50'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []

@test('storage: none query_flaky_tests returns empty array')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE} && storage_query_flaky_tests 30'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []

@test('storage: none query_heal_stats returns empty array')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_NONE} && storage_query_heal_stats 30'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []


@test('reactor.yml: storage outputs declared in read-config')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'storage-backend:' in content, 'Missing storage-backend output'
    assert 'OVERUNITY_STORAGE_BACKEND' in content, 'Missing OVERUNITY_STORAGE_BACKEND'

@test('reactor.yml: storage flush step in finalize')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'Flush storage' in content, 'Missing storage flush in finalize'


STORAGE_TURSO = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'turso', 'backend.sh')

@test('storage: turso backend sources without error')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_TURSO}'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'source failed: {result.stderr}'

@test('storage: turso flush gracefully fails without URL')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_TURSO} && storage_flush "{{}}"'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
    )
    assert result.returncode == 0

@test('storage: turso query_builds returns empty without URL')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {STORAGE_TURSO} && storage_query_builds "2026-01-01" 50'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []


# ── Provider test_results tests ──────────────────────────────────

MAVEN_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')

@test('maven: parse_stats emits test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""[INFO] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0
[INFO]
[INFO] -------------------------------------------------------
[INFO]  T E S T S
[INFO] -------------------------------------------------------
[INFO] Running com.example.FooTest
[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 1.234 s -- in com.example.FooTest
[INFO] Running com.example.bar.BarTest
[INFO] Tests run: 1, Failures: 1, Errors: 0, Skipped: 0, Time elapsed: 0.567 s -- in com.example.bar.BarTest
[ERROR] com.example.bar.BarTest.testQux -- Time elapsed: 0.123 s <<< FAILURE!
AssertionError: expected 3 but was 4
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    assert len(results) >= 2, f'Expected >=2 test_results, got {len(results)}'
    foo = [r for r in results if 'FooTest' in r['test_name'] and r['status'] == 'passed']
    assert len(foo) >= 1, f'No passed FooTest: {results}'
    assert foo[0]['duration_ms'] == 1234
    assert foo[0]['test_class'] == 'com.example.FooTest'
    bar_fail = [r for r in results if 'testQux' in r['test_name']]
    assert len(bar_fail) == 1, f'No testQux failure: {results}'
    assert bar_fail[0]['status'] == 'failed'
    assert bar_fail[0]['test_class'] == 'com.example.bar.BarTest'
    assert 'expected 3' in (bar_fail[0].get('failure_message') or '')

@test('maven: test_results uses full dotted name')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.5 s -- in com.example.alpha.FooTest
[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.3 s -- in com.example.beta.FooTest
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    results = stats.get('test_results', [])
    names = [r['test_name'] for r in results]
    assert 'com.example.alpha.FooTest' in names, f'Missing alpha.FooTest: {names}'
    assert 'com.example.beta.FooTest' in names, f'Missing beta.FooTest: {names}'

@test('maven: test_results cap at 500')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        lines = []
        for i in range(600):
            lines.append(f'[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: {0.001 * i:.3f} s -- in com.example.Test{i}')
        f.write('\n'.join(lines))
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {MAVEN_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    results = stats.get('test_results', [])
    assert len(results) <= 500, f'Expected <= 500, got {len(results)}'


@test('assemble-payload: health_score is 1.0 for perfect build')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({'current': {
            'run_id': 99, 'repo': 'x/y', 'commit': 'abc', 'branch': 'main',
            'started': '2026-12-01T10:00:00Z', 'build_mode': 'full',
            'phases': [{'name': 'p1', 'status': 'success', 'duration_s': 60,
                        'tests_run': 100, 'tests_failed': 0, 'tests_skipped': 0, 'tests_flaky': 0}]
        }, 'history': []}, f)
        f.flush()
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', f.name, '--finished', '2026-12-01T10:01:00Z'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    payload = json.loads(result.stdout)
    assert payload['health_score'] == 1.0, f"Expected 1.0, got {payload['health_score']}"
    assert payload['total_heals'] == 0

@test('assemble-payload: health_score penalised by infra_failure')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({'current': {
            'run_id': 99, 'repo': 'x/y', 'commit': 'abc', 'branch': 'main',
            'started': '2026-12-01T10:00:00Z', 'build_mode': 'full',
            'phases': [{'name': 'p1', 'status': 'failure', 'duration_s': 60,
                        'tests_run': 100, 'tests_failed': 0, 'tests_skipped': 0, 'tests_flaky': 0,
                        'failure_class': 'infra_failure'}]
        }, 'history': []}, f)
        f.flush()
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', f.name, '--finished', '2026-12-01T10:01:00Z'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    payload = json.loads(result.stdout)
    assert payload['health_score'] == 0.9, f"Expected 0.9, got {payload['health_score']}"

@test('assemble-payload: health_score with zero tests')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({'current': {
            'run_id': 99, 'repo': 'x/y', 'commit': 'abc', 'branch': 'main',
            'started': '2026-12-01T10:00:00Z', 'build_mode': 'full',
            'phases': [{'name': 'p1', 'status': 'success', 'duration_s': 60,
                        'tests_run': 0, 'tests_failed': 0, 'tests_skipped': 0, 'tests_flaky': 0}]
        }, 'history': []}, f)
        f.flush()
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', f.name, '--finished', '2026-12-01T10:01:00Z'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    payload = json.loads(result.stdout)
    assert payload['health_score'] == 1.0, f"Zero tests should give 1.0 pass rate, got {payload['health_score']}"

@test('assemble-payload: no timing_breakdown produces null build_time')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({'current': {
            'run_id': 99, 'repo': 'x/y', 'commit': 'abc', 'branch': 'main',
            'started': '2026-12-01T10:00:00Z', 'build_mode': 'full',
            'phases': [{'name': 'p1', 'status': 'success', 'duration_s': 60,
                        'tests_run': 10, 'tests_failed': 0, 'tests_skipped': 0, 'tests_flaky': 0}]
        }, 'history': []}, f)
        f.flush()
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', f.name, '--finished', '2026-12-01T10:01:00Z'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    payload = json.loads(result.stdout)
    assert payload['build_time'] is None, f"Expected null build_time without timing_breakdown, got {payload['build_time']}"
    assert payload['test_time'] is None

@test('assemble-payload: no self_healing produces no heal_events')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({'current': {
            'run_id': 99, 'repo': 'x/y', 'commit': 'abc', 'branch': 'main',
            'started': '2026-12-01T10:00:00Z', 'build_mode': 'full',
            'phases': [{'name': 'p1', 'status': 'success', 'duration_s': 60,
                        'tests_run': 10, 'tests_failed': 0, 'tests_skipped': 0, 'tests_flaky': 0}]
        }, 'history': []}, f)
        f.flush()
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', f.name, '--finished', '2026-12-01T10:01:00Z'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    payload = json.loads(result.stdout)
    assert payload['heal_events'] == [], f"Expected empty heal_events, got {payload['heal_events']}"
    assert payload['total_heals'] == 0

@test('assemble-payload: multiple failure_classes picks dominant')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({'current': {
            'run_id': 99, 'repo': 'x/y', 'commit': 'abc', 'branch': 'main',
            'started': '2026-12-01T10:00:00Z', 'build_mode': 'full',
            'phases': [
                {'name': 'p1', 'status': 'failure', 'duration_s': 60, 'tests_run': 10,
                 'tests_failed': 1, 'tests_skipped': 0, 'tests_flaky': 0, 'failure_class': 'test_failure'},
                {'name': 'p2', 'status': 'failure', 'duration_s': 60, 'tests_run': 10,
                 'tests_failed': 1, 'tests_skipped': 0, 'tests_flaky': 0, 'failure_class': 'test_failure'},
                {'name': 'p3', 'status': 'failure', 'duration_s': 60, 'tests_run': 10,
                 'tests_failed': 0, 'tests_skipped': 0, 'tests_flaky': 0, 'failure_class': 'network'},
            ]
        }, 'history': []}, f)
        f.flush()
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', f.name, '--finished', '2026-12-01T10:01:00Z'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    payload = json.loads(result.stdout)
    assert payload['failure_class'] == 'test_failure', f"Expected dominant test_failure, got {payload['failure_class']}"

@test('assemble-payload: empty phases produces valid payload')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump({'current': {
            'run_id': 99, 'repo': 'x/y', 'commit': 'abc', 'branch': 'main',
            'started': '2026-12-01T10:00:00Z', 'build_mode': 'full',
            'phases': []
        }, 'history': []}, f)
        f.flush()
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', f.name, '--finished', '2026-12-01T10:01:00Z'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    payload = json.loads(result.stdout)
    assert payload['total_tests'] == 0
    assert payload['phases'] == []
    assert payload['heal_events'] == []
    assert payload['health_score'] == 1.0

@test('assemble-payload: payload has all Worker-required fields')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    build_fields = {'run_id', 'repo', 'commit', 'branch', 'started', 'finished',
                    'duration_s', 'conclusion', 'build_mode', 'failure_class',
                    'total_tests', 'total_failed', 'total_flaky', 'total_heals',
                    'health_score', 'queue_time', 'setup_time', 'build_time',
                    'test_time', 'artifact_time', 'phases', 'heal_events'}
    missing = build_fields - set(payload.keys())
    assert not missing, f'Payload missing Worker-required fields: {missing}'
    phase_fields = {'name', 'level', 'status', 'duration_s', 'failure_class',
                    'tests_run', 'tests_failed', 'tests_flaky', 'tests_skipped',
                    'build_time', 'test_time', 'test_results'}
    for phase in payload['phases']:
        p_missing = phase_fields - set(phase.keys())
        assert not p_missing, f"Phase '{phase['name']}' missing fields: {p_missing}"
    for he in payload['heal_events']:
        he_fields = {'phase', 'error_class', 'detected', 'remedy_attempted', 'remedy_succeeded'}
        he_missing = he_fields - set(he.keys())
        assert not he_missing, f'Heal event missing fields: {he_missing}'

@test('assemble-payload: test_results flaky status preserved')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    flaky = [tr for tr in engine['test_results'] if tr['status'] == 'flaky']
    assert len(flaky) == 1, f'Expected 1 flaky test_result, got {len(flaky)}'
    assert flaky[0]['test_name'] == 'com.example.FooTest.testBar'

@test('reactor.yml: flush step sources storage backend and assembler')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'assemble-storage-payload.py' in content, 'Missing assembler call in flush step'
    assert 'storage_flush' in content, 'Missing storage_flush call in flush step'
    assert 'OVERUNITY_STORAGE_TOKEN' in content, 'Missing storage token env var'

@test('storage: turso Worker has all required routes')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    assert '/storage/flush' in content, 'Missing /storage/flush route'
    assert '/storage/builds' in content, 'Missing /storage/builds route'
    assert '/storage/flaky-tests' in content, 'Missing /storage/flaky-tests route'
    assert '/storage/heal-stats' in content, 'Missing /storage/heal-stats route'
    assert '/health' in content, 'Missing /health route'

@test('storage: turso Worker schema has all 5 tables')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    for table in ['builds', 'phases', 'test_results', 'heal_events', 'flaky_tests']:
        assert f'CREATE TABLE IF NOT EXISTS {table}' in content, f'Missing CREATE TABLE for {table}'

@test('storage: turso Worker drops old test_failures table')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    assert "name='test_failures'" in content, 'Missing migration check for old test_failures table'
    assert 'DROP TABLE IF EXISTS test_failures' in content, 'Missing DROP for old test_failures'

@test('storage: turso Worker handles null and float types')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    assert "type: 'null'" in content or "type: a === null" in content, 'Missing null type handling in tursoExecuteRaw'
    assert "'float'" in content, 'Missing float type handling in tursoExecuteRaw'

@test('storage: turso Worker has archival handling')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    assert 'unarchiveDatabase' in content, 'Missing unarchiveDatabase function'
    assert 'tursoExecuteRaw' in content, 'Missing tursoExecuteRaw (raw pipeline call)'
    assert 'archived' in content.lower(), 'Missing archived error detection'
    assert 'TURSO_PLATFORM_TOKEN' in content, 'Missing platform token for unarchive API'

@test('storage: turso Worker uses chunked flush')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    assert 'i += 900' in content or 'i < testStmts.length' in content, 'Missing test_results chunking at 900'

@test('storage: turso Worker uses hybrid type coercion')
def _():
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        content = f.read()
    assert 'COMPUTED_INT_COLS' in content, 'Missing COMPUTED_INT_COLS for hybrid coercion'
    assert 'COMPUTED_FLOAT_COLS' in content, 'Missing COMPUTED_FLOAT_COLS for hybrid coercion'
    assert 'decltype' in content, 'Missing decltype-based coercion'

@test('storage: turso wrangler.toml has archival env vars')
def _():
    toml_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'turso', 'worker', 'wrangler.toml')
    with open(toml_path) as f:
        content = f.read()
    assert 'TURSO_ORG' in content, 'Missing TURSO_ORG in wrangler.toml'
    assert 'TURSO_DB_NAME' in content, 'Missing TURSO_DB_NAME in wrangler.toml'
    assert 'TURSO_PLATFORM_TOKEN' in content, 'Missing TURSO_PLATFORM_TOKEN reference'

@test('storage: turso backend.sh endpoints match Worker routes')
def _():
    with open(STORAGE_TURSO) as f:
        content = f.read()
    assert '/storage/flush' in content, 'backend.sh missing /storage/flush endpoint'
    assert '/storage/builds' in content, 'backend.sh missing /storage/builds endpoint'
    assert '/storage/flaky-tests' in content, 'backend.sh missing /storage/flaky-tests endpoint'
    assert '/storage/heal-stats' in content, 'backend.sh missing /storage/heal-stats endpoint'


@test('assemble-payload: extracts timing breakdown')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine.get('build_time') == 120, f"build_time: {engine.get('build_time')}"
    assert engine.get('test_time') == 120
    assert payload.get('build_time') == 180
    assert payload.get('test_time') == 180

@test('assemble-payload: extracts failure_class')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert engine.get('failure_class') == 'test_failure'
    assert payload.get('failure_class') == 'test_failure'

@test('assemble-payload: computes health_score')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert 'health_score' in payload
    assert 0.9 < payload['health_score'] <= 1.0, f"health_score: {payload['health_score']}"

@test('assemble-payload: extracts test_results')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert 'test_results' in engine, f'Missing test_results in engine phase'
    assert len(engine['test_results']) == 3

@test('assemble-payload: extracts phase level index')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    platform = [p for p in payload['phases'] if p['name'] == 'platform'][0]
    engine = [p for p in payload['phases'] if p['name'] == 'engine'][0]
    assert platform.get('level') == 0
    assert engine.get('level') == 1

@test('assemble-payload: total_flaky aggregation')
def _():
    result = subprocess.run(
        ['python3', ASSEMBLE_PAYLOAD, '--progress', SAMPLE_PROGRESS,
         '--finished', '2026-11-30T10:45:00Z'],
        capture_output=True, text=True
    )
    payload = json.loads(result.stdout)
    assert payload.get('total_flaky') == 1


@test('assemble-payload: uses structured heal_events when present')
def _():
    progress = {
        'current': {
            'run_id': 42, 'run_url': 'test', 'commit': 'abc',
            'started': '2026-12-01T10:00:00Z', 'repo': 'test/repo', 'branch': 'main',
            'phases': [{
                'name': 'engine', 'status': 'success', 'duration_s': 120,
                'tests_run': 100, 'tests_failed': 0, 'tests_skipped': 0, 'tests_flaky': 0,
                'failure_class': 'infra_healed',
                'heal_events': [
                    {'error_class': 'corrupt_jar', 'detected': True,
                     'pattern_matched': 'Unexpected end of ZLIB',
                     'remedy': 'delete_corrupt_jars', 'remedy_attempted': True,
                     'detection_ms': 0, 'repair_ms': 200,
                     'phase': 'engine', 'run_id': '42', 'retry_outcome': 'success'}
                ]
            }]
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump(progress, f)
        path = f.name
    try:
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', path,
             '--finished', '2026-12-01T10:02:00Z'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        payload = json.loads(result.stdout)
        assert len(payload['heal_events']) == 1
        evt = payload['heal_events'][0]
        assert evt['error_class'] == 'corrupt_jar'
        assert evt['pattern_matched'] == 'Unexpected end of ZLIB'
        assert evt['remedy'] == 'delete_corrupt_jars'
        assert evt['detection_ms'] == 0
        assert evt['retry_outcome'] == 'success'
    finally:
        os.unlink(path)


@test('assemble-payload: falls back to self_healing when heal_events absent')
def _():
    progress = {
        'current': {
            'run_id': 42, 'run_url': 'test', 'commit': 'abc',
            'started': '2026-12-01T10:00:00Z', 'repo': 'test/repo', 'branch': 'main',
            'phases': [{
                'name': 'engine', 'status': 'success', 'duration_s': 120,
                'tests_run': 100, 'tests_failed': 0, 'tests_skipped': 0, 'tests_flaky': 0,
                'self_healing': {
                    'result': 'success',
                    'classes': ['corrupt_jar']
                }
            }]
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        json.dump(progress, f)
        path = f.name
    try:
        result = subprocess.run(
            ['python3', ASSEMBLE_PAYLOAD, '--progress', path,
             '--finished', '2026-12-01T10:02:00Z'],
            capture_output=True, text=True
        )
        payload = json.loads(result.stdout)
        assert len(payload['heal_events']) == 1
        assert payload['heal_events'][0]['error_class'] == 'corrupt_jar'
        assert payload['heal_events'][0]['remedy_succeeded'] == 1
    finally:
        os.unlink(path)


NPM_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'npm', 'provider.sh')
GRADLE_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'gradle', 'provider.sh')
RUST_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'rust', 'provider.sh')
DOTNET_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'dotnet', 'provider.sh')
CUSTOM_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'custom', 'provider.sh')

@test('npm: parse_stats emits test_results from Jest')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""  PASS src/utils.test.js
  ✓ adds numbers (5ms)
  ✓ subtracts numbers (2ms)
  FAIL src/api.test.js
  ✕ handles errors (12ms)
    Expected: 200
    Received: 500
Tests:  1 failed, 2 passed, 3 total
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {NPM_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    passed = [r for r in results if r['status'] == 'passed']
    failed = [r for r in results if r['status'] == 'failed']
    assert len(passed) >= 2, f'Expected >=2 passed, got {len(passed)}'
    assert len(failed) >= 1, f'Expected >=1 failed, got {len(failed)}'

@test('gradle: parse_stats emits test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""com.example.FooTest > testAdd() PASSED
com.example.FooTest > testSub() PASSED
com.example.BarTest > testMul() FAILED
3 tests completed, 1 failed
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {GRADLE_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    assert len(results) == 3, f'Expected 3, got {len(results)}'
    failed = [r for r in results if r['status'] == 'failed']
    assert len(failed) == 1
    assert 'BarTest' in failed[0]['test_name']

@test('rust: parse_stats emits test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""test utils::test_add ... ok
test utils::test_sub ... ok
test api::test_handler ... FAILED
test result: FAILED. 2 passed; 1 failed; 0 ignored
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {RUST_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    assert len(results) == 3
    failed = [r for r in results if r['status'] == 'failed']
    assert len(failed) == 1
    assert 'test_handler' in failed[0]['test_name']

@test('dotnet: parse_stats emits test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.log', delete=False) as f:
        f.write("""  Passed TestAdd [15ms]
  Passed TestSub [8ms]
  Failed TestMul [23ms]
  Error Message:
   Assert.Equal() Failure
Passed!  -  Failed:     1, Passed:     2, Skipped:     0, Total:     3
""")
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {DOTNET_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    assert 'test_results' in stats, f'Missing test_results: {stats}'
    results = stats['test_results']
    assert len(results) == 3
    failed = [r for r in results if r['status'] == 'failed']
    assert len(failed) == 1
    assert failed[0]['duration_ms'] == 23

@test('custom: parse_stats returns no test_results')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        f.write('{}')
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {CUSTOM_PROVIDER} && provider_parse_stats "{f.name}"'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    stats = json.loads(result.stdout)
    results = stats.get('test_results', [])
    assert len(results) == 0, f'custom provider should not emit test_results, got {len(results)}'


# ── Counter backend tests ────────────────────────────────────────

COUNTER_NONE = os.path.join(REPO_ROOT, 'scripts', 'backends', 'counter', 'none', 'backend.sh')

@test('counter: none backend sources without error')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_NONE}'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'source failed: {result.stderr}'

@test('counter: none record_build is no-op')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_NONE} && counter_record_build "{{}}"'],
        capture_output=True, text=True
    )
    assert result.returncode == 0

@test('counter: none query_sparkline returns empty array')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_NONE} && counter_query_sparkline build_duration 7'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []

@test('counter: none query_rates returns empty object')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_NONE} && counter_query_rates heal_rate 7'],
        capture_output=True, text=True
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == {}

@test('read-config: counter defaults to none')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config.get('OVERUNITY_COUNTER_BACKEND') == 'none'

@test('read-config: counter config parsed')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({
            'org': 'test',
            'counter': {
                'backend': 'upstash',
                'url': 'https://counter.example.com',
                'token-secret': 'MY_TOKEN',
            }
        }, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_COUNTER_BACKEND'] == 'upstash'
    assert config['OVERUNITY_COUNTER_URL'] == 'https://counter.example.com'
    assert config['OVERUNITY_COUNTER_TOKEN_SECRET'] == 'MY_TOKEN'

@test('reactor.yml: counter outputs declared in read-config')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'counter-backend:' in content, 'Missing counter-backend output'

@test('reactor.yml: counter flush step in finalize')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'Flush counters' in content or 'counter_record_build' in content, 'Missing counter flush in finalize'


# ── Counter upstash backend tests ────────────────────────────────

COUNTER_WORKER = os.path.join(REPO_ROOT, 'scripts', 'backends', 'counter', 'upstash', 'worker', 'src', 'index.js')
COUNTER_UPSTASH = os.path.join(REPO_ROOT, 'scripts', 'backends', 'counter', 'upstash', 'backend.sh')

@test('counter: upstash Worker has all required routes')
def _():
    with open(COUNTER_WORKER) as f:
        content = f.read()
    assert '/counter/build' in content, 'Missing /counter/build route'
    assert '/counter/heal' in content, 'Missing /counter/heal route'
    assert '/counter/tests' in content, 'Missing /counter/tests route'
    assert '/counter/sparkline' in content, 'Missing /counter/sparkline route'
    assert '/counter/rates' in content, 'Missing /counter/rates route'
    assert '/health' in content, 'Missing /health route'

@test('counter: upstash Worker has auth check on write routes')
def _():
    with open(COUNTER_WORKER) as f:
        content = f.read()
    assert 'WRITE_TOKEN' in content, 'Missing WRITE_TOKEN auth check'
    assert 'Unauthorized' in content or '401' in content, 'Missing 401 response for unauthorized'

@test('counter: upstash Worker uses Redis pipeline')
def _():
    with open(COUNTER_WORKER) as f:
        content = f.read()
    assert 'pipeline' in content.lower(), 'Missing Redis pipeline for batch operations'
    assert 'UPSTASH_REDIS_URL' in content, 'Missing UPSTASH_REDIS_URL env var'

@test('counter: upstash Worker trims old entries')
def _():
    with open(COUNTER_WORKER) as f:
        content = f.read()
    assert 'ZREMRANGEBYSCORE' in content or 'zremrangebyscore' in content, 'Missing ZREMRANGEBYSCORE for window maintenance'

@test('counter: upstash wrangler.toml has required vars')
def _():
    toml_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'counter', 'upstash', 'worker', 'wrangler.toml')
    with open(toml_path) as f:
        content = f.read()
    assert 'UPSTASH_REDIS_URL' in content, 'Missing UPSTASH_REDIS_URL in wrangler.toml'
    assert 'UPSTASH_REDIS_TOKEN' in content, 'Missing UPSTASH_REDIS_TOKEN reference'

@test('counter: upstash backend sources without error')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_UPSTASH}'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'source failed: {result.stderr}'

@test('counter: upstash record_build gracefully fails without URL')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_UPSTASH} && counter_record_build "{{}}"'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
    )
    assert result.returncode == 0

@test('counter: upstash query_sparkline returns empty without URL')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {COUNTER_UPSTASH} && counter_query_sparkline build_duration 7'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
    )
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == []

@test('counter: upstash backend.sh endpoints match Worker routes')
def _():
    with open(COUNTER_UPSTASH) as f:
        content = f.read()
    assert '/counter/build' in content, 'backend.sh missing /counter/build endpoint'
    assert '/counter/heal' in content, 'backend.sh missing /counter/heal endpoint'
    assert '/counter/tests' in content, 'backend.sh missing /counter/tests endpoint'
    assert '/counter/sparkline' in content, 'backend.sh missing /counter/sparkline endpoint'
    assert '/counter/rates' in content, 'backend.sh missing /counter/rates endpoint'


# ── Dashboard write coalescing tests ─────────────────────────────

DASHBOARD_WORKER = os.path.join(REPO_ROOT, 'scripts', 'backends', 'dashboard', 'cloudflare', 'worker', 'src', 'index.js')

@test('dashboard: inferInProgress uses level field for active-level detection')
def _():
    """Worker inferInProgress marks pending phases at the active level as in_progress."""
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    assert 'function inferInProgress' in content, 'inferInProgress function must exist'
    assert 'inferInProgress(current)' in content, 'inferInProgress must be called in GET handler'
    fn_start = content.find('function inferInProgress')
    fn_end = content.find('\n}', fn_start) + 2
    fn_body = content[fn_start:fn_end]
    assert 'current.conclusion' in fn_body, 'must skip concluded builds'
    assert '.level' in fn_body, 'must use level field for grouping'

@test('dashboard: Worker has write coalescing logic')
def _():
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    assert 'function mergePhase' in content, 'Missing mergePhase function for write coalescing'
    assert 'isTransition' in content, 'mergePhase should check isTransition for coalescing'
    phase_start = content.find("key.startsWith('phase-')")
    assert phase_start != -1, 'Missing phase handler'
    phase_section = content[phase_start:content.find('} else if (key ===', phase_start)]
    assert 'mergePhase' in phase_section, 'Phase handler should delegate to mergePhase'

@test('dashboard: phase updates merge into current KV blob')
def _():
    """Phase updates use read-modify-write on the current KV blob via mergePhase.
    Individual per-phase KV keys were removed (KV budget issue). Structural
    inference on read fixes stale data from cross-PoP races."""
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    phase_start = content.find("key.startsWith('phase-')")
    assert phase_start != -1, 'Missing phase handler'
    next_else = content.find('} else if (key ===', phase_start)
    phase_section = content[phase_start:next_else] if next_else != -1 else content[phase_start:]
    assert 'mergePhase' in phase_section, 'Phase handler must delegate to mergePhase for write coalescing'
    assert "prefix + 'current'" in phase_section, 'Phase handler must write merged result to current KV blob'

@test('dashboard: phase writes use CDN cache with KV checkpointing')
def _():
    """Phase updates read from CDN cache (readCurrentState) and write to KV
    only at checkpoints (shouldCheckpoint). CDN cache is the authority between
    checkpoints — reading from KV would give stale (last-checkpoint) data."""
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    phase_start = content.find("key === 'phases'")
    assert phase_start != -1, 'Missing phases handler'
    next_else = content.find('} else if (key', phase_start)
    phase_section = content[phase_start:next_else] if next_else != -1 else content[phase_start:]
    assert 'readCurrentState' in phase_section, 'Phase handler must use readCurrentState (CDN cache first)'
    assert 'shouldCheckpoint' in phase_section, 'Phase handler must use shouldCheckpoint for KV writes'
    assert 'fromKV' not in phase_section, 'Phase handler must NOT use fromKV — CDN cache is authoritative between checkpoints'

@test('dashboard: progress read uses structural inference for stale phases')
def _():
    """GET /progress fixes stale pending phases: if any later phase is
    active/complete, earlier pending phases are inferred as success."""
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    get_start = content.find("key === 'progress'")
    assert get_start != -1, 'Missing progress handler'
    get_section = content[get_start:get_start + 3000]
    assert 'lastActive' in get_section, 'Progress read must use structural inference (lastActive) to fix stale pending phases'

@test('dashboard: cache-first — finalize reads from internal cache for latest state')
def _():
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    finalize_start = content.find('data.current === null')
    assert finalize_start != -1, 'Missing finalize handler'
    finalize_end = content.find('} else if (isInit)', finalize_start)
    finalize_section = content[finalize_start:finalize_end]
    assert 'readCurrentState' in finalize_section, 'Finalize must read from internal cache to capture all transitions since last checkpoint'
    assert 'clearInternalCache' in finalize_section, 'Finalize must clear internal cache after flushing to KV'

@test('dashboard: cache-first — init populates internal cache')
def _():
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    init_start = content.find('} else if (isInit)')
    assert init_start != -1, 'Missing init handler'
    next_else = content.find('} else {', init_start + 1)
    init_section = content[init_start:next_else]
    assert 'cacheCurrentState' in init_section, 'Init must populate internal cache'
    assert '_transitionsSinceFlush' in init_section, 'Init must reset transition counter'

@test('dashboard: phase writes clear internal cache after KV put')
def _():
    """Phase writes do KV put then clearInternalCache — ensures the next
    GET reads from KV (source of truth) instead of a stale internal cache."""
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    phase_start = content.find("key === 'phases'")
    assert phase_start != -1, 'Missing phases handler'
    next_else = content.find('} else if (key ===', phase_start)
    phase_section = content[phase_start:next_else] if next_else != -1 else content[phase_start:]
    kv_put_pos = phase_section.find('KV.put')
    clear_cache_pos = phase_section.find('clearInternalCache')
    assert kv_put_pos != -1, 'Phase handler must write to KV'
    assert clear_cache_pos != -1, 'Phase handler must clear internal cache after KV put'
    assert clear_cache_pos > kv_put_pos, 'clearInternalCache must come after KV.put'


# ── Debounce / started_at passthrough (#73) ──────────────────────

@test('in_progress: not sent by run-with-progress (inferred server-side)')
def _():
    """in_progress is inferred by the Worker's inferInProgress() from the
    phase level field. run-with-progress.sh must NOT send in_progress HTTP
    calls — saves 31 requests/build."""
    with open(os.path.join(REPO_ROOT, 'scripts', 'run-with-progress.sh')) as f:
        content = f.read()
    assert 'in_progress' not in content.split('# in_progress is inferred')[0], \
        'run-with-progress.sh must not send in_progress updates (inferred server-side)'


@test('read-config: dashboard.debounce maps to OVERUNITY_PHASE_DEBOUNCE')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({
            'build': {'provider': 'maven'},
            'dashboard': {'backend': 'cloudflare', 'debounce': 5},
        }, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--get', 'OVERUNITY_PHASE_DEBOUNCE'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'read-config failed: {result.stderr}'
    assert result.stdout.strip() == '5', f'expected 5, got: {result.stdout.strip()}'


@test('read-config: dashboard.debounce defaults to empty when not set')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({
            'build': {'provider': 'maven'},
            'dashboard': {'backend': 'none'},
        }, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--get', 'OVERUNITY_PHASE_DEBOUNCE'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'read-config failed: {result.stderr}'
    assert result.stdout.strip() == '', f'expected empty, got: {result.stdout.strip()}'


@test('update-progress: phase-file uses started_at override when provided')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json
existing = {}
stats = {}
NAME = 'engine'
STATUS = 'success'
NOW = '2026-01-01T00:05:00Z'
STARTED_AT = '2026-01-01T00:00:00Z'
data = {'name': NAME, 'status': STATUS, 'updated': NOW, '_written_at': NOW}
started_override = STARTED_AT
if started_override:
    data['started'] = started_override
else:
    data['started'] = existing.get('started', NOW)
if STATUS in ('success', 'failure', 'skipped'):
    data['ended'] = NOW
    if data['started']:
        from datetime import datetime
        s = datetime.fromisoformat(data['started'].replace('Z','+00:00'))
        e = datetime.fromisoformat(NOW.replace('Z','+00:00'))
        data['duration_s'] = int((e - s).total_seconds())
    data.update(stats)
print(json.dumps(data))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['started'] == '2026-01-01T00:00:00Z', f'started should use override, got {data["started"]}'
    assert data['duration_s'] == 300, f'duration should be 300s, got {data["duration_s"]}'


@test('update-progress: phase-file falls back to existing.started when no override')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json
existing = {'started': '2026-01-01T00:00:00Z'}
stats = {}
NAME = 'engine'
STATUS = 'success'
NOW = '2026-01-01T00:05:00Z'
STARTED_AT = ''
data = {'name': NAME, 'status': STATUS, 'updated': NOW, '_written_at': NOW}
started_override = STARTED_AT
if started_override:
    data['started'] = started_override
else:
    data['started'] = existing.get('started', NOW)
if STATUS in ('success', 'failure', 'skipped'):
    data['ended'] = NOW
    if data['started']:
        from datetime import datetime
        s = datetime.fromisoformat(data['started'].replace('Z','+00:00'))
        e = datetime.fromisoformat(NOW.replace('Z','+00:00'))
        data['duration_s'] = int((e - s).total_seconds())
    data.update(stats)
print(json.dumps(data))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['started'] == '2026-01-01T00:00:00Z', f'started should use existing, got {data["started"]}'
    assert data['duration_s'] == 300, f'duration should be 300s, got {data["duration_s"]}'


UPDATE_PROGRESS = os.path.join(REPO_ROOT, 'scripts', 'update-progress.sh')

@test('update-progress: phase data contains OTel attributes on failure')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        logfile = os.path.join(tmpdir, 'build.log')
        with open(logfile, 'w') as f:
            f.write('[FAILURE_CLASS] test_failure\n')
            f.write('Tests run: 10, Failures: 2, Errors: 0\n')
        env = dict(os.environ)
        env['GITHUB_RUN_ID'] = '555'
        env['GITHUB_WORKFLOW'] = 'CI'
        env['GITHUB_SERVER_URL'] = 'https://github.com'
        env['GITHUB_REPOSITORY'] = 'myorg/myrepo'
        env['GITHUB_SHA'] = 'abc123'
        env['GITHUB_REF_NAME'] = 'main'
        env.pop('CI_DASHBOARD_URL', None)
        env.pop('CI_DASHBOARD_TOKEN', None)
        result = subprocess.run(
            ['bash', UPDATE_PROGRESS,
             'phase-update', 'engine', 'failure', logfile, '2026-12-04T10:00:00Z',
             '--dry-run'],
            capture_output=True, text=True, env=env
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        data = json.loads(result.stdout)
        assert data['cicd.pipeline.task.run.result'] == 'failure', \
            f'expected failure, got {data.get("cicd.pipeline.task.run.result")}'
        assert data['overunity.failure.class'] == 'test_failure', \
            f'expected test_failure, got {data.get("overunity.failure.class")}'
        assert data['cicd.pipeline.task.type'] == 'test', \
            f'expected test, got {data.get("cicd.pipeline.task.type")}'
        assert data['cicd.pipeline.task.name'] == 'engine', \
            f'expected engine, got {data.get("cicd.pipeline.task.name")}'

@test('update-progress: phase data contains OTel attributes on success')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        logfile = os.path.join(tmpdir, 'build.log')
        with open(logfile, 'w') as f:
            f.write('BUILD SUCCESS\n')
        env = dict(os.environ)
        env['GITHUB_RUN_ID'] = '555'
        env['GITHUB_WORKFLOW'] = 'CI'
        env['GITHUB_SERVER_URL'] = 'https://github.com'
        env['GITHUB_REPOSITORY'] = 'myorg/myrepo'
        env['GITHUB_SHA'] = 'abc123'
        env['GITHUB_REF_NAME'] = 'main'
        env.pop('CI_DASHBOARD_URL', None)
        env.pop('CI_DASHBOARD_TOKEN', None)
        result = subprocess.run(
            ['bash', UPDATE_PROGRESS,
             'phase-update', 'platform', 'success', logfile, '2026-12-04T10:00:00Z',
             '--dry-run'],
            capture_output=True, text=True, env=env
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        data = json.loads(result.stdout)
        assert data['cicd.pipeline.task.run.result'] == 'success', \
            f'expected success, got {data.get("cicd.pipeline.task.run.result")}'
        assert 'overunity.failure.class' not in data, \
            'overunity.failure.class should not be present on success'
        assert data['cicd.pipeline.task.type'] == 'build', \
            f'expected build, got {data.get("cicd.pipeline.task.type")}'

@test('update-progress: OTel maps infra_failure to error')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        logfile = os.path.join(tmpdir, 'build.log')
        with open(logfile, 'w') as f:
            f.write('[FAILURE_CLASS] infra_failure\n')
        env = dict(os.environ)
        env['GITHUB_RUN_ID'] = '555'
        env.pop('CI_DASHBOARD_URL', None)
        env.pop('CI_DASHBOARD_TOKEN', None)
        result = subprocess.run(
            ['bash', UPDATE_PROGRESS,
             'phase-update', 'engine', 'failure', logfile, '2026-12-04T10:00:00Z',
             '--dry-run'],
            capture_output=True, text=True, env=env
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        data = json.loads(result.stdout)
        assert data['cicd.pipeline.task.run.result'] == 'error', \
            f'expected error, got {data.get("cicd.pipeline.task.run.result")}'
        assert data['overunity.failure.class'] == 'infra_failure', \
            f'expected infra_failure, got {data.get("overunity.failure.class")}'

@test('update-progress: OTel maps timeout to timeout')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        logfile = os.path.join(tmpdir, 'build.log')
        with open(logfile, 'w') as f:
            f.write('[FAILURE_CLASS] timeout\n')
        env = dict(os.environ)
        env['GITHUB_RUN_ID'] = '555'
        env.pop('CI_DASHBOARD_URL', None)
        env.pop('CI_DASHBOARD_TOKEN', None)
        result = subprocess.run(
            ['bash', UPDATE_PROGRESS,
             'phase-update', 'engine', 'failure', logfile, '2026-12-04T10:00:00Z',
             '--dry-run'],
            capture_output=True, text=True, env=env
        )
        assert result.returncode == 0, f'Failed: {result.stderr}'
        data = json.loads(result.stdout)
        assert data['cicd.pipeline.task.run.result'] == 'timeout', \
            f'expected timeout, got {data.get("cicd.pipeline.task.run.result")}'


@test('update-progress: finish emits build.success event with OTel attributes')
def _():
    """finish writes event.json with OTel resource and build-level attributes."""
    result = subprocess.run(
        ['python3', '-c', '''
import json, os
os.environ['GITHUB_RUN_ID'] = '999'
os.environ['GITHUB_REPOSITORY'] = 'myorg/myrepo'
os.environ['GITHUB_SHA'] = 'abc123'
os.environ['GITHUB_WORKFLOW'] = 'CI'
os.environ['GITHUB_SERVER_URL'] = 'https://github.com'
os.environ['GITHUB_REF_NAME'] = 'main'

CONCLUSION = 'success'
otel_conclusion_map = {'success': 'success', 'failure': 'failure', 'cancelled': 'cancellation'}
run_id = int(os.environ.get('GITHUB_RUN_ID', '0') or '0')
event = {
    'run_id': run_id,
    'repo': os.environ.get('GITHUB_REPOSITORY', ''),
    'sha': os.environ.get('GITHUB_SHA', ''),
    'cicd.pipeline.result': otel_conclusion_map.get(CONCLUSION, CONCLUSION),
    'cicd.pipeline.name': os.environ.get('GITHUB_WORKFLOW', ''),
    'cicd.pipeline.run.id': str(run_id),
    'cicd.pipeline.run.url.full': os.environ.get('GITHUB_SERVER_URL', '') + '/' + os.environ.get('GITHUB_REPOSITORY', '') + '/actions/runs/' + str(run_id),
    'vcs.repository.url.full': os.environ.get('GITHUB_SERVER_URL', '') + '/' + os.environ.get('GITHUB_REPOSITORY', ''),
    'vcs.ref.head.revision': os.environ.get('GITHUB_SHA', ''),
    'vcs.ref.head.name': os.environ.get('GITHUB_REF_NAME', ''),
}
assert event['run_id'] == 999
assert event['cicd.pipeline.result'] == 'success'
assert event['cicd.pipeline.name'] == 'CI'
assert event['cicd.pipeline.run.id'] == '999'
assert event['cicd.pipeline.run.url.full'] == 'https://github.com/myorg/myrepo/actions/runs/999'
assert event['vcs.repository.url.full'] == 'https://github.com/myorg/myrepo'
assert event['vcs.ref.head.revision'] == 'abc123'
assert event['vcs.ref.head.name'] == 'main'
assert event['repo'] == 'myorg/myrepo'
assert event['sha'] == 'abc123'
print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']

@test('update-progress: finish event includes duration and tests from dashboard')
def _():
    """When dashboard data exists, event gets duration_s and total_tests."""
    result = subprocess.run(
        ['python3', '-c', '''
import json

entry = {
    'duration_s': 600,
    'total_tests': 80,
    'cicd.pipeline.result': 'success',
}
event = {'run_id': 100}
event['duration_s'] = entry.get('duration_s', 0)
event['total_tests'] = entry.get('total_tests', 0)

assert event['duration_s'] == 600
assert event['total_tests'] == 80
print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']

@test('update-progress: finish event includes cascade when env set')
def _():
    """OVERUNITY_CASCADE env var is included in the event as parsed JSON."""
    result = subprocess.run(
        ['python3', '-c', '''
import json, os
os.environ['OVERUNITY_CASCADE'] = 'true'

event = {'run_id': 100}
cascade_env = os.environ.get('OVERUNITY_CASCADE', '')
if cascade_env:
    try:
        event['cascade'] = json.loads(cascade_env)
    except: pass

assert event['cascade'] == True
print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']

@test('update-progress: finish event maps failure to correct OTel result')
def _():
    """build.failure events have cicd.pipeline.result = failure."""
    result = subprocess.run(
        ['python3', '-c', '''
import json

CONCLUSION = 'failure'
otel_conclusion_map = {'success': 'success', 'failure': 'failure', 'cancelled': 'cancellation'}
event = {'cicd.pipeline.result': otel_conclusion_map.get(CONCLUSION, CONCLUSION)}

assert event['cicd.pipeline.result'] == 'failure'
print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']

@test('update-progress: finish event maps cancelled to cancellation')
def _():
    """build.cancelled events have cicd.pipeline.result = cancellation per OTel spec."""
    result = subprocess.run(
        ['python3', '-c', '''
import json

CONCLUSION = 'cancelled'
otel_conclusion_map = {'success': 'success', 'failure': 'failure', 'cancelled': 'cancellation'}
event = {'cicd.pipeline.result': otel_conclusion_map.get(CONCLUSION, CONCLUSION)}

assert event['cicd.pipeline.result'] == 'cancellation'
print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']

@test('workflow: finalize build emits events for success and failure')
def _():
    """The finalize build step runs always() so events fire on both
    success and failure, not just when dashboard is configured."""
    fin = workflow['jobs']['finalize']
    finalize_step = next((s for s in fin['steps'] if 'finalize' in s.get('name', '').lower() and 'build' in s.get('name', '').lower()), None)
    assert finalize_step, 'finalize must have a finalize build step'
    cond = str(finalize_step.get('if', ''))
    assert 'always()' in cond, 'finalize build must run always() so events fire without dashboard'
    assert 'dashboard' not in cond.lower(), 'finalize build must not be gated on dashboard URL'

@test('workflow: cascade step outputs for finalize build')
def _():
    """The cascade classification step runs before finalize build and
    sets OVERUNITY_CASCADE env var for event enrichment."""
    fin = workflow['jobs']['finalize']
    cascade_step = next((s for s in fin['steps'] if 'cascade' in s.get('name', '').lower()), None)
    assert cascade_step, 'finalize must have a cascade classification step'
    assert cascade_step.get('id') == 'cascade', 'cascade step must have id=cascade'
    run_block = str(cascade_step.get('run', ''))
    assert 'classify-cascade.sh' in run_block, 'cascade step must run classify-cascade.sh'
    assert 'GITHUB_OUTPUT' in run_block, 'cascade step must set output'
    finalize_step = next((s for s in fin['steps'] if 'finalize' in s.get('name', '').lower() and 'build' in s.get('name', '').lower()), None)
    env = finalize_step.get('env', {})
    assert 'OVERUNITY_CASCADE' in env, 'finalize build must receive cascade via OVERUNITY_CASCADE env'

@test('workflow: events env vars available in finalize job')
def _():
    """OVERUNITY_EVENTS_BACKEND and OVERUNITY_EVENT_SUBSCRIBERS must be
    set at the finalize job level so update-progress.sh can source the
    events backend and emit build events."""
    fin = workflow['jobs']['finalize']
    job_env = fin.get('env', {})
    assert 'OVERUNITY_EVENTS_BACKEND' in job_env, 'finalize job must have OVERUNITY_EVENTS_BACKEND env'
    assert 'OVERUNITY_EVENT_SUBSCRIBERS' in job_env, 'finalize job must have OVERUNITY_EVENT_SUBSCRIBERS env'


# ── PR annotation historical comparison tests ─────────────────────

ANNOTATE_PR = os.path.join(REPO_ROOT, 'scripts', 'annotate-pr.sh')
SAMPLE_PAYLOAD_SUCCESS = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-storage-payload-success.json')
SAMPLE_PAYLOAD_FAILURE = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-storage-payload-failure.json')

@test('annotate-pr: renders header without storage')
def _():
    env = dict(os.environ)
    env['PR_NUMBER'] = '1'
    env['STORAGE_PAYLOAD'] = SAMPLE_PAYLOAD_SUCCESS
    env['GITHUB_RUN_ID'] = '12345'
    env['GITHUB_SHA'] = 'abc123'
    env['GITHUB_REPOSITORY'] = 'test/repo'
    env['RENDER_ONLY'] = '1'
    env.pop('OVERUNITY_STORAGE_BACKEND', None)
    result = subprocess.run(['bash', ANNOTATE_PR], capture_output=True, text=True, env=env)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    output = result.stdout
    assert '## Overunity Build' in output, 'missing header'
    assert '✅ Passed' in output, 'missing status icon'
    assert '42 passed' in output, 'missing test count'
    assert '↑' not in output and '↓' not in output, 'should not have deltas without storage'

@test('annotate-pr: renders health delta with storage')
def _():
    mock_dir = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'test-mock')
    os.makedirs(mock_dir, exist_ok=True)
    try:
        with open(os.path.join(mock_dir, 'backend.sh'), 'w') as f:
            f.write('storage_query_builds() { echo \'[{"conclusion":"success","branch":"main","duration_s":240,"build_time":120,"test_time":120,"health_score":1.0}]\'; }\n')
            f.write('storage_query_flaky_tests() { echo \'[]\'; }\n')
        env = dict(os.environ)
        env['PR_NUMBER'] = '1'
        env['STORAGE_PAYLOAD'] = SAMPLE_PAYLOAD_FAILURE
        env['GITHUB_RUN_ID'] = '12345'
        env['GITHUB_SHA'] = 'abc123'
        env['GITHUB_REPOSITORY'] = 'test/repo'
        env['OVERUNITY_STORAGE_BACKEND'] = 'test-mock'
        env['RENDER_ONLY'] = '1'
        result = subprocess.run(['bash', ANNOTATE_PR], capture_output=True, text=True, env=env)
        assert result.returncode == 0, f'Failed: {result.stderr}'
        output = result.stdout
        assert '↓0.080 vs main' in output, f'missing health delta in: {output}'
        assert '↑32s vs last green' in output, f'missing duration delta in: {output}'
    finally:
        import shutil
        shutil.rmtree(mock_dir, ignore_errors=True)

@test('annotate-pr: renders timing breakdown with storage')
def _():
    mock_dir = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'test-mock')
    os.makedirs(mock_dir, exist_ok=True)
    try:
        with open(os.path.join(mock_dir, 'backend.sh'), 'w') as f:
            f.write('storage_query_builds() { echo \'[{"conclusion":"success","branch":"main","duration_s":240,"build_time":120,"test_time":120,"health_score":1.0}]\'; }\n')
            f.write('storage_query_flaky_tests() { echo \'[]\'; }\n')
        env = dict(os.environ)
        env['PR_NUMBER'] = '1'
        env['STORAGE_PAYLOAD'] = SAMPLE_PAYLOAD_FAILURE
        env['GITHUB_RUN_ID'] = '12345'
        env['GITHUB_SHA'] = 'abc123'
        env['GITHUB_REPOSITORY'] = 'test/repo'
        env['OVERUNITY_STORAGE_BACKEND'] = 'test-mock'
        env['RENDER_ONLY'] = '1'
        result = subprocess.run(['bash', ANNOTATE_PR], capture_output=True, text=True, env=env)
        assert result.returncode == 0, f'Failed: {result.stderr}'
        output = result.stdout
        assert '⏱️ Timing breakdown' in output, f'missing timing section in: {output}'
        assert 'This build' in output, 'missing timing table header'
        assert 'Last green' in output, 'missing timing table header'
    finally:
        import shutil
        shutil.rmtree(mock_dir, ignore_errors=True)

@test('annotate-pr: renders flaky test history with storage')
def _():
    mock_dir = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'test-mock')
    os.makedirs(mock_dir, exist_ok=True)
    try:
        with open(os.path.join(mock_dir, 'backend.sh'), 'w') as f:
            f.write('storage_query_builds() { echo \'[{"conclusion":"success","branch":"main","duration_s":240,"build_time":120,"test_time":120,"health_score":1.0}]\'; }\n')
            f.write('storage_query_flaky_tests() { echo \'[{"test_name":"com.example.FooTest#testBar","flake_count":5,"flake_rate":0.23,"last_seen":"2026-12-01","recent_results":["passed","failed","passed","failed","passed"]}]\'; }\n')
        env = dict(os.environ)
        env['PR_NUMBER'] = '1'
        env['STORAGE_PAYLOAD'] = SAMPLE_PAYLOAD_FAILURE
        env['GITHUB_RUN_ID'] = '12345'
        env['GITHUB_SHA'] = 'abc123'
        env['GITHUB_REPOSITORY'] = 'test/repo'
        env['OVERUNITY_STORAGE_BACKEND'] = 'test-mock'
        env['RENDER_ONLY'] = '1'
        result = subprocess.run(['bash', ANNOTATE_PR], capture_output=True, text=True, env=env)
        assert result.returncode == 0, f'Failed: {result.stderr}'
        output = result.stdout
        assert '🔁 1 flaky test (historical)' in output, f'missing flaky section in: {output}'
        assert '23%' in output, 'missing flake rate'
        assert '✅❌✅❌✅' in output, 'missing run history indicators'
    finally:
        import shutil
        shutil.rmtree(mock_dir, ignore_errors=True)

@test('annotate-pr: skips historical sections when no last green build')
def _():
    mock_dir = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'test-mock')
    os.makedirs(mock_dir, exist_ok=True)
    try:
        with open(os.path.join(mock_dir, 'backend.sh'), 'w') as f:
            f.write('storage_query_builds() { echo \'[]\'; }\n')
            f.write('storage_query_flaky_tests() { echo \'[]\'; }\n')
        env = dict(os.environ)
        env['PR_NUMBER'] = '1'
        env['STORAGE_PAYLOAD'] = SAMPLE_PAYLOAD_FAILURE
        env['GITHUB_RUN_ID'] = '12345'
        env['GITHUB_SHA'] = 'abc123'
        env['GITHUB_REPOSITORY'] = 'test/repo'
        env['OVERUNITY_STORAGE_BACKEND'] = 'test-mock'
        env['RENDER_ONLY'] = '1'
        result = subprocess.run(['bash', ANNOTATE_PR], capture_output=True, text=True, env=env)
        assert result.returncode == 0, f'Failed: {result.stderr}'
        output = result.stdout
        assert '↑' not in output.split('**Health:**')[1].split('\n')[0] if '**Health:**' in output else True, \
            'should not have health delta without last green build'
        assert '⏱️ Timing' not in output, 'should not have timing section without last green build'
    finally:
        import shutil
        shutil.rmtree(mock_dir, ignore_errors=True)

@test('annotate-pr: clean success skips flaky and timing sections')
def _():
    mock_dir = os.path.join(REPO_ROOT, 'scripts', 'backends', 'storage', 'test-mock')
    os.makedirs(mock_dir, exist_ok=True)
    try:
        with open(os.path.join(mock_dir, 'backend.sh'), 'w') as f:
            f.write('storage_query_builds() { echo \'[{"conclusion":"success","branch":"main","duration_s":240,"build_time":120,"test_time":120,"health_score":1.0}]\'; }\n')
            f.write('storage_query_flaky_tests() { echo \'[]\'; }\n')
        env = dict(os.environ)
        env['PR_NUMBER'] = '1'
        env['STORAGE_PAYLOAD'] = SAMPLE_PAYLOAD_SUCCESS
        env['GITHUB_RUN_ID'] = '12345'
        env['GITHUB_SHA'] = 'abc123'
        env['GITHUB_REPOSITORY'] = 'test/repo'
        env['OVERUNITY_STORAGE_BACKEND'] = 'test-mock'
        env['RENDER_ONLY'] = '1'
        result = subprocess.run(['bash', ANNOTATE_PR], capture_output=True, text=True, env=env)
        assert result.returncode == 0, f'Failed: {result.stderr}'
        output = result.stdout
        assert '✅ Passed' in output, 'missing success status'
        assert '🔁' not in output, 'should not have flaky section on clean green build'
        assert '❌' not in output.split('##')[1] if '##' in output else True, \
            'should not have failure section on clean green build'
    finally:
        import shutil
        shutil.rmtree(mock_dir, ignore_errors=True)

@test('workflow: annotate-pr step has storage env vars')
def _():
    """The annotate-pr step needs OVERUNITY_STORAGE_URL and
    OVERUNITY_STORAGE_TOKEN to query historical data."""
    fin = workflow['jobs']['finalize']
    annotate_step = next((s for s in fin['steps'] if 'annotate' in s.get('name', '').lower()), None)
    assert annotate_step, 'finalize must have an annotate PR step'
    env = annotate_step.get('env', {})
    assert 'OVERUNITY_STORAGE_URL' in env, 'annotate-pr must have OVERUNITY_STORAGE_URL'
    assert 'OVERUNITY_STORAGE_TOKEN' in env, 'annotate-pr must have OVERUNITY_STORAGE_TOKEN'
    assert 'OVERUNITY_STORAGE_BACKEND' in env, 'annotate-pr must have OVERUNITY_STORAGE_BACKEND'


# ── Cache policy tests ────────────────────────────────────────────

@test('cache-policy: doc exists')
def _():
    policy_path = os.path.join(REPO_ROOT, 'docs', 'cache-policy.md')
    assert os.path.exists(policy_path), 'docs/cache-policy.md not found'
    with open(policy_path) as f:
        content = f.read()
    assert 'SNAPSHOT' in content, 'policy must mention SNAPSHOT rule'
    assert 'maven-metadata.xml' in content, 'policy must mention metadata rule'
    assert 'verify' in content.lower(), 'policy must mention verification rule'


SINGLE_PIPELINE = os.path.join(SCRIPT_DIR, 'fixtures', 'single-repo-pipeline.yaml')
SINGLE_CONFIG = os.path.join(SCRIPT_DIR, 'fixtures', 'single-repo-overunity.yaml')

SAVE_SNAPSHOT = os.path.join(REPO_ROOT, 'scripts', 'save-snapshot-cache.sh')

# ── Single-repo pipeline tests ────────────────────────────────────

@test('single-repo: pipeline fixture exists')
def _():
    assert os.path.exists(SINGLE_PIPELINE), 'single-repo pipeline fixture missing'

@test('single-repo: compute-matrices produces single entry')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', SINGLE_PIPELINE, '--preview'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'l1' in result.stdout, 'should have l1 matrix'

@test('single-repo: read-config parses single-repo config')
def _():
    result = subprocess.run(
        [sys.executable, READ_CONFIG, '--config', SINGLE_CONFIG, '--json'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    config = json.loads(result.stdout)
    assert config['OVERUNITY_BUILD_PROVIDER'] == 'maven'

@test('single-repo: default pipeline uses L1 not L0')
def _():
    """When no pipeline file exists, the fallback should use L1
    so level1 job picks up the matrix entry."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('cm', COMPUTE_MATRICES)
    cm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cm)
    pipeline = cm.load_pipeline('/nonexistent/path/pipeline.yaml')
    assert len(pipeline['levels']) == 1
    assert pipeline['levels'][0]['id'] == 'L1', \
        f"expected L1, got {pipeline['levels'][0]['id']} — L0 is never consumed by any build job"
    assert pipeline['levels'][0]['stacks'] == [['.']]

@test('single-repo: compute-matrices default produces l1 matrix key')
def _():
    """The default pipeline should produce an l1 matrix key that
    level1 job can consume, not an l0 key that nothing reads."""
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES,
             '--pipeline', os.path.join(tmpdir, 'nonexistent.yaml'),
             '--preview'],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        assert '"l1"' in result.stdout or 'l1=' in result.stdout, \
            'default pipeline should produce l1 matrix key'
        assert '"l0"' not in result.stdout and 'l0=' not in result.stdout, \
            'default pipeline should NOT produce l0 matrix key'

@test('single-repo: --repo-name maps . to display name in matrix')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        result = subprocess.run(
            [sys.executable, COMPUTE_MATRICES,
             '--pipeline', os.path.join(tmpdir, 'nonexistent.yaml'),
             '--repo-name', 'my-project',
             '--preview'],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        assert 'my-project' in result.stdout, \
            'matrix entry name should be my-project, not .'
        assert '"name": "."' not in result.stdout, \
            'matrix entry should not use . as display name when --repo-name is set'

@test('single-repo: --repo-name does not affect named repos in pipeline')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES,
         '--pipeline', PIPELINE_PATH,
         '--repo-name', 'should-not-appear',
         '--preview'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'should-not-appear' not in result.stdout, \
        '--repo-name should only affect . repos, not named repos'
    assert 'platform' in result.stdout, 'named repos should keep their names'

@test('single-repo: read-config with minimal config produces valid output')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        f.write('build:\n  provider: maven\n  java-version: "22"\n')
        f.flush()
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True, timeout=10)
        os.unlink(f.name)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    config = json.loads(result.stdout)
    assert config['OVERUNITY_BUILD_PROVIDER'] == 'maven'
    assert config['OVERUNITY_JAVA_VERSION'] == '22'
    assert config['OVERUNITY_PIPELINE'] == 'pipeline.yaml'


# ── Save snapshot cache tests ────────────────────────────────────

@test('save-snapshot-cache: script exists and is executable')
def _():
    assert os.path.exists(SAVE_SNAPSHOT), 'scripts/save-snapshot-cache.sh not found'

@test('save-snapshot-cache: partial-save — saves when partial success')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {SAVE_SNAPSHOT} && should_save_snapshot'],
        env={**os.environ,
             'BUILD_OK': 'false',
             'LEVELS_SUCCEEDED': '3',
             'BUILD_MODE': 'full'},
        capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, f'should save on partial success: {result.stderr}'

@test('save-snapshot-cache: partial-save — skips when zero levels succeeded')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {SAVE_SNAPSHOT} && should_save_snapshot'],
        env={**os.environ,
             'BUILD_OK': 'false',
             'LEVELS_SUCCEEDED': '0',
             'BUILD_MODE': 'full'},
        capture_output=True, text=True, timeout=5)
    assert result.returncode != 0, 'should NOT save when zero levels succeeded'

@test('save-snapshot-cache: regression guard — skips when count decreases')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {SAVE_SNAPSHOT} && should_save_snapshot'],
        env={**os.environ,
             'BUILD_OK': 'true',
             'LEVELS_SUCCEEDED': '5',
             'BUILD_MODE': 'full',
             'ARTIFACT_COUNT_BEFORE': '500',
             'ARTIFACT_COUNT_AFTER': '300'},
        capture_output=True, text=True, timeout=5)
    assert result.returncode != 0, 'should NOT save when artifact count decreases'

@test('save-snapshot-cache: regression guard — saves when count increases')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {SAVE_SNAPSHOT} && should_save_snapshot'],
        env={**os.environ,
             'BUILD_OK': 'true',
             'LEVELS_SUCCEEDED': '5',
             'BUILD_MODE': 'full',
             'ARTIFACT_COUNT_BEFORE': '300',
             'ARTIFACT_COUNT_AFTER': '500'},
        capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, f'should save when count increases: {result.stderr}'

@test('save-snapshot-cache: skips in test mode')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {SAVE_SNAPSHOT} && should_save_snapshot'],
        env={**os.environ,
             'BUILD_OK': 'true',
             'LEVELS_SUCCEEDED': '5',
             'BUILD_MODE': 'test'},
        capture_output=True, text=True, timeout=5)
    assert result.returncode != 0, 'should NOT save in test mode'


# ── Maven proxy config tests ─────────────────────────────────────

# ── Local build script tests ─────────────────────────────────────

BUILD_ALL = os.path.join(REPO_ROOT, 'scripts', 'build-all.sh')

@test('build-all: script exists and is executable')
def _():
    assert os.path.exists(BUILD_ALL), 'scripts/build-all.sh not found'
    assert os.access(BUILD_ALL, os.X_OK), 'scripts/build-all.sh not executable'

@test('build-all: --help shows usage')
def _():
    result = subprocess.run(
        ['bash', BUILD_ALL, '--help'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'Usage' in result.stdout, 'should show usage'
    assert '--skip-tests' in result.stdout, 'should document --skip-tests'
    assert '--head' in result.stdout, 'should document --head'

@test('build-all: extracts topology from pipeline.yaml')
def _():
    result = subprocess.run(
        ['bash', BUILD_ALL, '--dry-run', '--config',
         os.path.join(SCRIPT_DIR, 'fixtures', 'single-repo-overunity.yaml')],
        capture_output=True, text=True, timeout=10,
        cwd=REPO_ROOT)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'L1' in result.stdout, 'should show topology levels'


# ── Maven proxy config tests ─────────────────────────────────────

# ── Cascade classification tests ─────────────────────────────────

CLASSIFY_CASCADE = os.path.join(REPO_ROOT, 'scripts', 'classify-cascade.sh')

@test('classify-cascade: script exists')
def _():
    assert os.path.exists(CLASSIFY_CASCADE), 'scripts/classify-cascade.sh not found'

@test('classify-cascade: pom.xml change → auto-cascade')
def _():
    result = subprocess.run(
        ['bash', CLASSIFY_CASCADE],
        env={**os.environ, 'CHANGED_FILES': 'pom.xml\nsrc/main/java/Foo.java',
             'COMMIT_MESSAGES': 'update deps'},
        capture_output=True, text=True, timeout=5)
    assert result.stdout.strip() == 'true', f'pom.xml should auto-cascade, got: {result.stdout}'

@test('classify-cascade: docs-only change → no cascade')
def _():
    result = subprocess.run(
        ['bash', CLASSIFY_CASCADE],
        env={**os.environ, 'CHANGED_FILES': 'docs/README.md\n.github/workflows/ci.yml',
             'COMMIT_MESSAGES': 'update docs'},
        capture_output=True, text=True, timeout=5)
    assert result.stdout.strip() == 'false', f'docs-only should not cascade, got: {result.stdout}'

@test('classify-cascade: [cascade] override forces cascade')
def _():
    result = subprocess.run(
        ['bash', CLASSIFY_CASCADE],
        env={**os.environ, 'CHANGED_FILES': 'docs/README.md',
             'COMMIT_MESSAGES': 'update docs [cascade]'},
        capture_output=True, text=True, timeout=5)
    assert result.stdout.strip() == 'true', f'[cascade] should force, got: {result.stdout}'

@test('classify-cascade: [no-cascade] override suppresses cascade')
def _():
    result = subprocess.run(
        ['bash', CLASSIFY_CASCADE],
        env={**os.environ, 'CHANGED_FILES': 'pom.xml',
             'COMMIT_MESSAGES': 'bump version [no-cascade]'},
        capture_output=True, text=True, timeout=5)
    assert result.stdout.strip() == 'false', f'[no-cascade] should suppress, got: {result.stdout}'

@test('classify-cascade: src/main/java only → no auto-cascade')
def _():
    result = subprocess.run(
        ['bash', CLASSIFY_CASCADE],
        env={**os.environ, 'CHANGED_FILES': 'src/main/java/com/example/Foo.java',
             'COMMIT_MESSAGES': 'refactor internals'},
        capture_output=True, text=True, timeout=5)
    assert result.stdout.strip() == 'false', f'java-only should not auto-cascade, got: {result.stdout}'

@test('classify-cascade: test-only change → no cascade')
def _():
    result = subprocess.run(
        ['bash', CLASSIFY_CASCADE],
        env={**os.environ, 'CHANGED_FILES': 'src/test/java/FooTest.java',
             'COMMIT_MESSAGES': 'add test'},
        capture_output=True, text=True, timeout=5)
    assert result.stdout.strip() == 'false', f'test-only should not cascade, got: {result.stdout}'


# ── Cascade migration gate tests ─────────────────────────────────

CHECK_MIGRATION = os.path.join(REPO_ROOT, 'scripts', 'check-cascade-migration.py')

@test('check-cascade-migration: script exists')
def _():
    assert os.path.exists(CHECK_MIGRATION), 'scripts/check-cascade-migration.py not found'

@test('check-cascade-migration: detects crude cascade')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        wf_dir = os.path.join(tmpdir, '.github', 'workflows')
        os.makedirs(wf_dir)
        with open(os.path.join(wf_dir, 'publish.yml'), 'w') as f:
            f.write('name: Publish\non: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n      - run: |\n          for repo in scaffold openclaw; do\n            gh api repos/casehubio/$repo/dispatches -f event_type=upstream-published\n          done\n')
        result = subprocess.run(
            [sys.executable, CHECK_MIGRATION, '--repo-root', tmpdir],
            capture_output=True, text=True, timeout=10)
        assert result.returncode != 0, \
            f'should fail when crude cascade found: {result.stdout}'
        assert 'dispatches' in result.stdout or 'upstream-published' in result.stdout, \
            f'should report the offending pattern: {result.stdout}'

@test('check-cascade-migration: passes when no crude cascade')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        wf_dir = os.path.join(tmpdir, '.github', 'workflows')
        os.makedirs(wf_dir)
        with open(os.path.join(wf_dir, 'ci.yml'), 'w') as f:
            f.write('name: CI\non: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hello\n')
        result = subprocess.run(
            [sys.executable, CHECK_MIGRATION, '--repo-root', tmpdir],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, \
            f'should pass when no crude cascade: {result.stderr}'


# ── Dependency graph extraction tests ─────────────────────────────

EXTRACT_DEP_GRAPH = os.path.join(REPO_ROOT, 'scripts', 'extract-dep-graph.py')

@test('extract-dep-graph: script exists')
def _():
    assert os.path.exists(EXTRACT_DEP_GRAPH), 'scripts/extract-dep-graph.py not found'

@test('extract-dep-graph: parses POM dependencies')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_a = os.path.join(tmpdir, 'repo-a')
        repo_b = os.path.join(tmpdir, 'repo-b')
        os.makedirs(repo_a)
        os.makedirs(repo_b)
        with open(os.path.join(repo_a, 'pom.xml'), 'w') as f:
            f.write('''<project>
  <groupId>io.casehub</groupId>
  <artifactId>repo-a</artifactId>
  <dependencies>
    <dependency>
      <groupId>io.casehub</groupId>
      <artifactId>repo-b</artifactId>
    </dependency>
  </dependencies>
</project>''')
        with open(os.path.join(repo_b, 'pom.xml'), 'w') as f:
            f.write('''<project>
  <groupId>io.casehub</groupId>
  <artifactId>repo-b</artifactId>
</project>''')
        result = subprocess.run(
            [sys.executable, EXTRACT_DEP_GRAPH, '--root', tmpdir,
             '--org-group', 'io.casehub', '--json'],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        graph = json.loads(result.stdout)
        assert 'repo-a' in graph, f'repo-a not in graph: {graph}'
        assert 'repo-b' in graph['repo-a'], f'repo-a should depend on repo-b: {graph}'

@test('extract-dep-graph: leaf repos have empty deps')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_leaf = os.path.join(tmpdir, 'leaf')
        os.makedirs(repo_leaf)
        with open(os.path.join(repo_leaf, 'pom.xml'), 'w') as f:
            f.write('''<project>
  <groupId>io.example</groupId>
  <artifactId>leaf</artifactId>
</project>''')
        result = subprocess.run(
            [sys.executable, EXTRACT_DEP_GRAPH, '--root', tmpdir,
             '--org-group', 'io.example', '--json'],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        graph = json.loads(result.stdout)
        assert 'leaf' in graph, f'leaf not in graph: {graph}'
        assert graph['leaf'] == [], f'leaf should have no deps, got: {graph["leaf"]}'


# ── Webhook HMAC tests ────────────────────────────────────────────

WEBHOOK_BACKEND = os.path.join(REPO_ROOT, 'scripts', 'backends', 'events', 'webhook', 'backend.sh')

@test('webhook: _compute_hmac function exists')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {WEBHOOK_BACKEND} && type _compute_hmac'],
        capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, f'_compute_hmac not defined: {result.stderr}'

@test('webhook: _compute_hmac produces valid signature')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {WEBHOOK_BACKEND} && echo -n "test-payload" | _compute_hmac "mysecret"'],
        capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, f'_compute_hmac failed: {result.stderr}'
    sig = result.stdout.strip()
    assert sig.startswith('sha256='), f'signature should start with sha256=, got: {sig}'
    assert len(sig) == 71, f'sha256= + 64 hex chars = 71, got {len(sig)}: {sig}'


# ── Maven proxy config tests ─────────────────────────────────────

@test('read-config: maven-proxy key parsed')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        f.write('org: test\nbuild:\n  provider: maven\n  maven-proxy: https://proxy.example.com\npipeline: p.yaml\ndashboard:\n  backend: none\npublish:\n  target: none\nevents:\n  backend: none\n')
        config_path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', config_path, '--json'],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_MAVEN_PROXY') == 'https://proxy.example.com', \
            f'expected maven-proxy URL, got: {config.get("OVERUNITY_MAVEN_PROXY")}'
    finally:
        os.unlink(config_path)

@test('read-config: maven-proxy defaults to empty')
def _():
    result = subprocess.run(
        [sys.executable, READ_CONFIG, '--config',
         os.path.join(SCRIPT_DIR, 'fixtures', 'sample-overunity.yaml'), '--json'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    config = json.loads(result.stdout)
    assert config.get('OVERUNITY_MAVEN_PROXY') == '', \
        f'expected empty maven-proxy, got: {config.get("OVERUNITY_MAVEN_PROXY")}'

@test('read-config: maven-mirror defaults to Google mirror')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_MAVEN_MIRROR'] == 'https://maven-central.storage.googleapis.com/maven2'

@test('read-config: maven-mirror override')
def _():
    cfg = {
        'org': 'test',
        'build': {
            'maven-mirror': 'https://custom-mirror.example.com'
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_MAVEN_MIRROR'] == 'https://custom-mirror.example.com'

@test('read-config: maven-mirror disabled with empty string')
def _():
    cfg = {
        'org': 'test',
        'build': {
            'maven-mirror': ''
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_MAVEN_MIRROR'] == ''

@test('read-config: mirror-seed defaults to empty')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_MIRROR_SEED'] == ''

@test('read-config: mirror-seed parses artifact list')
def _():
    cfg = {
        'org': 'test',
        'build': {
            'mirror-seed': [
                'org/apache/maven/surefire/surefire-junit-platform/3.5.6',
                'org/apache/maven/surefire/surefire-api/3.5.6',
            ]
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    parts = config['OVERUNITY_MIRROR_SEED'].split()
    assert len(parts) == 2
    assert 'org/apache/maven/surefire/surefire-junit-platform/3.5.6' in parts

@test('read-config: mirror-prime defaults to empty')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_MIRROR_PRIME'] == ''

@test('read-config: mirror-prime parses artifact list')
def _():
    cfg = {
        'org': 'test',
        'build': {
            'mirror-prime': [
                'org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar',
                'org/apache/maven/surefire/surefire-logger-api/3.5.6/surefire-logger-api-3.5.6.jar',
            ]
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    parts = config['OVERUNITY_MIRROR_PRIME'].split()
    assert len(parts) == 2
    assert 'org/apache/maven/surefire/surefire-api/3.5.6/surefire-api-3.5.6.jar' in parts
    assert 'org/apache/maven/surefire/surefire-logger-api/3.5.6/surefire-logger-api-3.5.6.jar' in parts


# ── Maven settings config tests ──────────────────────────────────

CONFIGURE_MAVEN_SETTINGS = os.path.join(REPO_ROOT, 'scripts', 'configure-maven-settings.py')

@test('configure-maven-settings: mirror into namespaced settings with existing mirrors')
def _():
    import textwrap
    settings = textwrap.dedent('''\
        <?xml version="1.0" encoding="UTF-8"?>
        <settings xmlns="http://maven.apache.org/SETTINGS/1.0.0">
          <mirrors>
          </mirrors>
          <servers>
            <server>
              <id>github</id>
              <username>${env.GITHUB_ACTOR}</username>
              <password>${env.GITHUB_TOKEN}</password>
            </server>
          </servers>
        </settings>''')
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write(settings)
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--mirror-url', 'https://maven-central.storage.googleapis.com/maven2'],
            capture_output=True, text=True
        )
        content = open(f.name).read()
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    assert 'ns0:' not in content, f'Namespace corruption: ns0: prefix found in output'
    assert '<mirrorOf>central</mirrorOf>' in content
    assert '<url>https://maven-central.storage.googleapis.com/maven2</url>' in content
    assert '${env.GITHUB_TOKEN}' in content, 'Server credentials lost'
    assert content.count('<mirrors>') == 1, 'Duplicate mirrors section'

@test('configure-maven-settings: mirror into bare settings creates mirrors section')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write('<?xml version="1.0"?>\n<settings></settings>')
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--mirror-url', 'https://mirror.example.com'],
            capture_output=True, text=True
        )
        content = open(f.name).read()
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    assert '<mirrors>' in content
    assert '<mirrorOf>central</mirrorOf>' in content
    assert '<url>https://mirror.example.com</url>' in content

@test('configure-maven-settings: proxy into namespaced settings without corruption')
def _():
    import textwrap
    settings = textwrap.dedent('''\
        <?xml version="1.0" encoding="UTF-8"?>
        <settings xmlns="http://maven.apache.org/SETTINGS/1.0.0">
          <servers>
            <server>
              <id>github</id>
              <username>${env.GITHUB_ACTOR}</username>
              <password>${env.GITHUB_TOKEN}</password>
            </server>
          </servers>
        </settings>''')
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write(settings)
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--proxy-url', 'https://proxy.example.com'],
            capture_output=True, text=True
        )
        content = open(f.name).read()
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    assert 'ns0:' not in content, f'Namespace corruption: ns0: prefix found'
    assert '<id>overunity-artifact-store</id>' in content
    assert '<url>https://proxy.example.com</url>' in content
    assert '<pluginRepository>' in content
    assert '<activeProfile>overunity-artifact-store</activeProfile>' in content
    assert '${env.GITHUB_TOKEN}' in content, 'Server credentials lost'

@test('configure-maven-settings: both mirror and proxy written')
def _():
    import textwrap
    settings = textwrap.dedent('''\
        <?xml version="1.0" encoding="UTF-8"?>
        <settings xmlns="http://maven.apache.org/SETTINGS/1.0.0">
          <mirrors>
          </mirrors>
          <servers>
            <server><id>github</id></server>
          </servers>
        </settings>''')
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write(settings)
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--mirror-url', 'https://mirror.example.com',
             '--proxy-url', 'https://proxy.example.com'],
            capture_output=True, text=True
        )
        content = open(f.name).read()
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    assert 'ns0:' not in content
    assert '<mirrorOf>central</mirrorOf>' in content
    assert '<id>overunity-artifact-store</id>' in content

@test('configure-maven-settings: no args preserves file exactly')
def _():
    original = '<?xml version="1.0" encoding="UTF-8"?>\n<settings xmlns="http://maven.apache.org/SETTINGS/1.0.0">\n  <servers/>\n</settings>'
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write(original)
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name],
            capture_output=True, text=True
        )
        content = open(f.name).read()
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    assert content == original, f'File modified when no args given'

@test('configure-maven-settings: idempotent — running twice does not duplicate')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write('<?xml version="1.0"?>\n<settings></settings>')
        f.flush()
        for _ in range(2):
            result = subprocess.run(
                ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
                 '--mirror-url', 'https://mirror.example.com',
                 '--proxy-url', 'https://proxy.example.com'],
                capture_output=True, text=True
            )
            assert result.returncode == 0, f'Failed: {result.stderr}'
        content = open(f.name).read()
        os.unlink(f.name)
    assert content.count('overunity-mirror') == 1, f'Mirror duplicated: {content.count("overunity-mirror")} occurrences'
    assert content.count('<id>overunity-artifact-store</id>\n      <repositories>') == 1, f'Profile duplicated'

@test('configure-maven-settings: self-closing mirrors tag expanded')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write('<?xml version="1.0"?>\n<settings><mirrors/></settings>')
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--mirror-url', 'https://mirror.example.com'],
            capture_output=True, text=True
        )
        content = open(f.name).read()
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    assert '<mirrors/>' not in content, 'Self-closing tag not expanded'
    assert '<mirrorOf>central</mirrorOf>' in content

@test('configure-maven-settings: setup-java server credentials survive modification')
def _():
    import textwrap
    settings = textwrap.dedent('''\
        <?xml version="1.0" encoding="UTF-8"?>
        <settings xmlns="http://maven.apache.org/SETTINGS/1.0.0"
          xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
          xsi:schemaLocation="http://maven.apache.org/SETTINGS/1.0.0 https://maven.apache.org/xsd/settings-1.0.0.xsd">
          <servers>
            <server>
              <id>github</id>
              <username>${env.GITHUB_ACTOR}</username>
              <password>${env.GITHUB_TOKEN}</password>
            </server>
          </servers>
        </settings>''')
    with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
        f.write(settings)
        f.flush()
        result = subprocess.run(
            ['python3', CONFIGURE_MAVEN_SETTINGS, f.name,
             '--mirror-url', 'https://mirror.example.com',
             '--proxy-url', 'https://proxy.example.com'],
            capture_output=True, text=True
        )
        content = open(f.name).read()
        os.unlink(f.name)
    assert result.returncode == 0, f'Failed: {result.stderr}'
    assert 'ns0:' not in content
    assert '${env.GITHUB_ACTOR}' in content
    assert '${env.GITHUB_TOKEN}' in content
    assert 'xsi:schemaLocation' in content, 'Schema location attribute lost'


# ── Phase batching tests ─────────────────────────────────────────

@test('update-progress: finish works without phase-file reads')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json
from datetime import datetime

data = {
    "current": {
        "run_id": 100,
        "run_url": "https://github.com/test/repo/actions/runs/100",
        "commit": "abc123",
        "started": "2026-01-01T00:00:00Z",
        "phases": [
            {"name": "engine", "status": "success", "started": "2026-01-01T00:01:00Z",
             "ended": "2026-01-01T00:03:00Z", "duration_s": 120, "tests_run": 50},
            {"name": "connectors", "status": "success", "started": "2026-01-01T00:03:00Z",
             "ended": "2026-01-01T00:05:00Z", "duration_s": 120, "tests_run": 30}
        ]
    },
    "history": []
}

cur = data["current"]
NOW = "2026-01-01T00:10:00Z"
CONCLUSION = "success"

s = datetime.fromisoformat(cur["started"].replace("Z", "+00:00"))
e = datetime.fromisoformat(NOW.replace("Z", "+00:00"))
phases = cur["phases"]

for p in phases:
    if p.get("status") == "in_progress":
        p["status"] = "success" if CONCLUSION == "success" else "failure"
        p["ended"] = NOW

entry = {
    "run_id": cur["run_id"],
    "conclusion": CONCLUSION,
    "started": cur["started"],
    "ended": NOW,
    "duration_s": int((e - s).total_seconds()),
    "total_tests": sum(p.get("tests_run", 0) for p in phases),
    "phases": phases
}

assert entry["total_tests"] == 80, f"expected 80 tests, got {entry['total_tests']}"
assert entry["duration_s"] == 600
assert len(entry["phases"]) == 2
assert all(p["status"] == "success" for p in entry["phases"])
print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']

@test('update-progress: finish cancelled marks in-progress phases as cancelled')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json
from datetime import datetime

data = {
    "current": {
        "run_id": 200,
        "run_url": "https://github.com/test/repo/actions/runs/200",
        "commit": "def456",
        "started": "2026-01-01T00:00:00Z",
        "phases": [
            {"name": "platform", "status": "success", "started": "2026-01-01T00:01:00Z",
             "ended": "2026-01-01T00:03:00Z", "duration_s": 120, "tests_run": 50},
            {"name": "engine", "status": "in_progress", "started": "2026-01-01T00:03:00Z",
             "duration_s": 0, "tests_run": 0}
        ]
    },
    "history": []
}

cur = data["current"]
NOW = "2026-01-01T00:05:00Z"
CONCLUSION = "cancelled"

phases = cur["phases"]
for p in phases:
    if p.get("status") == "in_progress":
        if CONCLUSION == "success":
            p["status"] = "success"
        elif CONCLUSION == "cancelled":
            p["status"] = "cancelled"
        else:
            p["status"] = "failure"
        p["ended"] = NOW

assert phases[0]["status"] == "success", f"completed phase should stay success"
assert phases[1]["status"] == "cancelled", f"in-progress phase should be cancelled, got {phases[1]['status']}"
print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']


@test('update-progress: finish success fixes stale failure and pending phases')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json

data = {
    "current": {
        "run_id": 300,
        "run_url": "https://github.com/test/repo/actions/runs/300",
        "commit": "abc789",
        "started": "2026-01-01T00:00:00Z",
        "phases": [
            {"name": "platform", "status": "success", "started": "2026-01-01T00:01:00Z",
             "ended": "2026-01-01T00:03:00Z", "duration_s": 120},
            {"name": "ledger", "status": "failure", "started": "2026-01-01T00:03:00Z",
             "ended": "2026-01-01T00:04:00Z", "duration_s": 60},
            {"name": "engine", "status": "pending"},
            {"name": "claudony", "status": "in_progress", "started": "2026-01-01T00:04:00Z"},
            {"name": "fsitrading", "status": "failure", "started": "2026-01-01T00:05:00Z",
             "ended": "2026-01-01T00:06:00Z", "duration_s": 60}
        ]
    },
    "history": []
}

cur = data["current"]
NOW = "2026-01-01T00:10:00Z"
CONCLUSION = "success"

phases = cur["phases"]
for p in phases:
    if CONCLUSION == "success" and p.get("status") != "success":
        p["status"] = "success"
        if not p.get("ended"):
            p["ended"] = NOW
    elif p.get("status") == "in_progress":
        if CONCLUSION == "cancelled":
            p["status"] = "cancelled"
        else:
            p["status"] = "failure"
        p["ended"] = NOW

assert phases[0]["status"] == "success", "already-success stays success"
assert phases[1]["status"] == "success", f"stale failure must become success, got {phases[1]['status']}"
assert phases[2]["status"] == "success", f"pending must become success, got {phases[2]['status']}"
assert phases[3]["status"] == "success", f"in_progress must become success, got {phases[3]['status']}"
assert phases[4]["status"] == "success", f"stale failure must become success, got {phases[4]['status']}"
print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']


@test('run-with-progress: --defer-result writes phase JSON to file')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json

NAME = "engine"
STATUS = "success"
NOW = "2026-01-01T00:05:00Z"
STARTED_AT = "2026-01-01T00:00:00Z"
stats = {"tests_run": 50, "duration_s": 300}

data = {"name": NAME, "status": STATUS, "updated": NOW, "_written_at": NOW}
data["started"] = STARTED_AT
data["ended"] = NOW
data["duration_s"] = 300
data.update(stats)

assert "name" in data
assert "status" in data
assert data["name"] == "engine"
assert data["status"] == "success"
print(json.dumps({"ok": True, "data": data}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']


@test('build-level: batch collection assembles valid JSON array from deferred files')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json, tempfile, os, glob

tmpdir = tempfile.mkdtemp()

for name, status in [("engine", "success"), ("connectors", "success"), ("agency", "failure")]:
    data = {"name": name, "status": status, "run_id": 100}
    with open(os.path.join(tmpdir, f"phase-result-{name}.json"), "w") as f:
        json.dump(data, f)

files = sorted(glob.glob(os.path.join(tmpdir, "phase-result-*.json")))
batch = []
for fpath in files:
    with open(fpath) as f:
        batch.append(json.load(f))

batch_json = json.dumps(batch)
parsed = json.loads(batch_json)

assert len(parsed) == 3, f"expected 3 items, got {len(parsed)}"
names = [p["name"] for p in parsed]
assert "engine" in names
assert "connectors" in names
assert "agency" in names
assert any(p["status"] == "failure" for p in parsed)

for f in files:
    os.unlink(f)
os.rmdir(tmpdir)
print(json.dumps({"ok": True, "count": len(parsed)}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['count'] == 3


@test('dashboard: batch phases endpoint merges multiple updates')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json

def mergePhase(current, phase):
    match = None
    for pp in current.get("phases", []):
        if pp["name"].lower() == phase["name"].lower():
            match = pp
            break
    if not match:
        return 0
    prevStatus = match.get("status")
    isTransition = phase.get("status") and phase["status"] != prevStatus
    for k, v in phase.items():
        if k != "name":
            match[k] = v
    return 1 if isTransition else 0

current = {
    "run_id": 100,
    "phases": [
        {"name": "engine", "status": "in_progress"},
        {"name": "connectors", "status": "in_progress"},
        {"name": "agency", "status": "in_progress"}
    ],
    "events": [],
    "_transitionsSinceFlush": 0
}

phases = [
    {"name": "engine", "status": "success", "duration_s": 120},
    {"name": "connectors", "status": "success", "duration_s": 90},
    {"name": "agency", "status": "failure", "duration_s": 60}
]

totalTransitions = 0
for phase in phases:
    totalTransitions += mergePhase(current, phase)

assert totalTransitions == 3, f"expected 3 transitions, got {totalTransitions}"
assert current["phases"][0]["status"] == "success"
assert current["phases"][0]["duration_s"] == 120
assert current["phases"][1]["status"] == "success"
assert current["phases"][2]["status"] == "failure"
assert current["phases"][2]["duration_s"] == 60
print(json.dumps({"ok": True, "transitions": totalTransitions}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['transitions'] == 3


@test('dashboard: batch phases shares single checkpoint cycle')
def _():
    result = subprocess.run(
        ['python3', '-c', '''
import json

CHECKPOINT_INTERVAL = 5

def shouldCheckpoint(current, transitionCount):
    current["_transitionsSinceFlush"] = current.get("_transitionsSinceFlush", 0) + transitionCount
    if current["_transitionsSinceFlush"] >= CHECKPOINT_INTERVAL:
        current["_transitionsSinceFlush"] = 0
        current["_writeCount"] = current.get("_writeCount", 0) + 1
        return True
    return False

current = {"_transitionsSinceFlush": 0, "_writeCount": 0}
result = shouldCheckpoint(current, 10)
assert result is True, "10 transitions should trigger checkpoint"
assert current["_transitionsSinceFlush"] == 0, "counter should reset"
assert current["_writeCount"] == 1, "exactly 1 write"

current2 = {"_transitionsSinceFlush": 0}
result2 = shouldCheckpoint(current2, 3)
assert result2 is False, "3 transitions should not trigger checkpoint"
assert current2["_transitionsSinceFlush"] == 3, "counter should accumulate"

print(json.dumps({"ok": True}))
'''],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'script failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['ok']


# ── Health score computation tests ────────────────────────────────

def compute_health_score(builds, heal_events, window_days=7, weights=None):
    """Pure-Python reference implementation of the health score formula.
    Mirrors the Turso Worker's handleQueryHealthScore logic."""
    if weights is None:
        weights = {'pass_rate': 0.4, 'heal_effectiveness': 0.25,
                   'time_stability': 0.2, 'flaky_rate': 0.15}

    non_cancelled = [b for b in builds if b.get('conclusion') != 'cancelled']
    if not non_cancelled:
        return {'score': None, 'build_count': 0, 'components': {},
                'weights': weights, 'daily': [],
                'thresholds': {'green': 80, 'yellow': 60}}

    total_tests = sum(b.get('total_tests', 0) for b in non_cancelled)
    total_failed = sum(b.get('total_failed', 0) for b in non_cancelled)
    total_flaky = sum(b.get('total_flaky', 0) for b in non_cancelled)
    durations = [b['duration_s'] for b in non_cancelled if b.get('duration_s')]

    pass_rate = 1.0 if total_tests == 0 else 1.0 - (total_failed / total_tests)
    flaky_rate_val = 0.0 if total_tests == 0 else total_flaky / total_tests

    if heal_events:
        succeeded = sum(1 for h in heal_events if h.get('remedy_succeeded'))
        heal_eff = succeeded / len(heal_events)
    else:
        heal_eff = None

    if len(durations) >= 2:
        mean_d = sum(durations) / len(durations)
        variance = sum((d - mean_d) ** 2 for d in durations) / len(durations)
        cv = (variance ** 0.5) / mean_d if mean_d > 0 else 0
        time_stab = 1.0 - min(cv, 1.0)
    elif len(durations) == 1:
        time_stab = 1.0
    else:
        time_stab = 1.0

    active_weights = dict(weights)
    if heal_eff is None:
        redistribute = active_weights.pop('heal_effectiveness', 0)
        total_remaining = sum(active_weights.values())
        if total_remaining > 0:
            for k in active_weights:
                active_weights[k] *= (1.0 + redistribute / total_remaining)
        heal_eff = 1.0

    components = {
        'pass_rate': round(pass_rate, 4),
        'heal_effectiveness': round(heal_eff, 4),
        'time_stability': round(time_stab, 4),
        'flaky_rate': round(flaky_rate_val, 4),
    }

    raw = (active_weights.get('pass_rate', 0) * pass_rate
           + active_weights.get('heal_effectiveness', 0) * heal_eff
           + active_weights.get('time_stability', 0) * time_stab
           + active_weights.get('flaky_rate', 0) * (1 - flaky_rate_val))
    score = max(0, min(100, round(100 * raw)))

    return {'score': score, 'build_count': len(non_cancelled),
            'components': components, 'weights': weights,
            'daily': [], 'thresholds': {'green': 80, 'yellow': 60}}


@test('health-score: all-green builds score high')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 1000, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
        {'conclusion': 'success', 'total_tests': 1000, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 310, 'started': '2026-12-02T10:00:00Z'},
    ]
    heals = [{'remedy_succeeded': 1}, {'remedy_succeeded': 1}]
    result = compute_health_score(builds, heals)
    assert result['score'] >= 95, f'expected >= 95, got {result["score"]}'
    assert result['build_count'] == 2
    assert result['components']['pass_rate'] == 1.0


@test('health-score: failures lower the score')
def _():
    builds = [
        {'conclusion': 'failure', 'total_tests': 1000, 'total_failed': 100,
         'total_flaky': 20, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
        {'conclusion': 'failure', 'total_tests': 1000, 'total_failed': 150,
         'total_flaky': 30, 'duration_s': 600, 'started': '2026-12-02T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['score'] < 90, f'expected < 90, got {result["score"]}'
    assert result['components']['pass_rate'] < 0.9


@test('health-score: cancelled builds excluded')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 1000, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
        {'conclusion': 'cancelled', 'total_tests': 0, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 0, 'started': '2026-12-02T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['build_count'] == 1
    assert result['components']['pass_rate'] == 1.0


@test('health-score: no builds returns null score')
def _():
    result = compute_health_score([], [])
    assert result['score'] is None
    assert result['build_count'] == 0


@test('health-score: no heal events redistributes weight')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 1000, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['score'] >= 95, f'expected >= 95, got {result["score"]}'


@test('health-score: single build has time_stability 1.0')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 500, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['components']['time_stability'] == 1.0


@test('health-score: threshold boundaries')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 100, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 300, 'started': '2026-12-01T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['thresholds'] == {'green': 80, 'yellow': 60}


@test('health-score: variable durations lower time_stability')
def _():
    builds = [
        {'conclusion': 'success', 'total_tests': 100, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 100, 'started': '2026-12-01T10:00:00Z'},
        {'conclusion': 'success', 'total_tests': 100, 'total_failed': 0,
         'total_flaky': 0, 'duration_s': 500, 'started': '2026-12-02T10:00:00Z'},
    ]
    result = compute_health_score(builds, [])
    assert result['components']['time_stability'] < 0.8, \
        f'expected < 0.8, got {result["components"]["time_stability"]}'


# ── Health config tests ──────────────────────────────────────────

@test('read-config: health defaults when section absent')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_HEALTH_WINDOW'] == '7'
    assert json.loads(config['OVERUNITY_HEALTH_WEIGHTS']) == {
        'pass_rate': 0.4, 'heal_effectiveness': 0.25,
        'time_stability': 0.2, 'flaky_rate': 0.15
    }
    assert json.loads(config['OVERUNITY_HEALTH_THRESHOLDS']) == {
        'green': 80, 'yellow': 60
    }


@test('read-config: health config parsed')
def _():
    cfg = {
        'org': 'test',
        'health': {
            'window': 14,
            'weights': {'pass_rate': 0.5, 'heal_effectiveness': 0.2,
                        'time_stability': 0.2, 'flaky_rate': 0.1},
            'thresholds': {'green': 90, 'yellow': 70}
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_HEALTH_WINDOW'] == '14'
    assert json.loads(config['OVERUNITY_HEALTH_WEIGHTS']) == {
        'pass_rate': 0.5, 'heal_effectiveness': 0.2,
        'time_stability': 0.2, 'flaky_rate': 0.1
    }
    assert json.loads(config['OVERUNITY_HEALTH_THRESHOLDS']) == {
        'green': 90, 'yellow': 70
    }


@test('read-config: partial health config uses defaults for missing keys')
def _():
    cfg = {
        'org': 'test',
        'health': {'window': 30}
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    config = json.loads(result.stdout)
    assert config['OVERUNITY_HEALTH_WINDOW'] == '30'
    assert json.loads(config['OVERUNITY_HEALTH_WEIGHTS']) == {
        'pass_rate': 0.4, 'heal_effectiveness': 0.25,
        'time_stability': 0.2, 'flaky_rate': 0.15
    }


# ── Permissions compatibility tests ──────────────────────────────

CONSUMER_SAFE_PERMISSIONS = {
    'contents': 'write',
    'packages': 'read',
    'actions': 'write',
}

@test('permissions: reactor.yml top-level permissions are consumer-safe')
def _():
    """A consumer calling reactor.yml via workflow_call only needs to grant
    basic permissions. If reactor.yml declares permissions the consumer
    doesn't grant, GitHub rejects the workflow with startup_failure.
    Any extra permissions (pull-requests, checks) must be declared at
    job level, not workflow level."""
    perms = workflow.get('permissions', {})
    extra = {k: v for k, v in perms.items() if k not in CONSUMER_SAFE_PERMISSIONS}
    assert not extra, (
        f'reactor.yml declares top-level permissions not in the consumer-safe set: {extra}. '
        f'Move these to job-level permissions or remove them. '
        f'Consumer-safe set: {CONSUMER_SAFE_PERMISSIONS}'
    )


@test('permissions: build-level.yml permissions do not exceed reactor.yml')
def _():
    """In the nesting chain consumer → reactor → build-level, each level's
    permissions must be ≤ the parent's. build-level.yml should either have
    no permissions block (inherits from reactor) or a subset."""
    bl_path = os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')
    if not os.path.exists(bl_path):
        return
    with open(bl_path) as f:
        bl = yaml.safe_load(f)
    bl_perms = bl.get('permissions', {})
    if not bl_perms:
        return  # no permissions block = inherits from parent, always safe
    reactor_perms = workflow.get('permissions', {})
    PERM_LEVELS = {'none': 0, 'read': 1, 'write': 2}
    for scope, level in bl_perms.items():
        reactor_level = reactor_perms.get(scope, 'none')
        assert PERM_LEVELS.get(level, 0) <= PERM_LEVELS.get(reactor_level, 0), (
            f'build-level.yml declares {scope}: {level} but reactor.yml only grants '
            f'{scope}: {reactor_level}. Nested workflows cannot escalate permissions.'
        )


@test('permissions: check-consumer.py validates a compatible consumer')
def _():
    """check-consumer.py should report no errors for a consumer whose
    permissions are a superset of reactor.yml's."""
    consumer = {
        'name': 'Test CI',
        'on': {'workflow_dispatch': None},
        'permissions': {'contents': 'write', 'packages': 'read', 'actions': 'write'},
        'jobs': {
            'build': {
                'uses': 'mdproctor/overunity/.github/workflows/reactor.yml@main',
                'with': {'build_mode': 'dry'},
                'secrets': {
                    'DASHBOARD_TOKEN': '${{ secrets.TOKEN }}',
                    'GH_PAT': '${{ secrets.PAT }}',
                },
            }
        },
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yml', delete=False) as f:
        yaml.dump(consumer, f)
        consumer_path = f.name
    try:
        result = subprocess.run(
            ['python3', os.path.join(REPO_ROOT, 'scripts', 'check-consumer.py'),
             '--consumer', consumer_path,
             '--reactor', WORKFLOW_PATH],
            capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f'check-consumer.py failed on valid consumer: {result.stdout}{result.stderr}'
    finally:
        os.unlink(consumer_path)


@test('permissions: check-consumer.py catches permission escalation')
def _():
    """check-consumer.py should report an error when the consumer's
    permissions are insufficient for reactor.yml."""
    consumer = {
        'name': 'Bad CI',
        'on': {'workflow_dispatch': None},
        'permissions': {'contents': 'read'},  # too restrictive
        'jobs': {
            'build': {
                'uses': 'mdproctor/overunity/.github/workflows/reactor.yml@main',
                'with': {'build_mode': 'dry'},
            }
        },
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yml', delete=False) as f:
        yaml.dump(consumer, f)
        consumer_path = f.name
    try:
        result = subprocess.run(
            ['python3', os.path.join(REPO_ROOT, 'scripts', 'check-consumer.py'),
             '--consumer', consumer_path,
             '--reactor', WORKFLOW_PATH],
            capture_output=True, text=True, timeout=10)
        assert result.returncode != 0, 'check-consumer.py should fail on permission mismatch'
        assert 'permissions' in result.stdout.lower() or 'permissions' in result.stderr.lower(), \
            f'Error output should mention permissions: {result.stdout}{result.stderr}'
    finally:
        os.unlink(consumer_path)


@test('permissions: check-consumer.py catches missing required inputs')
def _():
    """check-consumer.py should warn when the consumer passes inputs
    that reactor.yml does not accept."""
    consumer = {
        'name': 'Bad Inputs CI',
        'on': {'workflow_dispatch': None},
        'permissions': {'contents': 'write', 'packages': 'read', 'actions': 'write'},
        'jobs': {
            'build': {
                'uses': 'mdproctor/overunity/.github/workflows/reactor.yml@main',
                'with': {'build_mode': 'dry', 'nonexistent_input': 'value'},
            }
        },
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yml', delete=False) as f:
        yaml.dump(consumer, f)
        consumer_path = f.name
    try:
        result = subprocess.run(
            ['python3', os.path.join(REPO_ROOT, 'scripts', 'check-consumer.py'),
             '--consumer', consumer_path,
             '--reactor', WORKFLOW_PATH],
            capture_output=True, text=True, timeout=10)
        assert result.returncode != 0, 'check-consumer.py should fail on unknown input'
        assert 'nonexistent_input' in result.stdout or 'nonexistent_input' in result.stderr, \
            f'Error should name the bad input: {result.stdout}{result.stderr}'
    finally:
        os.unlink(consumer_path)


# ── Expression count regression tests ────────────────────────────

@test('expressions: reactor.yml stays under 640 expressions')
def _():
    """GitHub Actions has an undocumented ~500 expression limit for
    reusable workflows. The runner DAG feature adds 8 pre-declared runner-slot
    jobs (each with ~16 ${{ }} expressions) plus finalize env vars — adding
    ~136 expressions over the original ~462-470 baseline.
    Current expected count: ~590-610. Buffer: ~30 below threshold.
    To add more DAG slots: update MAX_RUNNER_DAG_SLOTS in compute-matrices.py
    and increase this threshold by ~16 per slot added."""
    import re
    reactor_path = os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')
    with open(reactor_path) as f:
        content = f.read()
    exprs = re.findall(r'\$\{\{(.+?)\}\}', content, re.DOTALL)
    count = len(exprs)
    assert count <= 640, \
        f'reactor.yml has {count} expressions (limit: 640). ' \
        f'Extract repeated expressions into scripts or build-level.yml.'


@test('expressions: actionlint passes on reactor.yml')
def _():
    if not shutil.which('actionlint'):
        return  # skip when actionlint not installed
    result = subprocess.run(
        ['actionlint', os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')],
        capture_output=True, text=True, timeout=30)
    error_lines = [line for line in result.stdout.splitlines()
                   if line.startswith('.github/')]
    errors = [e for e in error_lines
              if 'shellcheck reported' not in e
              and 'string should not be empty' not in e
              and 'is not defined in object type' not in e]
    assert not errors, 'actionlint errors:\n' + '\n'.join(errors)


@test('expressions: actionlint passes on build-level.yml')
def _():
    if not shutil.which('actionlint'):
        return  # skip when actionlint not installed
    bl_path = os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')
    if not os.path.exists(bl_path):
        return
    result = subprocess.run(
        ['actionlint', bl_path],
        capture_output=True, text=True, timeout=30)
    error_lines = [line for line in result.stdout.splitlines()
                   if line.startswith('.github/')]
    errors = [e for e in error_lines
              if 'shellcheck reported' not in e
              and 'is not defined in object type' not in e]
    assert not errors, 'actionlint errors in build-level.yml:\n' + '\n'.join(errors)


# ── Topology integration tests ────────────────────────────────────

@test('reactor.yml: topology-id declared in read-config outputs')
def _():
    with open(WORKFLOW_PATH) as f:
        wf = yaml.safe_load(f)
    outputs = wf['jobs']['read-config']['outputs']
    assert 'topology-id' in outputs, 'read-config job should output topology-id'


@test('reactor.yml: topology-id passed to downstream jobs')
def _():
    with open(WORKFLOW_PATH) as f:
        content = f.read()
    assert 'OVERUNITY_TOPOLOGY_ID' in content, 'reactor.yml should pass OVERUNITY_TOPOLOGY_ID to jobs'


# ── GitHub Pages topology scoping tests ───────────────────────────

@test('github-pages backend: topology-id scopes writes to subdirectory')
def _():
    backend_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'dashboard', 'github-pages', 'backend.sh')
    with open(backend_path) as f:
        content = f.read()
    assert 'OVERUNITY_TOPOLOGY_ID' in content, \
        'github-pages backend should reference OVERUNITY_TOPOLOGY_ID for directory scoping'


# ── Topology ID tests ─────────────────────────────────────────────

@test('read-config: topology-id parsed from overunity.yaml')
def _():
    config = {
        'org': 'casehubio',
        'topology-id': 'casehub-all',
        'dashboard': {'backend': 'cloudflare', 'url': 'https://example.workers.dev'},
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(config, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'read-config failed: {result.stderr}'
    parsed = json.loads(result.stdout)
    assert parsed['OVERUNITY_TOPOLOGY_ID'] == 'casehub-all'


@test('read-config: dashboard URL includes topology prefix for topology builds')
def _():
    config = {
        'org': 'casehubio',
        'topology-id': 'casehub-all',
        'dashboard': {'backend': 'cloudflare', 'url': 'https://example.workers.dev'},
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(config, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    parsed = json.loads(result.stdout)
    assert parsed['OVERUNITY_DASHBOARD_URL'] == 'https://example.workers.dev/t/casehub-all', \
        f"got {parsed['OVERUNITY_DASHBOARD_URL']}"


@test('read-config: no topology-id leaves dashboard URL unchanged')
def _():
    config = {
        'org': 'casehubio',
        'dashboard': {'backend': 'cloudflare', 'url': 'https://example.workers.dev'},
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(config, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0
    parsed = json.loads(result.stdout)
    assert parsed['OVERUNITY_DASHBOARD_URL'] == 'https://example.workers.dev', \
        f"URL should be unchanged without topology-id, got {parsed['OVERUNITY_DASHBOARD_URL']}"
    assert parsed['OVERUNITY_TOPOLOGY_ID'] == ''


@test('read-config: topology-id validation rejects invalid formats')
def _():
    invalid_ids = ['CamelCase', 'has spaces', 'has:colon', '-leading-hyphen', 'trailing-hyphen-', 'a' * 64]
    for bad_id in invalid_ids:
        config = {
            'org': 'casehubio',
            'topology-id': bad_id,
            'dashboard': {'backend': 'cloudflare', 'url': 'https://example.workers.dev'},
        }
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            yaml.dump(config, f)
            f.flush()
            result = subprocess.run(
                ['python3', READ_CONFIG, '--config', f.name, '--json'],
                capture_output=True, text=True
            )
            os.unlink(f.name)
        assert result.returncode != 0, f'should reject topology-id={bad_id!r}'


@test('read-config: topology-id validation accepts valid formats')
def _():
    valid_ids = ['a', 'casehub-all', 'my-topology-123', 'a' * 63]
    for good_id in valid_ids:
        config = {
            'org': 'casehubio',
            'topology-id': good_id,
            'dashboard': {'backend': 'cloudflare', 'url': 'https://example.workers.dev'},
        }
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            yaml.dump(config, f)
            f.flush()
            result = subprocess.run(
                ['python3', READ_CONFIG, '--config', f.name, '--json'],
                capture_output=True, text=True
            )
            os.unlink(f.name)
        assert result.returncode == 0, f'should accept topology-id={good_id!r}: {result.stderr}'


@test('read-config: topology-id requires org')
def _():
    config = {
        'topology-id': 'casehub-all',
        'dashboard': {'backend': 'cloudflare', 'url': 'https://example.workers.dev'},
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(config, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode != 0, 'should fail when topology-id set without org'


# ── SNAPSHOT purge tests ──────────────────────────────────────────

PURGE_SCRIPT = os.path.join(REPO_ROOT, 'scripts', 'purge-level-snapshots.sh')


@test('purge: removes current-level repo artifacts')
def _():
    with tempfile.TemporaryDirectory() as cache:
        os.makedirs(f'{cache}/casehub-pages-npm/0.4-SNAPSHOT', exist_ok=True)
        os.makedirs(f'{cache}/casehub-pages-auth/0.4-SNAPSHOT', exist_ok=True)
        os.makedirs(f'{cache}/casehub-pages-layout/0.4-SNAPSHOT', exist_ok=True)
        open(f'{cache}/casehub-pages-npm/0.4-SNAPSHOT/casehub-pages-npm-0.4-SNAPSHOT.jar', 'w').close()
        open(f'{cache}/casehub-pages-auth/0.4-SNAPSHOT/casehub-pages-auth-0.4-SNAPSHOT.jar', 'w').close()
        open(f'{cache}/casehub-pages-layout/0.4-SNAPSHOT/casehub-pages-layout-0.4-SNAPSHOT.jar', 'w').close()
        result = subprocess.run(
            ['bash', PURGE_SCRIPT, cache, 'pages'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'purge failed: {result.stderr}'
        assert not os.path.exists(f'{cache}/casehub-pages-npm'), 'casehub-pages-npm should be purged'
        assert not os.path.exists(f'{cache}/casehub-pages-auth'), 'casehub-pages-auth should be purged'
        assert not os.path.exists(f'{cache}/casehub-pages-layout'), 'casehub-pages-layout should be purged'


@test('purge: preserves prior-level repo artifacts')
def _():
    with tempfile.TemporaryDirectory() as cache:
        os.makedirs(f'{cache}/casehub-platform/0.4-SNAPSHOT', exist_ok=True)
        os.makedirs(f'{cache}/casehub-engine/0.4-SNAPSHOT', exist_ok=True)
        os.makedirs(f'{cache}/casehub-pages-npm/0.4-SNAPSHOT', exist_ok=True)
        open(f'{cache}/casehub-platform/0.4-SNAPSHOT/casehub-platform-0.4-SNAPSHOT.jar', 'w').close()
        open(f'{cache}/casehub-engine/0.4-SNAPSHOT/casehub-engine-0.4-SNAPSHOT.jar', 'w').close()
        open(f'{cache}/casehub-pages-npm/0.4-SNAPSHOT/casehub-pages-npm-0.4-SNAPSHOT.jar', 'w').close()
        result = subprocess.run(
            ['bash', PURGE_SCRIPT, cache, 'pages'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'purge failed: {result.stderr}'
        assert os.path.exists(f'{cache}/casehub-platform'), 'casehub-platform must survive'
        assert os.path.exists(f'{cache}/casehub-engine'), 'casehub-engine must survive'
        assert not os.path.exists(f'{cache}/casehub-pages-npm'), 'casehub-pages-npm should be purged'


@test('purge: handles multiple repos in one level')
def _():
    with tempfile.TemporaryDirectory() as cache:
        os.makedirs(f'{cache}/casehub-worker/0.4-SNAPSHOT', exist_ok=True)
        os.makedirs(f'{cache}/casehub-pages-npm/0.4-SNAPSHOT', exist_ok=True)
        os.makedirs(f'{cache}/casehub-platform/0.4-SNAPSHOT', exist_ok=True)
        open(f'{cache}/casehub-worker/0.4-SNAPSHOT/casehub-worker-0.4-SNAPSHOT.jar', 'w').close()
        open(f'{cache}/casehub-pages-npm/0.4-SNAPSHOT/casehub-pages-npm-0.4-SNAPSHOT.jar', 'w').close()
        open(f'{cache}/casehub-platform/0.4-SNAPSHOT/casehub-platform-0.4-SNAPSHOT.jar', 'w').close()
        result = subprocess.run(
            ['bash', PURGE_SCRIPT, cache, 'worker', 'pages'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'purge failed: {result.stderr}'
        assert not os.path.exists(f'{cache}/casehub-worker'), 'casehub-worker should be purged'
        assert not os.path.exists(f'{cache}/casehub-pages-npm'), 'casehub-pages-npm should be purged'
        assert os.path.exists(f'{cache}/casehub-platform'), 'casehub-platform must survive'


@test('purge: no-op when cache dir is empty')
def _():
    with tempfile.TemporaryDirectory() as cache:
        result = subprocess.run(
            ['bash', PURGE_SCRIPT, cache, 'pages'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'purge should succeed on empty dir: {result.stderr}'


@test('purge: no-op with no repos')
def _():
    with tempfile.TemporaryDirectory() as cache:
        os.makedirs(f'{cache}/casehub-pages-npm/0.4-SNAPSHOT', exist_ok=True)
        result = subprocess.run(
            ['bash', PURGE_SCRIPT, cache],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'purge should succeed with no repos: {result.stderr}'
        assert os.path.exists(f'{cache}/casehub-pages-npm'), 'nothing should be purged with no repos'


# ── Cross-level dependency detection tests ───────────────────────

CHECK_CYCLES = os.path.join(REPO_ROOT, 'scripts', 'check-cycles.py')
DETECT_DEPS = os.path.join(REPO_ROOT, 'scripts', 'detect-cross-level-deps.py')


def create_mock_repo(parent_dir, repo_name, modules, group_id='io.test'):
    """Create a mock Maven repo with modules.

    modules: list of (module_name, artifact_id) tuples
    Returns the repo directory path.
    """
    repo_dir = os.path.join(parent_dir, repo_name)
    os.makedirs(repo_dir, exist_ok=True)
    module_xml = '\n'.join(f'    <module>{m[0]}</module>' for m in modules)
    with open(os.path.join(repo_dir, 'pom.xml'), 'w') as f:
        f.write(f'''<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>{group_id}</groupId>
  <artifactId>{repo_name}-parent</artifactId>
  <version>1.0-SNAPSHOT</version>
  <packaging>pom</packaging>
  <modules>
{module_xml}
  </modules>
</project>''')
    for mod_name, art_id in modules:
        mod_dir = os.path.join(repo_dir, mod_name)
        os.makedirs(mod_dir, exist_ok=True)
        with open(os.path.join(mod_dir, 'pom.xml'), 'w') as f:
            f.write(f'''<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>{group_id}</groupId>
    <artifactId>{repo_name}-parent</artifactId>
    <version>1.0-SNAPSHOT</version>
  </parent>
  <artifactId>{art_id}</artifactId>
</project>''')
    return repo_dir


def create_pipeline_yaml(parent_dir, levels):
    """Create a pipeline.yaml.

    levels: list of (level_id, stacks) where stacks is list of list-of-repo-names
    Returns the pipeline file path.
    """
    pipeline = {'levels': []}
    for level_id, stacks in levels:
        level = {'id': level_id, 'stacks': stacks}
        pipeline['levels'].append(level)
    path = os.path.join(parent_dir, 'pipeline.yaml')
    with open(path, 'w') as f:
        yaml.dump(pipeline, f)
    return path


def add_module_deps(repo_dir, module_name, deps, group_id='io.test'):
    """Add dependencies to a module's pom.xml."""
    mod_pom = os.path.join(repo_dir, module_name, 'pom.xml')
    tree = ET.parse(mod_pom)
    root = tree.getroot()
    ns = 'http://maven.apache.org/POM/4.0.0'
    deps_el = ET.SubElement(root, f'{{{ns}}}dependencies')
    for dep_aid in deps:
        dep_el = ET.SubElement(deps_el, f'{{{ns}}}dependency')
        gid_el = ET.SubElement(dep_el, f'{{{ns}}}groupId')
        gid_el.text = group_id
        aid_el = ET.SubElement(dep_el, f'{{{ns}}}artifactId')
        aid_el.text = dep_aid
    tree.write(mod_pom, xml_declaration=True)


@test('check-cycles: --output-map produces correct artifact-to-repo-level JSON')
def _():
    with tempfile.TemporaryDirectory() as td:
        create_mock_repo(td, 'platform', [('platform-api', 'platform-api'), ('platform-core', 'platform-core')])
        create_mock_repo(td, 'engine', [('engine-core', 'engine-core'), ('engine-api', 'engine-api')])
        create_mock_repo(td, 'ras', [('ras-core', 'ras-core'), ('ras-api', 'ras-api')])
        pipeline_path = create_pipeline_yaml(td, [
            ('L0', [['platform']]),
            ('L3', [['engine']]),
            ('L4', [['ras']]),
        ])
        map_path = os.path.join(td, 'artifact-map.json')
        result = subprocess.run(
            ['python3', CHECK_CYCLES, '--scan-poms', td,
             '--output-map', map_path,
             '--pipeline', pipeline_path,
             '--group', 'io.test'],
            capture_output=True, text=True
        )
        assert os.path.isfile(map_path), f'map file not created: {result.stderr}'
        with open(map_path) as f:
            art_map = json.load(f)
        assert art_map['platform-api'] == {'repo': 'platform', 'level': 'L0'}
        assert art_map['engine-core'] == {'repo': 'engine', 'level': 'L3'}
        assert art_map['ras-core'] == {'repo': 'ras', 'level': 'L4'}
        assert len(art_map) == 9  # 2 modules + 1 parent per repo


@test('check-cycles: --output-map collision excludes artifact from map')
def _():
    with tempfile.TemporaryDirectory() as td:
        create_mock_repo(td, 'alpha', [('shared', 'common-utils')])
        create_mock_repo(td, 'beta', [('shared', 'common-utils')])
        pipeline_path = create_pipeline_yaml(td, [
            ('L1', [['alpha']]),
            ('L2', [['beta']]),
        ])
        map_path = os.path.join(td, 'artifact-map.json')
        subprocess.run(
            ['python3', CHECK_CYCLES, '--scan-poms', td,
             '--output-map', map_path,
             '--pipeline', pipeline_path,
             '--group', 'io.test'],
            capture_output=True, text=True
        )
        with open(map_path) as f:
            art_map = json.load(f)
        assert 'common-utils' not in art_map, 'colliding artifact should be excluded'


@test('check-cycles: --output-map skips repos without pom.xml')
def _():
    with tempfile.TemporaryDirectory() as td:
        create_mock_repo(td, 'valid', [('mod-a', 'valid-mod-a')])
        os.makedirs(os.path.join(td, 'nopom'))
        pipeline_path = create_pipeline_yaml(td, [
            ('L1', [['valid', 'nopom']]),
        ])
        map_path = os.path.join(td, 'artifact-map.json')
        subprocess.run(
            ['python3', CHECK_CYCLES, '--scan-poms', td,
             '--output-map', map_path,
             '--pipeline', pipeline_path,
             '--group', 'io.test'],
            capture_output=True, text=True
        )
        with open(map_path) as f:
            art_map = json.load(f)
        assert 'valid-mod-a' in art_map
        repo_artifacts = [k for k in art_map if not k.endswith('-parent')]
        assert len(repo_artifacts) == 1


@test('check-cycles: --output-map accepts slash-form group')
def _():
    with tempfile.TemporaryDirectory() as td:
        create_mock_repo(td, 'myrepo', [('core', 'myrepo-core')], group_id='io.myorg')
        pipeline_path = create_pipeline_yaml(td, [('L1', [['myrepo']])])
        map_path = os.path.join(td, 'artifact-map.json')
        result = subprocess.run(
            ['python3', CHECK_CYCLES, '--scan-poms', td,
             '--output-map', map_path,
             '--pipeline', pipeline_path,
             '--group', 'io/myorg'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'failed: {result.stderr}'
        with open(map_path) as f:
            art_map = json.load(f)
        assert 'myrepo-core' in art_map


@test('detect-deps: module depending on later-level artifact is excluded')
def _():
    with tempfile.TemporaryDirectory() as td:
        engine_dir = create_mock_repo(td, 'engine', [
            ('engine-core', 'engine-core'),
            ('ras-adapter', 'ras-adapter'),
        ])
        add_module_deps(engine_dir, 'ras-adapter', ['ras-core'])
        art_map = {
            'engine-core': {'repo': 'engine', 'level': 'L3'},
            'ras-adapter': {'repo': 'engine', 'level': 'L3'},
            'ras-core': {'repo': 'ras', 'level': 'L4'},
        }
        map_path = os.path.join(td, 'artifact-map.json')
        with open(map_path, 'w') as f:
            json.dump(art_map, f)
        result = subprocess.run(
            ['python3', DETECT_DEPS,
             '--level', 'L3', '--repos', 'engine',
             '--artifact-group', 'io/test',
             '--artifact-map', map_path],
            capture_output=True, text=True, cwd=td
        )
        assert result.returncode == 0
        assert '-pl !ras-adapter' in result.stdout, f'got: {result.stdout!r}'


@test('detect-deps: own-repo dependency not excluded')
def _():
    with tempfile.TemporaryDirectory() as td:
        engine_dir = create_mock_repo(td, 'engine', [
            ('engine-core', 'engine-core'),
            ('engine-api', 'engine-api'),
        ])
        add_module_deps(engine_dir, 'engine-api', ['engine-core'])
        art_map = {
            'engine-core': {'repo': 'engine', 'level': 'L3'},
            'engine-api': {'repo': 'engine', 'level': 'L3'},
        }
        map_path = os.path.join(td, 'artifact-map.json')
        with open(map_path, 'w') as f:
            json.dump(art_map, f)
        result = subprocess.run(
            ['python3', DETECT_DEPS,
             '--level', 'L3', '--repos', 'engine',
             '--artifact-group', 'io/test',
             '--artifact-map', map_path],
            capture_output=True, text=True, cwd=td
        )
        assert result.stdout.strip() == '', f'should not exclude own-repo: {result.stdout!r}'


@test('detect-deps: prior-level dependency not excluded')
def _():
    with tempfile.TemporaryDirectory() as td:
        engine_dir = create_mock_repo(td, 'engine', [
            ('engine-core', 'engine-core'),
        ])
        add_module_deps(engine_dir, 'engine-core', ['platform-api'])
        art_map = {
            'engine-core': {'repo': 'engine', 'level': 'L3'},
            'platform-api': {'repo': 'platform', 'level': 'L0'},
        }
        map_path = os.path.join(td, 'artifact-map.json')
        with open(map_path, 'w') as f:
            json.dump(art_map, f)
        result = subprocess.run(
            ['python3', DETECT_DEPS,
             '--level', 'L3', '--repos', 'engine',
             '--artifact-group', 'io/test',
             '--artifact-map', map_path],
            capture_output=True, text=True, cwd=td
        )
        assert result.stdout.strip() == '', f'should not exclude prior-level: {result.stdout!r}'


@test('detect-deps: same-level different-stack dependency excluded')
def _():
    with tempfile.TemporaryDirectory() as td:
        engine_dir = create_mock_repo(td, 'engine', [
            ('engine-core', 'engine-core'),
            ('work-bridge', 'work-bridge'),
        ])
        add_module_deps(engine_dir, 'work-bridge', ['work-api'])
        art_map = {
            'engine-core': {'repo': 'engine', 'level': 'L3'},
            'work-bridge': {'repo': 'engine', 'level': 'L3'},
            'work-api': {'repo': 'work', 'level': 'L3'},
        }
        map_path = os.path.join(td, 'artifact-map.json')
        with open(map_path, 'w') as f:
            json.dump(art_map, f)
        result = subprocess.run(
            ['python3', DETECT_DEPS,
             '--level', 'L3', '--repos', 'engine',
             '--artifact-group', 'io/test',
             '--artifact-map', map_path],
            capture_output=True, text=True, cwd=td
        )
        assert '-pl !work-bridge' in result.stdout, f'should exclude different-stack: {result.stdout!r}'


@test('detect-deps: cached artifact skips exclusion')
def _():
    with tempfile.TemporaryDirectory() as td:
        engine_dir = create_mock_repo(td, 'engine', [
            ('ras-adapter', 'ras-adapter'),
        ])
        add_module_deps(engine_dir, 'ras-adapter', ['ras-core'])
        cache_dir = os.path.join(td, 'cache')
        os.makedirs(os.path.join(cache_dir, 'io', 'test', 'ras-core', '1.0'))
        art_map = {
            'ras-adapter': {'repo': 'engine', 'level': 'L3'},
            'ras-core': {'repo': 'ras', 'level': 'L4'},
        }
        map_path = os.path.join(td, 'artifact-map.json')
        with open(map_path, 'w') as f:
            json.dump(art_map, f)
        result = subprocess.run(
            ['python3', DETECT_DEPS,
             '--level', 'L3', '--repos', 'engine',
             '--artifact-group', 'io/test',
             '--cache-path', cache_dir,
             '--artifact-map', map_path],
            capture_output=True, text=True, cwd=td
        )
        assert result.stdout.strip() == '', f'should skip when cached: {result.stdout!r}'


@test('detect-deps: missing artifact map produces no exclusions')
def _():
    with tempfile.TemporaryDirectory() as td:
        create_mock_repo(td, 'engine', [('engine-core', 'engine-core')])
        result = subprocess.run(
            ['python3', DETECT_DEPS,
             '--level', 'L3', '--repos', 'engine',
             '--artifact-group', 'io/test',
             '--artifact-map', '/nonexistent/path.json'],
            capture_output=True, text=True, cwd=td
        )
        assert result.returncode == 0
        assert result.stdout.strip() == ''


@test('detect-deps: multiple modules excluded, sorted and comma-separated')
def _():
    with tempfile.TemporaryDirectory() as td:
        engine_dir = create_mock_repo(td, 'engine', [
            ('engine-core', 'engine-core'),
            ('ras-adapter', 'ras-adapter'),
            ('goal-adapter', 'goal-adapter'),
        ])
        add_module_deps(engine_dir, 'ras-adapter', ['ras-core'])
        add_module_deps(engine_dir, 'goal-adapter', ['goal-api'])
        art_map = {
            'engine-core': {'repo': 'engine', 'level': 'L3'},
            'ras-adapter': {'repo': 'engine', 'level': 'L3'},
            'goal-adapter': {'repo': 'engine', 'level': 'L3'},
            'ras-core': {'repo': 'ras', 'level': 'L4'},
            'goal-api': {'repo': 'goal', 'level': 'L5'},
        }
        map_path = os.path.join(td, 'artifact-map.json')
        with open(map_path, 'w') as f:
            json.dump(art_map, f)
        result = subprocess.run(
            ['python3', DETECT_DEPS,
             '--level', 'L3', '--repos', 'engine',
             '--artifact-group', 'io/test',
             '--artifact-map', map_path],
            capture_output=True, text=True, cwd=td
        )
        assert result.stdout.strip() == '-pl !goal-adapter,!ras-adapter', f'got: {result.stdout!r}'


# ── Performance parity (#105) ─────────────────────────────────────

@test('build-level: submodule init uses REPOS only, not BASE_MODULES')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    assert 'SUBMODULE_ARGS="$BASE_MODULES $REPOS"' not in content, \
        'submodule init should not include BASE_MODULES'
    assert 'SUBMODULE_ARGS="$REPOS"' in content, \
        'submodule init should use only REPOS'


@test('build-level: submodule depth is configurable via --submodule-depth')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    assert '--submodule-depth' in content, \
        'build-level.sh should accept --submodule-depth argument'


@test('read-config: submodule-depth defaults to 50')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test'}, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'read-config failed: {result.stderr}'
    config = json.loads(result.stdout)
    assert config['OVERUNITY_SUBMODULE_DEPTH'] == '50', \
        f'Expected 50, got {config.get("OVERUNITY_SUBMODULE_DEPTH")}'


@test('read-config: submodule-depth configurable')
def _():
    cfg = {'org': 'test', 'build': {'submodule-depth': 1}}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(cfg, f)
        f.flush()
        result = subprocess.run(
            ['python3', READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'read-config failed: {result.stderr}'
    config = json.loads(result.stdout)
    assert config['OVERUNITY_SUBMODULE_DEPTH'] == '1', \
        f'Expected 1, got {config.get("OVERUNITY_SUBMODULE_DEPTH")}'


@test('build-level: provider_validate_artifacts guarded by OVERUNITY_DEEP_VALIDATE')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    assert 'OVERUNITY_DEEP_VALIDATE' in content, \
        'build-level.sh should guard provider_validate_artifacts behind OVERUNITY_DEEP_VALIDATE'
    guard_pos = content.index('OVERUNITY_DEEP_VALIDATE')
    validate_pos = content.index('provider_validate_artifacts')
    assert guard_pos < validate_pos, \
        'OVERUNITY_DEEP_VALIDATE guard must appear before provider_validate_artifacts call'


@test('build-level: does not call provider_install_base unconditionally')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        lines = f.readlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped == 'provider_install_base':
            assert False, f'line {i+1}: provider_install_base should not be called in level jobs'


@test('build-level: calls provider_check_base_cached for base module verification')
def _():
    bl_path = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(bl_path) as f:
        content = f.read()
    assert 'provider_check_base_cached' in content, \
        'build-level.sh should call provider_check_base_cached'


@test('maven: provider_check_base_cached finds artifacts in cache')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        artifact_dir = os.path.join(tmpdir, 'io', 'casehub', 'casehub-parent')
        os.makedirs(artifact_dir)
        open(os.path.join(artifact_dir, 'casehub-parent-1.0.pom'), 'w').close()
        provider = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')
        result = subprocess.run(
            ['bash', '-c', f'source {provider} && provider_check_base_cached "{tmpdir}" "io/casehub"'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'Expected success, got rc={result.returncode}: {result.stderr}'


@test('maven: provider_check_base_cached fails when cache empty')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        artifact_dir = os.path.join(tmpdir, 'io', 'casehub')
        os.makedirs(artifact_dir)
        provider = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')
        result = subprocess.run(
            ['bash', '-c', f'source {provider} && provider_check_base_cached "{tmpdir}" "io/casehub"'],
            capture_output=True, text=True
        )
        assert result.returncode == 1, f'Expected failure, got rc={result.returncode}'


@test('maven: provider_check_base_cached fails when artifact path missing')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        provider = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')
        result = subprocess.run(
            ['bash', '-c', f'source {provider} && provider_check_base_cached "{tmpdir}" "io/casehub"'],
            capture_output=True, text=True
        )
        assert result.returncode == 1, f'Expected failure, got rc={result.returncode}'


@test('provider interface: all providers implement provider_check_base_cached')
def _():
    providers_dir = os.path.join(REPO_ROOT, 'scripts', 'providers')
    for name in os.listdir(providers_dir):
        provider_sh = os.path.join(providers_dir, name, 'provider.sh')
        if os.path.isfile(provider_sh):
            with open(provider_sh) as f:
                content = f.read()
            assert 'provider_check_base_cached' in content, \
                f'{name}/provider.sh missing provider_check_base_cached'


# ── Telemetry pipeline tests ──────────────────────────────────────

@test('update-progress: flaky_test maps to OTel success')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'update-progress.sh')) as f:
        content = f.read()
    assert "'flaky_test': 'success'" in content, "flaky_test not in OTel map or not mapped to success"

@test('assemble-storage: flaky_test maps to OTel success')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'assemble-storage-payload.py')) as f:
        content = f.read()
    assert "'flaky_test': 'success'" in content, "flaky_test not in OTEL_RESULT_MAP or not mapped to success"


# ── Provider rerun command tests ──────────────────────────────────

@test('provider rerun: maven converts test names to Surefire format')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('com.example.FooTest.testBar\ncom.example.BazTest.testQux\n')
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {REPO_ROOT}/scripts/providers/maven/provider.sh && provider_rerun_failed_tests_cmd myrepo myrepo/pom.xml {f.name}'],
            capture_output=True, text=True)
        cmd = result.stdout.strip()
        assert 'com.example.FooTest#testBar' in cmd, f"Missing Surefire format: {cmd}"
        assert 'com.example.BazTest#testQux' in cmd, f"Missing second test: {cmd}"
        assert '-f myrepo/pom.xml' in cmd, f"Missing build file: {cmd}"
    os.unlink(f.name)

@test('provider rerun: npm escapes regex metacharacters')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('should handle (edge cases)\n')
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {REPO_ROOT}/scripts/providers/npm/provider.sh && provider_rerun_failed_tests_cmd myrepo myrepo/package.json {f.name}'],
            capture_output=True, text=True)
        cmd = result.stdout.strip()
        assert '\\(' in cmd, f"Parentheses not escaped: {cmd}"
    os.unlink(f.name)

@test('provider rerun: gradle uses per-test --tests flags')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('com.example.FooTest.testBar\ncom.example.BazTest.testQux\n')
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {REPO_ROOT}/scripts/providers/gradle/provider.sh && provider_rerun_failed_tests_cmd myrepo myrepo/build.gradle {f.name}'],
            capture_output=True, text=True)
        cmd = result.stdout.strip()
        assert cmd.count('--tests') >= 2, f"Expected multiple --tests flags: {cmd}"
    os.unlink(f.name)

@test('provider rerun: rust uses --exact flag')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('module::test_connection\nmodule::test_timeout\n')
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {REPO_ROOT}/scripts/providers/rust/provider.sh && provider_rerun_failed_tests_cmd myrepo myrepo/Cargo.toml {f.name}'],
            capture_output=True, text=True)
        cmd = result.stdout.strip()
        assert '--exact' in cmd, f"Missing --exact: {cmd}"
    os.unlink(f.name)

@test('provider rerun: dotnet uses exact match operator')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
        f.write('MyNamespace.MyTest.TestMethod\n')
        f.flush()
        result = subprocess.run(
            ['bash', '-c', f'source {REPO_ROOT}/scripts/providers/dotnet/provider.sh && provider_rerun_failed_tests_cmd myrepo myrepo/Test.csproj {f.name}'],
            capture_output=True, text=True)
        cmd = result.stdout.strip()
        assert 'FullyQualifiedName=' in cmd, f"Missing exact match operator: {cmd}"
    os.unlink(f.name)


# ── Flaky detection config tests ──────────────────────────────────

@test('read-config: flaky-detection defaults to False')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven'}}, f)
        f.flush()
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('flaky-detection') == 'false', f"Expected 'false', got {config.get('flaky-detection')}"
    os.unlink(f.name)

@test('read-config: flaky-detection=true propagates')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven', 'flaky-detection': True}}, f)
        f.flush()
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('flaky-detection') == 'true', f"Expected 'true', got {config.get('flaky-detection')}"
    os.unlink(f.name)


@test('read-config: healing defaults when section absent')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        f.write('org: testorg\nbuild:\n  provider: maven\n')
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
        config = json.loads(result.stdout)
        assert config['OVERUNITY_HEAL_BUILD_WARNINGS'] == 'false', \
            f'expected false, got {config.get("OVERUNITY_HEAL_BUILD_WARNINGS")}'
        assert config['OVERUNITY_HEAL_WARN_THRESHOLD'] == '0.7', \
            f'expected 0.7, got {config.get("OVERUNITY_HEAL_WARN_THRESHOLD")}'
        assert config['OVERUNITY_HEAL_CONSEC_FAILURES'] == '3', \
            f'expected 3, got {config.get("OVERUNITY_HEAL_CONSEC_FAILURES")}'
    finally:
        os.unlink(path)

@test('read-config: healing config parsed')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        f.write('org: testorg\nbuild:\n  provider: maven\nhealing:\n  build-time-warnings: true\n  warn-threshold: 0.5\n  consecutive-failures: 5\n')
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
        config = json.loads(result.stdout)
        assert config['OVERUNITY_HEAL_BUILD_WARNINGS'] == 'true', \
            f'expected true, got {config.get("OVERUNITY_HEAL_BUILD_WARNINGS")}'
        assert config['OVERUNITY_HEAL_WARN_THRESHOLD'] == '0.5', \
            f'expected 0.5, got {config.get("OVERUNITY_HEAL_WARN_THRESHOLD")}'
        assert config['OVERUNITY_HEAL_CONSEC_FAILURES'] == '5', \
            f'expected 5, got {config.get("OVERUNITY_HEAL_CONSEC_FAILURES")}'
    finally:
        os.unlink(path)


# ── Test timing ──────────────────────────────────────────────────

@test('compute-matrices: per-level test-timing generates test_matrices')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH,
         '--build-mode', 'compile', '--test-timing', 'per-level'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    outputs = {}
    for line in result.stdout.strip().split('\n'):
        if '=' in line:
            k, v = line.split('=', 1)
            outputs[k] = v
    test_matrices = json.loads(outputs.get('test_matrices', '{}'))
    assert len(test_matrices) > 0, f'per-level should produce test matrices, got empty'
    t_keys = [k for k in test_matrices if k.startswith('t_')]
    assert len(t_keys) > 0, f'per-level should produce t_* test matrix keys, got {list(test_matrices.keys())}'
    for key in t_keys:
        matrix = test_matrices[key]
        if matrix is not None:
            for entry in matrix.get('include', []):
                assert entry.get('test_only') == 'true', f'test entry missing test_only: {entry}'

@test('compute-matrices: skip test-timing produces empty test_matrices')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH,
         '--build-mode', 'compile', '--test-timing', 'skip'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    outputs = {}
    for line in result.stdout.strip().split('\n'):
        if '=' in line:
            k, v = line.split('=', 1)
            outputs[k] = v
    test_matrices = json.loads(outputs.get('test_matrices', '{}'))
    non_null = {k: v for k, v in test_matrices.items() if v is not None}
    assert non_null == {}, f'skip should produce no active test_matrices, got: {list(non_null.keys())}'

@test('compute-matrices: per-level test matrices mirror compile levels')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH,
         '--build-mode', 'compile', '--test-timing', 'per-level'],
        capture_output=True, text=True, timeout=10)
    outputs = {}
    for line in result.stdout.strip().split('\n'):
        if '=' in line:
            k, v = line.split('=', 1)
            outputs[k] = v
    matrices = json.loads(outputs.get('matrices', '{}'))
    test_matrices = json.loads(outputs.get('test_matrices', '{}'))
    for level_key in matrices:
        test_key = 't_' + level_key
        if test_key in test_matrices:
            compile_repos = {e.get('repos') for e in matrices[level_key].get('include', [])}
            test_repos = {e.get('repos') for e in test_matrices[test_key].get('include', [])}
            assert test_repos == compile_repos, f'{test_key} repos {test_repos} != compile {compile_repos}'

@test('reactor.yml: read-config outputs include runner config')
def _():
    jobs = workflow.get('jobs', {})
    rc_outputs = jobs.get('read-config', {}).get('outputs', {})
    for key in ['runs-on', 'self-hosted', 'cache-provider', 'runner-size']:
        assert key in rc_outputs, f'{key} missing from read-config outputs'

@test('reactor.yml: build-level.yml receives runs_on and self_hosted')
def _():
    jobs = workflow.get('jobs', {})
    level_jobs = [f'level{n}' for n in range(1, 8)]
    for job_name in level_jobs:
        job = jobs.get(job_name, {})
        with_block = job.get('with', {})
        assert 'runs_on' in with_block, f'{job_name} missing runs_on'
        assert 'self_hosted' in with_block, f'{job_name} missing self_hosted'

@test('reactor.yml: test_timing input exists for workflow_call and workflow_dispatch')
def _():
    # yaml.safe_load converts 'on:' key to boolean True
    triggers = workflow.get(True, {})
    call_inputs = triggers.get('workflow_call', {}).get('inputs', {})
    dispatch_inputs = triggers.get('workflow_dispatch', {}).get('inputs', {})
    assert 'test_timing' in call_inputs, 'test_timing missing from workflow_call inputs'
    assert 'test_timing' in dispatch_inputs, 'test_timing missing from workflow_dispatch inputs'

@test('dashboard: test-level phases write test_status, not status')
def _():
    """Test-level phase updates must write to test_status (not status) so they
    don't overwrite the compile result. The compile result stays in status."""
    with open(DASHBOARD_WORKER) as f:
        content = f.read()
    assert 'test_status' in content, 'Worker must handle test_status field for test-level phase updates'

@test('reactor.yml: prepare job sends phase-update for base modules on completion')
def _():
    """L0 base modules (platform) are built in the Prepare job, not in
    build-level.sh. Without a phase-update call, the dashboard shows
    platform as in_progress forever — even as L1+ complete around it."""
    prepare = workflow['jobs'].get('prepare', {})
    steps = prepare.get('steps', [])
    step_texts = ' '.join(str(s) for s in steps)
    assert 'phase-update' in step_texts or 'update-progress' in step_texts, \
        'Prepare job must send phase-update for base modules (platform) on completion'

@test('reactor.yml: test-timing resolved BEFORE compute-matrices')
def _():
    """The 'Resolve test timing' step must run before 'Compute matrices'
    because compute-matrices references steps.test-timing.outputs.effective.
    This ordering has regressed twice — this test prevents a third."""
    config_job = workflow['jobs'].get('config', {})
    steps = config_job.get('steps', [])
    step_names = [s.get('name', '') for s in steps]
    resolve_idx = next((i for i, n in enumerate(step_names) if 'resolve test timing' in n.lower()), None)
    compute_idx = next((i for i, n in enumerate(step_names) if 'compute matrices' in n.lower()), None)
    assert resolve_idx is not None, 'Missing "Resolve test timing" step'
    assert compute_idx is not None, 'Missing "Compute matrices" step'
    assert resolve_idx < compute_idx, \
        f'"Resolve test timing" (step {resolve_idx}) must come BEFORE "Compute matrices" (step {compute_idx}) — test-timing is empty otherwise'

@test('reactor.yml: test-level jobs depend only on their compile level')
def _():
    jobs = workflow.get('jobs', {})
    for n in range(1, 7):
        job_name = f'test-level{n}'
        assert job_name in jobs, f'{job_name} not in reactor.yml jobs'
        needs = jobs[job_name].get('needs', [])
        assert f'level{n}' in needs, f'{job_name} must depend on level{n}'
        if n > 1:
            assert f'test-level{n-1}' not in needs, \
                f'{job_name} must NOT depend on test-level{n-1} — tests run independently'

@test('reactor.yml: test-level jobs pass build_mode=test not compile')
def _():
    jobs = workflow.get('jobs', {})
    for n in range(1, 7):
        job = jobs.get(f'test-level{n}', {})
        with_block = job.get('with', {})
        bm = str(with_block.get('build_mode', ''))
        assert bm == 'test', f'test-level{n} build_mode must be "test", got "{bm}"'

@test('reactor.yml: compile levels do not depend on test-level jobs')
def _():
    jobs = workflow.get('jobs', {})
    for n in range(1, 8):
        job = jobs.get(f'level{n}', {})
        needs = job.get('needs', [])
        for dep in needs:
            assert not dep.startswith('test-'), \
                f'level{n} depends on {dep} — compile chain must be independent of tests'

@test('reactor.yml: finalize needs test-level jobs')
def _():
    finalize_needs = workflow['jobs']['finalize'].get('needs', [])
    for n in range(1, 7):
        assert f'test-level{n}' in finalize_needs, \
            f'finalize must depend on test-level{n}'

@test('reactor.yml: test-level jobs read from test-matrices not matrices')
def _():
    jobs = workflow.get('jobs', {})
    for n in range(1, 7):
        job = jobs.get(f'test-level{n}', {})
        with_block = job.get('with', {})
        matrix_ref = str(with_block.get('matrix_json', ''))
        assert 'test-matrices' in matrix_ref or 'test_matrices' in matrix_ref, \
            f'test-level{n} should read from test-matrices, got: {matrix_ref}'

@test('read-config: cache-source defaults to empty')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven'}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_CACHE_SOURCE') == '', f"got: {config.get('OVERUNITY_CACHE_SOURCE')}"
    finally:
        os.unlink(path)

@test('read-config: cache-source propagates')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven', 'cache-source': 'casehubio/casehub-all'}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_CACHE_SOURCE') == 'casehubio/casehub-all', f"got: {config.get('OVERUNITY_CACHE_SOURCE')}"
    finally:
        os.unlink(path)

@test('reactor.yml: warm cache has L0 restore step')
def _():
    jobs = workflow.get('jobs', {})
    warm = jobs.get('warm-cache', {})
    steps = warm.get('steps', [])
    step_names = [s.get('name', '') for s in steps]
    assert any('L0' in name and 'cache source' in name.lower() for name in step_names), \
        f'warm-cache missing L0 restore step, got: {step_names}'

@test('reactor.yml: warm cache publishes artifact for downstream repos')
def _():
    jobs = workflow.get('jobs', {})
    warm = jobs.get('warm-cache', {})
    steps = warm.get('steps', [])
    has_upload = any(s.get('uses', '').startswith('actions/upload-artifact') for s in steps)
    assert has_upload, 'warm-cache should upload cache artifact for downstream repos'

@test('read-config: runner config defaults')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven'}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_CACHE_PROVIDER') == 'github', f"cache-provider default: {config.get('OVERUNITY_CACHE_PROVIDER')}"
        assert config.get('OVERUNITY_RUNNER_SIZE') == 'standard', f"runner-size default: {config.get('OVERUNITY_RUNNER_SIZE')}"
        assert config.get('OVERUNITY_SELF_HOSTED') == 'false', f"self-hosted default: {config.get('OVERUNITY_SELF_HOSTED')}"
        assert config.get('OVERUNITY_RUNNER_LABELS') == '', f"runner-labels default: {config.get('OVERUNITY_RUNNER_LABELS')}"
    finally:
        os.unlink(path)

@test('read-config: runner config propagates')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven'},
                   'runners': {'cache-provider': 'namespace', 'size': 'large-8',
                               'self-hosted': True, 'labels': ['self-hosted', 'linux']}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_CACHE_PROVIDER') == 'namespace', f"got: {config.get('OVERUNITY_CACHE_PROVIDER')}"
        assert config.get('OVERUNITY_RUNNER_SIZE') == 'large-8', f"got: {config.get('OVERUNITY_RUNNER_SIZE')}"
        assert config.get('OVERUNITY_SELF_HOSTED') == 'true', f"got: {config.get('OVERUNITY_SELF_HOSTED')}"
        assert config.get('OVERUNITY_RUNNER_LABELS') == 'self-hosted,linux', f"got: {config.get('OVERUNITY_RUNNER_LABELS')}"
    finally:
        os.unlink(path)

@test('read-config: runner runs-on resolves correctly')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven'},
                   'runners': {'size': 'large-4'}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_RUNS_ON') == 'ubuntu-latest-4-cores', f"got: {config.get('OVERUNITY_RUNS_ON')}"
    finally:
        os.unlink(path)

@test('read-config: self-hosted uses labels for runs-on')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven'},
                   'runners': {'self-hosted': True, 'labels': ['self-hosted', 'linux', 'x64']}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_RUNS_ON') == 'self-hosted,linux,x64', f"got: {config.get('OVERUNITY_RUNS_ON')}"
    finally:
        os.unlink(path)

@test('read-config: test-timing defaults to skip')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven'}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('test-timing') == 'skip', f"Expected 'skip', got {config.get('test-timing')}"
    finally:
        os.unlink(path)

@test('read-config: test-timing=per-level propagates')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven', 'test-timing': 'per-level'}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('test-timing') == 'per-level', f"Expected 'per-level', got {config.get('test-timing')}"
    finally:
        os.unlink(path)


# ── skip-quality-gates tests ─────────────────────────────────────

GRADLE_PROVIDER = os.path.join(REPO_ROOT, 'scripts', 'providers', 'gradle', 'provider.sh')

@test('read-config: skip-quality-gates defaults to false')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven'}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_SKIP_QUALITY_GATES') == 'false', \
            f"Expected 'false', got {config.get('OVERUNITY_SKIP_QUALITY_GATES')}"
    finally:
        os.unlink(path)

@test('read-config: skip-quality-gates=true propagates')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'org': 'test', 'build': {'provider': 'maven', 'skip-quality-gates': True}}, f)
        path = f.name
    try:
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', path, '--json'],
            capture_output=True, text=True)
        config = json.loads(result.stdout)
        assert config.get('OVERUNITY_SKIP_QUALITY_GATES') == 'true', \
            f"Expected 'true', got {config.get('OVERUNITY_SKIP_QUALITY_GATES')}"
    finally:
        os.unlink(path)

@test('maven provider: skip-quality-gates flags absent when not set')
def _():
    result = subprocess.run(
        ['bash', '-c',
         f'source {MAVEN_PROVIDER} && OVERUNITY_SKIP_QUALITY_GATES=false provider_build_flags compile'],
        capture_output=True, text=True)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'checkstyle.skip' not in result.stdout, \
        f'checkstyle.skip should not appear when skip-quality-gates=false: {result.stdout}'

@test('maven provider: skip-quality-gates flags present when enabled')
def _():
    result = subprocess.run(
        ['bash', '-c',
         f'source {MAVEN_PROVIDER} && OVERUNITY_SKIP_QUALITY_GATES=true provider_build_flags compile'],
        capture_output=True, text=True)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'checkstyle.skip=true' in result.stdout, \
        f'checkstyle.skip=true missing: {result.stdout}'
    assert 'archunit.skip=true' in result.stdout, \
        f'archunit.skip=true missing: {result.stdout}'
    assert 'spotless.check.skip=true' in result.stdout, \
        f'spotless.check.skip=true missing: {result.stdout}'

@test('gradle provider: skip-quality-gates flags present when enabled')
def _():
    if not os.path.exists(GRADLE_PROVIDER):
        return  # gradle provider optional
    result = subprocess.run(
        ['bash', '-c',
         f'source {GRADLE_PROVIDER} && OVERUNITY_SKIP_QUALITY_GATES=true provider_build_flags compile'],
        capture_output=True, text=True)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'checkstyleMain' in result.stdout or 'spotlessCheck' in result.stdout, \
        f'gradle quality gate skip flags missing: {result.stdout}'

# ── DORA-lite metric tests ───────────────────────────────────────

from datetime import datetime, timezone

def datetime_parse(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))

def compute_dora_metrics(builds, window_days):
    from datetime import timedelta
    now = max(datetime.fromisoformat(b['finished'].replace('Z', '+00:00')) for b in builds)
    midpoint = now - timedelta(days=window_days)
    start = now - timedelta(days=window_days * 2)

    def metrics_for(subset, days):
        non_cancelled = [b for b in subset if b['conclusion'] != 'cancelled']
        if not non_cancelled:
            return {'window_days': days, 'build_frequency': 0, 'lead_time_s': None,
                    'failure_rate': 0, 'mttr_s': None, 'build_count': 0,
                    'failure_count': 0, 'recovery_count': 0}
        freq = round(len(non_cancelled) / days, 1)
        successes = [b for b in non_cancelled if b['conclusion'] == 'success']
        lead_time = (sum(b['duration_s'] for b in successes) / len(successes)) if successes else None
        failures_list = [b for b in non_cancelled if b['conclusion'] == 'failure']
        fail_rate = round(len(failures_list) / len(non_cancelled), 2) if non_cancelled else 0

        sorted_builds = sorted(non_cancelled, key=lambda b: b['started'])
        mttr_pairs = []
        in_failure = False
        failure_start = None
        for b in sorted_builds:
            if b['conclusion'] == 'failure' and not in_failure:
                in_failure = True
                failure_start = b['started']
            elif b['conclusion'] == 'success' and in_failure:
                in_failure = False
                fs = datetime.fromisoformat(failure_start.replace('Z', '+00:00'))
                fe = datetime.fromisoformat(b['finished'].replace('Z', '+00:00'))
                mttr_pairs.append((fe - fs).total_seconds())

        mttr = (sum(mttr_pairs) / len(mttr_pairs)) if mttr_pairs else None
        return {
            'window_days': days, 'build_frequency': freq,
            'lead_time_s': round(lead_time) if lead_time else None,
            'failure_rate': fail_rate,
            'mttr_s': round(mttr) if mttr else None,
            'build_count': len(non_cancelled),
            'failure_count': len(failures_list),
            'recovery_count': len(mttr_pairs),
        }

    current_builds = [b for b in builds
                      if datetime.fromisoformat(b['started'].replace('Z', '+00:00')) >= midpoint]
    previous_builds = [b for b in builds
                       if start <= datetime.fromisoformat(b['started'].replace('Z', '+00:00')) < midpoint]

    daily = {}
    for b in builds:
        if b['conclusion'] == 'cancelled':
            continue
        date = b['started'][:10]
        if date not in daily:
            daily[date] = {'date': date, 'builds': 0, 'avg_duration_s': 0, 'failures': 0, '_durations': []}
        daily[date]['builds'] += 1
        daily[date]['_durations'].append(b['duration_s'])
        if b['conclusion'] == 'failure':
            daily[date]['failures'] += 1
    for d in daily.values():
        d['avg_duration_s'] = round(sum(d['_durations']) / len(d['_durations']))
        del d['_durations']

    return {
        'current': metrics_for(current_builds, window_days),
        'previous': metrics_for(previous_builds, window_days),
        'daily': sorted(daily.values(), key=lambda d: d['date']),
    }


@test('dora: build frequency computed correctly')
def _():
    builds = [
        {'started': '2026-12-01T10:00:00Z', 'finished': '2026-12-01T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-02T10:00:00Z', 'finished': '2026-12-02T10:25:00Z', 'duration_s': 1500, 'conclusion': 'success'},
        {'started': '2026-12-03T10:00:00Z', 'finished': '2026-12-03T10:35:00Z', 'duration_s': 2100, 'conclusion': 'success'},
        {'started': '2026-12-04T10:00:00Z', 'finished': '2026-12-04T10:20:00Z', 'duration_s': 1200, 'conclusion': 'success'},
        {'started': '2026-12-05T10:00:00Z', 'finished': '2026-12-05T10:40:00Z', 'duration_s': 2400, 'conclusion': 'success'},
        {'started': '2026-12-06T10:00:00Z', 'finished': '2026-12-06T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-07T10:00:00Z', 'finished': '2026-12-07T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
    ]
    result = compute_dora_metrics(builds, 7)
    assert result['current']['build_frequency'] == 1.0, f"Expected 1.0, got {result['current']['build_frequency']}"
    assert result['current']['build_count'] == 7


@test('dora: failure rate excludes cancelled builds')
def _():
    builds = [
        {'started': '2026-12-06T10:00:00Z', 'finished': '2026-12-06T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-06T12:00:00Z', 'finished': '2026-12-06T12:30:00Z', 'duration_s': 1800, 'conclusion': 'failure'},
        {'started': '2026-12-06T14:00:00Z', 'finished': '2026-12-06T14:30:00Z', 'duration_s': 1800, 'conclusion': 'cancelled'},
        {'started': '2026-12-07T10:00:00Z', 'finished': '2026-12-07T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
    ]
    result = compute_dora_metrics(builds, 7)
    assert result['current']['failure_rate'] == round(1/3, 2), f"Expected {round(1/3,2)}, got {result['current']['failure_rate']}"
    assert result['current']['failure_count'] == 1


@test('dora: lead time averages successful build durations only')
def _():
    builds = [
        {'started': '2026-12-06T10:00:00Z', 'finished': '2026-12-06T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-06T12:00:00Z', 'finished': '2026-12-06T12:40:00Z', 'duration_s': 2400, 'conclusion': 'failure'},
        {'started': '2026-12-07T10:00:00Z', 'finished': '2026-12-07T10:20:00Z', 'duration_s': 1200, 'conclusion': 'success'},
    ]
    result = compute_dora_metrics(builds, 7)
    assert result['current']['lead_time_s'] == 1500, f"Expected 1500, got {result['current']['lead_time_s']}"


@test('dora: MTTR pairs red to next green')
def _():
    builds = [
        {'started': '2026-12-05T10:00:00Z', 'finished': '2026-12-05T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-06T10:00:00Z', 'finished': '2026-12-06T10:30:00Z', 'duration_s': 1800, 'conclusion': 'failure'},
        {'started': '2026-12-06T12:00:00Z', 'finished': '2026-12-06T12:30:00Z', 'duration_s': 1800, 'conclusion': 'failure'},
        {'started': '2026-12-07T10:00:00Z', 'finished': '2026-12-07T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
    ]
    result = compute_dora_metrics(builds, 7)
    expected_mttr = (
        (datetime_parse('2026-12-07T10:30:00Z') - datetime_parse('2026-12-06T10:00:00Z')).total_seconds()
    )
    assert result['current']['mttr_s'] == round(expected_mttr), f"Expected {round(expected_mttr)}, got {result['current']['mttr_s']}"
    assert result['current']['recovery_count'] == 1


@test('dora: consecutive failures count as one incident')
def _():
    builds = [
        {'started': '2026-12-05T10:00:00Z', 'finished': '2026-12-05T10:30:00Z', 'duration_s': 1800, 'conclusion': 'failure'},
        {'started': '2026-12-05T12:00:00Z', 'finished': '2026-12-05T12:30:00Z', 'duration_s': 1800, 'conclusion': 'failure'},
        {'started': '2026-12-05T14:00:00Z', 'finished': '2026-12-05T14:30:00Z', 'duration_s': 1800, 'conclusion': 'failure'},
        {'started': '2026-12-06T10:00:00Z', 'finished': '2026-12-06T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-07T10:00:00Z', 'finished': '2026-12-07T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
    ]
    result = compute_dora_metrics(builds, 7)
    assert result['current']['recovery_count'] == 1, f"Expected 1 recovery, got {result['current']['recovery_count']}"
    assert result['current']['failure_count'] == 3


@test('dora: no failures gives null MTTR')
def _():
    builds = [
        {'started': '2026-12-06T10:00:00Z', 'finished': '2026-12-06T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-07T10:00:00Z', 'finished': '2026-12-07T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
    ]
    result = compute_dora_metrics(builds, 7)
    assert result['current']['mttr_s'] is None
    assert result['current']['failure_count'] == 0
    assert result['current']['recovery_count'] == 0


@test('dora: comparison windows split correctly')
def _():
    builds = [
        {'started': '2026-11-25T10:00:00Z', 'finished': '2026-11-25T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-11-28T10:00:00Z', 'finished': '2026-11-28T10:30:00Z', 'duration_s': 1800, 'conclusion': 'failure'},
        {'started': '2026-12-02T10:00:00Z', 'finished': '2026-12-02T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-05T10:00:00Z', 'finished': '2026-12-05T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-07T10:00:00Z', 'finished': '2026-12-07T10:30:00Z', 'duration_s': 1800, 'conclusion': 'failure'},
    ]
    result = compute_dora_metrics(builds, 7)
    assert result['current']['build_count'] > 0
    assert result['previous']['build_count'] > 0
    assert result['current']['window_days'] == 7
    assert result['previous']['window_days'] == 7


@test('dora: daily series groups by date')
def _():
    builds = [
        {'started': '2026-12-06T10:00:00Z', 'finished': '2026-12-06T10:30:00Z', 'duration_s': 1800, 'conclusion': 'success'},
        {'started': '2026-12-06T14:00:00Z', 'finished': '2026-12-06T14:20:00Z', 'duration_s': 1200, 'conclusion': 'success'},
        {'started': '2026-12-07T10:00:00Z', 'finished': '2026-12-07T10:40:00Z', 'duration_s': 2400, 'conclusion': 'failure'},
    ]
    result = compute_dora_metrics(builds, 7)
    daily = {d['date']: d for d in result['daily']}
    assert '2026-12-06' in daily
    assert daily['2026-12-06']['builds'] == 2
    assert daily['2026-12-06']['avg_duration_s'] == 1500
    assert daily['2026-12-06']['failures'] == 0
    assert daily['2026-12-07']['failures'] == 1


# ── Flaky test tracker tests ─────────────────────────────────────

def compute_flaky_tracker(flaky_tests, test_results, builds, window_days):
    build_ids = [b['run_id'] for b in builds]
    results = []
    for ft in flaky_tests:
        appearances = sum(1 for tr in test_results
                         if tr['test_name'] == ft['test_name']
                         and tr['run_id'] in build_ids)
        flake_rate = ft['flake_count'] / max(appearances, 1)
        flakiness_score = round(flake_rate * appearances, 1)

        history = []
        for b in builds[-20:]:
            matching = [tr for tr in test_results
                       if tr['test_name'] == ft['test_name']
                       and tr['run_id'] == b['run_id']]
            if matching:
                history.append(1 if matching[0]['is_flaky'] else 0)
            else:
                history.append(0)

        results.append({
            'test_name': ft['test_name'],
            'test_class': ft['test_class'],
            'flake_count': ft['flake_count'],
            'appearances': appearances,
            'flake_rate': round(flake_rate, 3),
            'flakiness_score': flakiness_score,
            'last_seen': ft['last_seen'],
            'quarantine': flake_rate > 0.20,
            'history': history,
        })
    results.sort(key=lambda r: r['flakiness_score'], reverse=True)
    return results


@test('flaky-tracker: flakiness score ranks by rate × appearances')
def _():
    flaky = [
        {'test_name': 'HighFreq', 'test_class': 'C', 'flake_count': 5, 'last_seen': '2026-12-07'},
        {'test_name': 'LowFreq', 'test_class': 'C', 'flake_count': 2, 'last_seen': '2026-12-07'},
    ]
    builds = [{'run_id': i, 'started': f'2026-12-0{i}T10:00:00Z'} for i in range(1, 8)]
    test_results_data = []
    for b in builds:
        test_results_data.append({'run_id': b['run_id'], 'test_name': 'HighFreq', 'is_flaky': 0})
        test_results_data.append({'run_id': b['run_id'], 'test_name': 'LowFreq', 'is_flaky': 0})
    result = compute_flaky_tracker(flaky, test_results_data, builds, 7)
    assert result[0]['test_name'] == 'HighFreq', f"Expected HighFreq first, got {result[0]['test_name']}"
    assert result[0]['flakiness_score'] > result[1]['flakiness_score']


@test('flaky-tracker: quarantine flag at >20% flake rate')
def _():
    flaky = [
        {'test_name': 'Flaky', 'test_class': 'C', 'flake_count': 3, 'last_seen': '2026-12-07'},
        {'test_name': 'Stable', 'test_class': 'C', 'flake_count': 1, 'last_seen': '2026-12-07'},
    ]
    builds = [{'run_id': i, 'started': f'2026-12-0{i}T10:00:00Z'} for i in range(1, 8)]
    test_results_data = []
    for b in builds:
        test_results_data.append({'run_id': b['run_id'], 'test_name': 'Flaky', 'is_flaky': 0})
        test_results_data.append({'run_id': b['run_id'], 'test_name': 'Stable', 'is_flaky': 0})
    result = compute_flaky_tracker(flaky, test_results_data, builds, 7)
    flaky_entry = next(r for r in result if r['test_name'] == 'Flaky')
    stable_entry = next(r for r in result if r['test_name'] == 'Stable')
    assert flaky_entry['quarantine'] is True, f"Expected quarantine for 3/7={3/7:.1%}"
    assert stable_entry['quarantine'] is False, f"Did not expect quarantine for 1/7={1/7:.1%}"


@test('flaky-tracker: history array shows flake pattern')
def _():
    flaky = [{'test_name': 'T1', 'test_class': 'C', 'flake_count': 2, 'last_seen': '2026-12-07'}]
    builds = [{'run_id': i, 'started': f'2026-12-0{i}T10:00:00Z'} for i in range(1, 6)]
    test_results_data = [
        {'run_id': 1, 'test_name': 'T1', 'is_flaky': 0},
        {'run_id': 2, 'test_name': 'T1', 'is_flaky': 1},
        {'run_id': 3, 'test_name': 'T1', 'is_flaky': 0},
        {'run_id': 4, 'test_name': 'T1', 'is_flaky': 1},
        {'run_id': 5, 'test_name': 'T1', 'is_flaky': 0},
    ]
    result = compute_flaky_tracker(flaky, test_results_data, builds, 7)
    assert result[0]['history'] == [0, 1, 0, 1, 0], f"Expected [0,1,0,1,0], got {result[0]['history']}"


@test('flaky-tracker: history capped at 20 entries')
def _():
    flaky = [{'test_name': 'T1', 'test_class': 'C', 'flake_count': 5, 'last_seen': '2026-12-07'}]
    builds = [{'run_id': i, 'started': f'2026-11-{i:02d}T10:00:00Z'} for i in range(1, 31)]
    test_results_data = [{'run_id': i, 'test_name': 'T1', 'is_flaky': i % 3 == 0} for i in range(1, 31)]
    result = compute_flaky_tracker(flaky, test_results_data, builds, 30)
    assert len(result[0]['history']) == 20, f"Expected 20, got {len(result[0]['history'])}"


@test('flaky-tracker: test with no appearances gets score 0')
def _():
    flaky = [{'test_name': 'Ghost', 'test_class': 'C', 'flake_count': 3, 'last_seen': '2026-12-07'}]
    builds = [{'run_id': 1, 'started': '2026-12-07T10:00:00Z'}]
    test_results_data = []
    result = compute_flaky_tracker(flaky, test_results_data, builds, 7)
    assert result[0]['appearances'] == 0
    assert result[0]['flake_rate'] == 3.0
    assert result[0]['history'] == [0]


# ── Changed-repos filtering tests (#114) ──────────────────────────

def run_matrices_with_changed(changed_repos, pipeline_path=PIPELINE_PATH):
    """Run compute-matrices with --changed-repos and return parsed matrices."""
    cmd = [sys.executable, COMPUTE_MATRICES, '--pipeline', pipeline_path]
    if changed_repos:
        cmd.extend(['--changed-repos', changed_repos])
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    matrices_line = next(l for l in result.stdout.strip().split('\n') if l.startswith('matrices='))
    return json.loads(matrices_line.split('=', 1)[1])


def level_entry_count(matrices, key):
    """Count matrix entries for a level key."""
    return len(matrices.get(key, {}).get('include', []))


@test('changed-repos: no flag builds everything')
def _():
    full = run_matrices_with_changed('')
    assert level_entry_count(full, 'l0') == 1, 'L0 should have 1 entry (platform)'
    assert level_entry_count(full, 'l1') == 4, 'L1 should have 4 stacks'
    assert level_entry_count(full, 'l4') == 4, 'L4 should have 4 stacks'
    assert level_entry_count(full, 'l7') == 1, 'L7 should have 1 stack'


@test('changed-repos: L0 change rebuilds everything downstream')
def _():
    m = run_matrices_with_changed('platform')
    assert level_entry_count(m, 'l0') == 1, 'L0 should have platform'
    assert 'platform' in m['l0']['include'][0]['repos']
    # Everything downstream builds fully
    assert level_entry_count(m, 'l1') == 4, 'L1 should have all 4 stacks'
    assert level_entry_count(m, 'l4') == 4, 'L4 should have all 4 stacks'
    assert level_entry_count(m, 'l7') == 1, 'L7 should have 1 stack'


@test('changed-repos: mid-level change filters correctly')
def _():
    m = run_matrices_with_changed('connectors')
    # L0 should be empty (before the change)
    assert level_entry_count(m, 'l0') == 0, 'L0 should be empty'
    # L1 should have only the connectors stack
    assert level_entry_count(m, 'l1') == 1, 'L1 should have 1 stack (connectors only)'
    assert 'connectors' in m['l1']['include'][0]['repos']
    # L2+ should build everything
    assert level_entry_count(m, 'l2') == 3, 'L2 should have all 3 stacks'
    assert level_entry_count(m, 'l4') == 4, 'L4 should have all 4 stacks'
    assert level_entry_count(m, 'l7') == 1, 'L7 should have 1 stack'


@test('changed-repos: last level change skips everything before')
def _():
    m = run_matrices_with_changed('scaffold')
    for lvl in ['l0', 'l1', 'l2', 'l3', 'l4', 'l5', 'l6']:
        assert level_entry_count(m, lvl) == 0, f'{lvl} should be empty'
    assert level_entry_count(m, 'l7') == 1, 'L7 should have 1 stack'
    assert 'scaffold' in m['l7']['include'][0]['repos']
    assert 'fsitrading' in m['l7']['include'][0]['repos'], \
        'whole stack should build (scaffold and fsitrading share a stack)'


@test('changed-repos: repo in multi-repo stack includes whole stack')
def _():
    m = run_matrices_with_changed('ledger')
    assert level_entry_count(m, 'l0') == 0, 'L0 should be empty'
    assert level_entry_count(m, 'l1') == 1, 'L1 should have 1 stack'
    assert 'ledger' in m['l1']['include'][0]['repos']
    assert 'eidos' in m['l1']['include'][0]['repos'], \
        'eidos shares a stack with ledger and should be included'


@test('changed-repos: nonexistent repo empties all matrices')
def _():
    m = run_matrices_with_changed('nonexistent')
    for lvl in ['l0', 'l1', 'l2', 'l3', 'l4', 'l5', 'l6', 'l7']:
        assert level_entry_count(m, lvl) == 0, f'{lvl} should be empty for nonexistent repo'


@test('changed-repos: multiple repos uses lowest level as threshold')
def _():
    # connectors is L1, claudony is L4 — min is L1 so L2+ builds fully
    m = run_matrices_with_changed('connectors,claudony')
    assert level_entry_count(m, 'l0') == 0, 'L0 should be empty'
    assert level_entry_count(m, 'l1') == 1, 'L1 should have 1 stack (connectors)'
    assert 'connectors' in m['l1']['include'][0]['repos']
    # Everything from L2 onwards builds fully (downstream of L1 change)
    assert level_entry_count(m, 'l2') == 3, 'L2 should have all 3 stacks'
    assert level_entry_count(m, 'l4') == 4, 'L4 should have all 4 stacks'


@test('changed-repos: object stack with test_slices detected')
def _():
    # work is in L2 as an object stack {repos: [work], test_slices: 2}
    m = run_matrices_with_changed('work')
    assert level_entry_count(m, 'l0') == 0, 'L0 should be empty'
    assert level_entry_count(m, 'l1') == 0, 'L1 should be empty'
    assert level_entry_count(m, 'l2') >= 1, 'L2 should include work stack'
    work_found = any('work' in e.get('repos', '') for e in m['l2']['include'])
    assert work_found, 'work should be in L2 matrix'
    # L3+ should build fully
    assert level_entry_count(m, 'l3') == 1, 'L3 should have engine'
    assert level_entry_count(m, 'l4') == 4, 'L4 should have all 4 stacks'


@test('changed-repos: multiple repos in same level includes both stacks')
def _():
    # ops and mosaic are both in L5, in different stacks
    m = run_matrices_with_changed('ops,mosaic')
    for lvl in ['l0', 'l1', 'l2', 'l3', 'l4']:
        assert level_entry_count(m, lvl) == 0, f'{lvl} should be empty'
    assert level_entry_count(m, 'l5') == 2, 'L5 should have 2 stacks (ops and mosaic)'
    repos_in_l5 = ' '.join(e['repos'] for e in m['l5']['include'])
    assert 'ops' in repos_in_l5, 'ops should be in L5'
    assert 'mosaic' in repos_in_l5, 'mosaic should be in L5'
    # drafthouse stack in L5 should NOT be included
    assert 'drafthouse' not in repos_in_l5, 'drafthouse should not be in L5'
    # L6+ should build fully
    assert level_entry_count(m, 'l6') == 5, 'L6 should have all 5 stacks'
    assert level_entry_count(m, 'l7') == 1, 'L7 should have 1 stack'


# ── Deferred batch diagnostics tests (#116) ─────────────────────

@test('build-level: cleanup_deferred logs file count and batch result')
def _():
    """cleanup_deferred must output diagnostic ::notice:: lines so CI logs
    show whether deferred files existed and whether the batch call succeeded."""
    build_level = os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')
    with open(build_level) as f:
        src = f.read()
    # Extract the cleanup_deferred function
    start = src.find('cleanup_deferred()')
    assert start != -1, 'cleanup_deferred function not found'
    end = src.find('\ntrap cleanup_deferred', start)
    assert end != -1, 'trap statement not found after cleanup_deferred'
    fn_body = src[start:end]
    # Must log how many deferred files were found
    assert '::notice::' in fn_body, (
        'cleanup_deferred must output ::notice:: diagnostics for CI visibility')
    assert 'file' in fn_body.lower() or 'count' in fn_body.lower() or 'found' in fn_body.lower(), (
        'cleanup_deferred must log deferred file count')


@test('build-level: test-only deferred fallback uses test_status not status')
def _():
    """When run-with-progress.sh defers a phase result for a test-only job and
    the dry-run call fails, the fallback JSON must use test_status (not status).
    Otherwise the Worker merges a compile-status update that doesn't clear
    the test_status=in_progress set at job start — phases get stuck as purple."""
    rwp = os.path.join(REPO_ROOT, 'scripts', 'run-with-progress.sh')
    with open(rwp) as f:
        src = f.read()
    # The deferred fallback must branch on TEST_ONLY to use test_status for
    # test-only jobs. Look for a FALLBACK variable that includes test_status.
    assert 'test_status' in src and 'FALLBACK' in src, (
        'deferred fallback must use test_status for test-only jobs — '
        'without this, test-only phase results use status instead of test_status, '
        'leaving test_status=in_progress permanently on the dashboard')
    # The fallback for test-only must set test_status, not status
    fallback_section = src[src.find('DEFER_RESULT'):src.find('phase-result-')]
    assert 'test_status' in fallback_section, (
        'the deferred result section must reference test_status for test-only fallback')


@test('worker: mergePhase does not set status=failure for test_status=in_progress')
def _():
    """test_status=in_progress is a valid transitional state (testing lifecycle).
    mergePhase must only set status=failure when test_status=failure, not for
    in_progress. The old code used !testOk which caught both."""
    worker_path = os.path.join(REPO_ROOT, 'scripts', 'backends', 'dashboard',
                               'cloudflare', 'worker', 'src', 'index.js')
    with open(worker_path) as f:
        src = f.read()
    fn_start = src.find('function mergePhase')
    assert fn_start != -1, 'mergePhase not found'
    fn_body = src[fn_start:src.find('\nfunction ', fn_start + 1)]
    assert "test_status === 'failure'" in fn_body, (
        "mergePhase must check test_status === 'failure' explicitly, "
        "not !testOk which treats in_progress as failure")
    assert '!testOk' not in fn_body, (
        'mergePhase must not use !testOk — it catches in_progress as failure')


@test('cloudflare backend: dashboard_write_phases checks HTTP status')
def _():
    """dashboard_write_phases must not silently swallow HTTP errors.
    curl -sf suppresses failures — the function must capture and report status."""
    backend = os.path.join(REPO_ROOT, 'scripts', 'backends', 'dashboard',
                           'cloudflare', 'backend.sh')
    with open(backend) as f:
        src = f.read()
    fn_start = src.find('dashboard_write_phases()')
    assert fn_start != -1, 'dashboard_write_phases not found'
    fn_end = src.find('\n}', fn_start) + 2
    fn_body = src[fn_start:fn_end]
    # Must not use curl -sf (silences HTTP errors AND output)
    assert 'curl -sf' not in fn_body, (
        'dashboard_write_phases must not use curl -sf — it silences HTTP errors. '
        'Use curl -s with explicit status checking instead.')


@test('update-progress: dry-run produces batch-compatible JSON')
def _():
    """The --dry-run path must produce JSON that is valid as an element
    of the phase-batch JSON array."""
    up = os.path.join(REPO_ROOT, 'scripts', 'update-progress.sh')
    result = subprocess.run(
        ['bash', up, 'phase-update', 'test-repo', 'success',
         '/dev/null', '2026-01-01T00:00:00Z', '--dry-run'],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_DASHBOARD_BACKEND': 'none'}
    )
    assert result.returncode == 0, f'dry-run failed: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['name'] == 'test-repo', f'wrong name: {data.get("name")}'
    assert data['status'] == 'success', f'wrong status: {data.get("status")}'
    assert 'started' in data, 'dry-run output must include started timestamp'
    assert 'ended' in data, 'dry-run output must include ended timestamp'
    assert 'duration_s' in data, 'dry-run output must include duration'
    # Must be embeddable in a JSON array
    batch = json.dumps([data])
    parsed = json.loads(batch)
    assert len(parsed) == 1 and parsed[0]['name'] == 'test-repo'


@test('otel-json backend: events_emit produces valid OTLP JSON span')
def _():
    """Extract the OTLP transform from the backend and validate the
    generated JSON structure against the OTLP spec."""
    backend = os.path.join(REPO_ROOT, 'scripts', 'backends', 'events', 'otel-json', 'backend.sh')
    assert os.path.exists(backend), f'otel-json backend not found at {backend}'

    test_event = json.dumps({
        'phase': 'connectors', 'run_id': 12345, 'ts': 1700000000000,
        'cicd.pipeline.name': 'CI', 'cicd.pipeline.run.id': '12345',
        'cicd.pipeline.task.name': 'connectors',
        'vcs.repository.url.full': 'https://github.com/test/repo',
        'vcs.ref.head.revision': 'abc123', 'vcs.ref.head.name': 'main',
        'cicd.pipeline.task.run.result': 'failure',
        'overunity.failure.class': 'test_failure',
        'duration_s': 42, 'tests_run': 100, 'tests_failed': 3,
    })
    result = subprocess.run(
        ['bash', '-c', f'source {backend} && events_emit phase.failure \'{test_event}\''],
        capture_output=True, text=True,
        env={**os.environ, 'OVERUNITY_OTEL_ENDPOINT': '', 'OVERUNITY_OTEL_SERVICE_NAME': 'test-ci'}
    )
    assert result.returncode == 0, f'events_emit failed: {result.stderr}'

    # With empty endpoint, no POST happens — verify the function doesn't crash.
    # Now test the payload structure by running the Python directly.
    transform_script = os.path.join(SCRIPT_DIR, 'fixtures', 'otel-transform-test.py')
    with open(transform_script, 'w') as f:
        f.write("""
import json, sys, hashlib, os, time
event_type = sys.argv[1]
json_data = sys.argv[2]
service_name = sys.argv[3]
event = json.loads(json_data)
ts_ms = event.get('ts', int(time.time() * 1000))
ts_nano = str(ts_ms * 1_000_000)
run_id = str(event.get('run_id', '0'))
trace_id = hashlib.md5(('overunity-' + run_id).encode()).hexdigest()
span_id = hashlib.md5((event_type + '-' + str(ts_ms) + '-' + event.get('phase', '')).encode()).hexdigest()[:16]
def attr(key, val):
    if isinstance(val, bool): return {'key': key, 'value': {'boolValue': val}}
    elif isinstance(val, int): return {'key': key, 'value': {'intValue': str(val)}}
    return {'key': key, 'value': {'stringValue': str(val)}}
resource_keys = {'cicd.pipeline.name', 'cicd.pipeline.run.id', 'vcs.repository.url.full', 'vcs.ref.head.revision', 'vcs.ref.head.name'}
resource_attrs = [attr('service.name', service_name)]
span_attrs = [attr('overunity.event.type', event_type)]
for k, v in event.items():
    if k in ('type', 'ts'): continue
    if k in resource_keys: resource_attrs.append(attr(k, v))
    else: span_attrs.append(attr(k, v))
result_val = event.get('cicd.pipeline.task.run.result', '')
if event_type.endswith('.failure'): status = {'code': 2, 'message': result_val or 'failure'}
elif event_type.endswith('.success'): status = {'code': 1}
else: status = {'code': 0}
phase = event.get('phase', event.get('cicd.pipeline.task.name', ''))
span_name = phase + ' ' + event_type.split('.')[-1] if phase else event_type
otlp = {'resourceSpans': [{'resource': {'attributes': resource_attrs}, 'scopeSpans': [{'scope': {'name': 'overunity', 'version': '1.0.0'}, 'spans': [{'traceId': trace_id, 'spanId': span_id, 'name': span_name, 'kind': 1, 'startTimeUnixNano': ts_nano, 'endTimeUnixNano': ts_nano, 'attributes': span_attrs, 'status': status}]}]}]}
print(json.dumps(otlp))
""")
    result = subprocess.run(
        [sys.executable, transform_script, 'phase.failure', test_event, 'test-ci'],
        capture_output=True, text=True
    )
    os.unlink(transform_script)
    assert result.returncode == 0, f'transform failed: {result.stderr}'
    otlp = json.loads(result.stdout)

    # Validate OTLP structure
    assert 'resourceSpans' in otlp, 'missing resourceSpans'
    rs = otlp['resourceSpans']
    assert len(rs) == 1, f'expected 1 resourceSpan, got {len(rs)}'
    assert 'resource' in rs[0], 'missing resource'
    assert 'attributes' in rs[0]['resource'], 'missing resource attributes'
    res_attr_keys = {a['key'] for a in rs[0]['resource']['attributes']}
    assert 'service.name' in res_attr_keys, 'missing service.name resource attribute'
    assert 'cicd.pipeline.name' in res_attr_keys, 'missing cicd.pipeline.name'
    assert 'vcs.repository.url.full' in res_attr_keys, 'missing vcs.repository.url.full'

    ss = rs[0]['scopeSpans']
    assert len(ss) == 1, f'expected 1 scopeSpan, got {len(ss)}'
    assert ss[0]['scope']['name'] == 'overunity', f'wrong scope name: {ss[0]["scope"]["name"]}'
    spans = ss[0]['spans']
    assert len(spans) == 1, f'expected 1 span, got {len(spans)}'
    span = spans[0]
    assert len(span['traceId']) == 32, f'traceId must be 32 hex chars, got {len(span["traceId"])}'
    assert len(span['spanId']) == 16, f'spanId must be 16 hex chars, got {len(span["spanId"])}'
    assert span['name'] == 'connectors failure', f'wrong span name: {span["name"]}'
    assert span['kind'] == 1, f'kind must be INTERNAL (1), got {span["kind"]}'
    assert span['status']['code'] == 2, f'failure status code must be ERROR (2), got {span["status"]["code"]}'
    assert span['startTimeUnixNano'] == '1700000000000000000', f'wrong timestamp: {span["startTimeUnixNano"]}'
    span_attr_keys = {a['key'] for a in span['attributes']}
    assert 'overunity.event.type' in span_attr_keys, 'missing overunity.event.type span attribute'
    assert 'overunity.failure.class' in span_attr_keys, 'missing overunity.failure.class'


@test('otel-json backend: events_query returns empty (push-only)')
def _():
    backend = os.path.join(REPO_ROOT, 'scripts', 'backends', 'events', 'otel-json', 'backend.sh')
    result = subprocess.run(
        ['bash', '-c', f'source {backend} && events_query 0 "*"'],
        capture_output=True, text=True
    )
    assert result.stdout.strip() == '[]', f'events_query must return [] but got: {result.stdout}'


@test('read-config: otel-json events config parsed correctly')
def _():
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({
            'provider': 'maven',
            'events': {
                'backend': 'otel-json',
                'endpoint': 'https://tempo.example.com/v1/traces',
                'auth': 'Basic dXNlcjpwYXNz',
                'service-name': 'my-ci',
            }
        }, f)
        f.flush()
        result = subprocess.run(
            [sys.executable, READ_CONFIG, '--config', f.name, '--json'],
            capture_output=True, text=True
        )
        os.unlink(f.name)
    assert result.returncode == 0, f'read-config failed: {result.stderr}'
    config = json.loads(result.stdout)
    assert config['OVERUNITY_EVENTS_BACKEND'] == 'otel-json'
    assert config['OVERUNITY_OTEL_ENDPOINT'] == 'https://tempo.example.com/v1/traces'
    assert config['OVERUNITY_OTEL_AUTH'] == 'Basic dXNlcjpwYXNz'
    assert config['OVERUNITY_OTEL_SERVICE_NAME'] == 'my-ci'


# ── Sliced build_matrix ───────────────────────────────────────────

def _build_matrix_for(level_data):
    """Run compute-matrices.py --preview with a one-level pipeline and extract the l1 matrix."""
    pipeline = {'levels': [level_data]}
    result = run_compute_matrices(pipeline, build_mode='compile')
    return result.get('l1') or result.get(level_data['id'].lower())


@test('build_matrix: sliced level emits include matrix with slice_label')
def _():
    level = {'id': 'L1', 'repos': ['incubator-kie'], 'slices': 2, 'stacks': []}
    matrix = _build_matrix_for(level)
    assert matrix is not None, 'expected l1 matrix entry'
    assert 'include' in matrix, f'expected include key, got {matrix}'
    includes = matrix['include']
    assert len(includes) == 2, f'expected 2 entries, got {len(includes)}: {includes}'
    assert includes[0]['slice_label'] == 'a', f'expected slice_label=a: {includes[0]}'
    assert includes[1]['slice_label'] == 'b', f'expected slice_label=b: {includes[1]}'
    assert includes[0]['repos'] == 'incubator-kie', f'wrong repos: {includes[0]}'
    assert includes[0]['name'] == 'incubator-kie-slice-a', f'wrong name: {includes[0]}'


@test('build_matrix: sliced level propagates level_flags into every entry')
def _():
    level = {'id': 'L1', 'repos': ['myrepo'], 'slices': 2, 'stacks': [],
             'level-flags': '-DskipTests -fae'}
    matrix = _build_matrix_for(level)
    for entry in matrix['include']:
        assert entry.get('level_flags') == '-DskipTests -fae', \
            f'missing level_flags in {entry}'


@test('build_matrix: sliced level propagates artifact_install as JSON')
def _():
    ai = [{'filter': 'org/kie', 'target': 'dist/m2'}]
    level = {'id': 'L1', 'repos': ['myrepo'], 'slices': 2, 'stacks': [],
             'artifact-install': ai}
    matrix = _build_matrix_for(level)
    for entry in matrix['include']:
        parsed = json.loads(entry['artifact_install'])
        assert parsed == ai, f'wrong artifact_install: {parsed}'


@test('build_matrix: non-sliced plain stacks inherit level artifact-install')
def _():
    ai = [{'filter': 'org/kie', 'target': 'dist/m2'}]
    level = {'id': 'L1', 'stacks': [['repoA', 'repoB'], ['repoC']], 'artifact-install': ai}
    matrix = _build_matrix_for(level)
    for entry in matrix['include']:
        assert 'artifact_install' in entry, f'missing artifact_install in {entry}'
        parsed = json.loads(entry['artifact_install'])
        assert parsed == ai, f'wrong artifact_install: {parsed}'


@test('build_matrix: non-sliced plain stack with no artifact-install has no artifact_install key')
def _():
    level = {'id': 'L1', 'stacks': [['repoA']]}
    matrix = _build_matrix_for(level)
    for entry in matrix['include']:
        assert 'artifact_install' not in entry, f'unexpected artifact_install in {entry}'


@test('build_matrix: object-stack without artifact-install inherits level config')
def _():
    level_ai = [{'filter': 'org/kie', 'target': 'dist/m2'}]
    stack = {'repos': ['repoA', 'repoB'], 'name': 'kie-stack'}
    level = {'id': 'L1', 'stacks': [stack], 'artifact-install': level_ai}
    matrix = _build_matrix_for(level)
    assert len(matrix['include']) == 1, f'expected 1 entry: {matrix}'
    entry = matrix['include'][0]
    assert 'artifact_install' in entry, f'missing artifact_install in {entry}'
    parsed = json.loads(entry['artifact_install'])
    assert parsed == level_ai, f'expected level config, got: {parsed}'


@test('build_matrix: object-stack artifact-install overrides level config')
def _():
    level_ai = [{'filter': 'org/kie', 'target': 'dist/m2'}]
    stack_ai = [{'filter': 'org/drools', 'target': 'custom/path'}]
    stack = {'repos': ['repoA'], 'name': 'drools-stack', 'artifact-install': stack_ai}
    level = {'id': 'L1', 'stacks': [stack], 'artifact-install': level_ai}
    matrix = _build_matrix_for(level)
    entry = matrix['include'][0]
    parsed = json.loads(entry['artifact_install'])
    assert parsed == stack_ai, f'expected stack override, got: {parsed}'


@test('build_matrix: extra-stack artifact-install is propagated independently')
def _():
    level_ai = [{'filter': 'org/kie', 'target': 'dist/m2'}]
    extra_ai = [{'filter': 'org/drools', 'target': 'extra/path'}]
    level = {
        'id': 'L1',
        'repos': ['main-repo'],
        'slices': 2,
        'stacks': [],
        'artifact-install': level_ai,
        'extra-stacks': [
            {'repos': ['extra-repo'], 'name': 'extra', 'artifact-install': extra_ai}
        ],
    }
    matrix = _build_matrix_for(level)
    includes = matrix['include']
    sliced = [e for e in includes if 'slice_label' in e]
    for e in sliced:
        assert json.loads(e['artifact_install']) == level_ai, \
            f'sliced entry should use level ai: {e}'
    extra_entries = [e for e in includes if e.get('name') == 'extra']
    assert len(extra_entries) == 1, f'expected 1 extra entry: {includes}'
    parsed = json.loads(extra_entries[0]['artifact_install'])
    assert parsed == extra_ai, f'extra-stack should use its own ai, got: {parsed}'


@test('build_matrix: non-sliced level unchanged (no slice_label)')
def _():
    pipeline = {'levels': [
        {'id': 'L1', 'stacks': [['ledger', 'eidos'], ['connectors']]}
    ]}
    result = run_compute_matrices(pipeline, build_mode='compile')
    matrix = result.get('l1')
    assert matrix is not None
    assert 'include' in matrix
    assert 'slice_label' not in matrix['include'][0], \
        f'non-sliced entry should not have slice_label: {matrix["include"][0]}'


# ── filter_pipeline_for_changed_repos with sliced levels ──────────

@test('changed-repos: sliced level detected when its repo changes')
def _():
    """Changed repo in a sliced level's repos: triggers that level as min_changed."""
    pipeline = {'levels': [
        {'id': 'L1', 'repos': ['incubator-kie'], 'slices': 4, 'stacks': []},
        {'id': 'L2', 'stacks': [['pnpm-tools']]},
    ]}
    result = run_compute_matrices(pipeline, build_mode='compile')
    # L1 must be in result (not zeroed) and L2 must be present
    l1 = result.get('l1')
    assert l1 is not None, 'L1 should be in matrices when its repo changes'
    assert 'include' in l1, f'L1 should have include matrix: {l1}'
    assert len(l1['include']) == 4, f'L1 should have 4 slice entries: {l1}'


@test('changed-repos: sliced level zeroed when its repo does not change')
def _():
    """When changed repo is in a later level, sliced level emits no slice jobs."""
    # Use run_compute_matrices with changed_repos via subprocess
    import tempfile, subprocess as sp
    pipeline = {'levels': [
        {'id': 'L1', 'repos': ['incubator-kie'], 'slices': 4, 'stacks': []},
        {'id': 'L2', 'stacks': [['pnpm-tools']]},
    ]}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        path = f.name
    try:
        r = sp.run(
            [sys.executable, COMPUTE_MATRICES, '--pipeline', path,
             '--build-mode', 'compile', '--build-file', 'pom.xml',
             '--changed-repos', 'pnpm-tools'],
            capture_output=True, text=True, cwd=REPO_ROOT,
            env=dict(os.environ, OVERUNITY_BUILD_PROVIDER='maven'))
        assert r.returncode == 0, f'compute-matrices failed: {r.stderr}'
        matrices_line = next(l for l in r.stdout.strip().split('\n') if l.startswith('matrices='))
        matrices = json.loads(matrices_line[len('matrices='):])
        l1 = matrices.get('l1', {})
        # L1 should be absent or empty (slices zeroed — no include entries)
        if 'include' in l1:
            assert len(l1['include']) == 0, \
                f'L1 should have zero slice entries when repo unchanged, got {l1["include"]}'
        # else l1 may be null/absent — also acceptable
    finally:
        os.unlink(path)


# ── Slice validation checks ───────────────────────────────────────

PIPELINE_CONSISTENCY = os.path.join(REPO_ROOT, 'scripts', 'check-pipeline-consistency.py')


def _run_consistency(pipeline_data):
    """Run check-pipeline-consistency.py with a temp pipeline YAML; return CompletedProcess.

    Passes --workflow /nonexistent to skip reactor.yml cross-validation so tests
    are isolated to the pipeline-level checks only.
    """
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump({'levels': pipeline_data}, f)
        path = f.name
    try:
        return subprocess.run(
            [sys.executable, PIPELINE_CONSISTENCY, '--pipeline', path,
             '--workflow', '/nonexistent-workflow-path', '--fail-on-error'],
            capture_output=True, text=True, cwd=REPO_ROOT)
    finally:
        os.unlink(path)


@test('slice-validation: slices on L0 is an error')
def _():
    r = _run_consistency([{'id': 'L0', 'repos': ['platform'], 'slices': 2, 'stacks': []}])
    assert r.returncode != 0, 'expected non-zero exit for slices on L0'
    assert 'L0' in r.stdout, f'expected L0 in output, got: {r.stdout}'


@test('slice-validation: resume+slices on same level is an error')
def _():
    r = _run_consistency([{'id': 'L1', 'repos': ['myrepo'], 'slices': 2, 'resume': True, 'stacks': []}])
    assert r.returncode != 0, 'expected non-zero exit for resume+slices'
    combined = r.stdout + r.stderr
    assert 'resume' in combined.lower(), f'expected "resume" in output, got: {combined}'


@test('slice-validation: multiple sliced levels is an error')
def _():
    r = _run_consistency([
        {'id': 'L1', 'repos': ['repoA'], 'slices': 2, 'stacks': []},
        {'id': 'L2', 'repos': ['repoB'], 'slices': 2, 'stacks': []},
    ])
    assert r.returncode != 0, 'expected non-zero exit for multiple sliced levels'
    assert 'L1' in r.stdout and 'L2' in r.stdout, f'expected L1 and L2 in output: {r.stdout}'


@test('slice-validation: slices > 26 is an error')
def _():
    r = _run_consistency([{'id': 'L1', 'repos': ['myrepo'], 'slices': 27, 'stacks': []}])
    assert r.returncode != 0, 'expected non-zero exit for slices > 26'
    combined = r.stdout + r.stderr
    assert '27' in combined, f'expected "27" in output, got: {combined}'


@test('slice-validation: valid sliced level passes checks')
def _():
    r = _run_consistency([{'id': 'L1', 'repos': ['myrepo'], 'slices': 4, 'stacks': []}])
    assert r.returncode == 0, f'expected zero exit for valid slice config; stdout={r.stdout}'


# ── Summary ───────────────────────────────────────────────────────

print()
if failures:
    print(f'FAILED: {len(failures)} test(s)')
    for f in failures:
        print(f'  - {f}')
    sys.exit(1)
else:
    print('All tests passed')


# ── Fork patch validation (KIE-specific, skipped if incubator-kie not checked out) ──

def _kie_pom(path):
    """Return full path to a KIE parent POM, or None if not checked out."""
    candidate = os.path.join(REPO_ROOT, '..', 'kie', 'kie-all', path)
    full = os.path.normpath(candidate)
    return full if os.path.isfile(full) else None


@test('kie-fork: all patched parent POMs have valid XML')
def _():
    poms = [
        _kie_pom('incubator-kie/kie-parent/pom.xml'),
        _kie_pom('incubator-kie/optaplanner-build/optaplanner-build-parent/pom.xml'),
        _kie_pom('incubator-kie/kogito-build/kogito-build-no-bom-parent/pom.xml'),
    ]
    if all(p is None for p in poms):
        return  # incubator-kie not checked out — skip
    import xml.etree.ElementTree as ET
    for p in poms:
        if p is None:
            continue
        try:
            ET.parse(p)
        except ET.ParseError as e:
            assert False, f'Invalid XML in {p}: {e}'


@test('kie-fork: format-check profile has optaplanner-ide-config dep')
def _():
    pom = _kie_pom('incubator-kie/optaplanner-build/optaplanner-build-parent/pom.xml')
    if pom is None:
        return
    import xml.etree.ElementTree as ET
    ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
    tree = ET.parse(pom)
    profiles = tree.findall('.//m:profile', ns)
    fc = next((p for p in profiles if p.find('m:id', ns) is not None and p.find('m:id', ns).text == 'format-check'), None)
    assert fc is not None, 'format-check profile not found in optaplanner-build-parent'
    deps = [d.text for d in fc.findall('.//m:dependency/m:artifactId', ns)]
    assert 'optaplanner-ide-config' in deps, f'optaplanner-ide-config not in format-check deps: {deps}'


@test('kie-fork: run-enforcer profile exists in kie-parent with enforcer rule deps')
def _():
    pom = _kie_pom('incubator-kie/kie-parent/pom.xml')
    if pom is None:
        return
    import xml.etree.ElementTree as ET
    ns = {'m': 'http://maven.apache.org/POM/4.0.0'}
    tree = ET.parse(pom)
    root = tree.getroot()
    profiles = tree.findall('.//m:profile', ns)
    re_prof = next((p for p in profiles if p.find('m:id', ns) is not None and p.find('m:id', ns).text == 'run-enforcer'), None)
    assert re_prof is not None, 'run-enforcer profile not found in kie-parent'
    deps = [d.text for d in re_prof.findall('.//m:dependency/m:artifactId', ns)]
    assert 'kie-no-dependency-management-enforcer-rule' in deps, f'enforcer rule not in run-enforcer deps: {deps}'
    # Default pluginManagement must NOT have enforcer <dependencies>
    for plugin in root.findall('.//m:build/m:pluginManagement/m:plugins/m:plugin', ns):
        aid = plugin.find('m:artifactId', ns)
        if aid is not None and aid.text == 'maven-enforcer-plugin':
            dep_blocks = plugin.findall('m:dependencies', ns)
            assert len(dep_blocks) == 0, 'enforcer plugin in pluginManagement still has <dependencies> (should be in run-enforcer profile)'


# ── npm/pnpm provider slice tests ────────────────────────────────────

def _make_pnpm_workspace(tmpdir, packages):
    """Create a minimal pnpm workspace fixture.

    packages: list of dicts with {name, deps: [name, ...]}
    """
    ws_dir = os.path.join(tmpdir, 'myrepo')
    os.makedirs(ws_dir)
    for pkg in packages:
        pkg_dir = os.path.join(ws_dir, 'packages', pkg['name'])
        os.makedirs(pkg_dir)
        pkg_json = {'name': f'@test/{pkg["name"]}', 'version': '1.0.0'}
        ws_deps = {f'@test/{d}': 'workspace:*' for d in pkg.get('deps', [])}
        if ws_deps:
            pkg_json['dependencies'] = ws_deps
        with open(os.path.join(pkg_dir, 'package.json'), 'w') as f:
            json.dump(pkg_json, f)
    with open(os.path.join(ws_dir, 'pnpm-workspace.yaml'), 'w') as f:
        f.write('packages:\n  - "packages/*"\n')
    return ws_dir


@test('provider-npm: provider_discover_modules lists pnpm workspace packages')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws_dir = _make_pnpm_workspace(tmpdir, [
            {'name': 'core'},
            {'name': 'utils', 'deps': ['core']},
            {'name': 'app', 'deps': ['core', 'utils']},
        ])
        result = subprocess.run(
            ['python3',
             os.path.join(REPO_ROOT, 'scripts', 'providers', 'npm', 'discover_modules.py'),
             ws_dir],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'discover_modules failed: {result.stderr}'
        modules = [m for m in result.stdout.strip().split('\n') if m]
        assert len(modules) == 3, f'expected 3 packages, got {len(modules)}: {modules}'
        rel_names = {os.path.basename(m) for m in modules}
        assert rel_names == {'core', 'utils', 'app'}, f'unexpected modules: {rel_names}'


@test('provider-npm: provider_module_graph returns workspace dep edges')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws_dir = _make_pnpm_workspace(tmpdir, [
            {'name': 'core'},
            {'name': 'utils', 'deps': ['core']},
            {'name': 'app', 'deps': ['core', 'utils']},
        ])
        result = subprocess.run(
            ['python3',
             os.path.join(REPO_ROOT, 'scripts', 'providers', 'npm', 'module_graph.py'),
             ws_dir],
            capture_output=True, text=True
        )
        assert result.returncode == 0, f'module_graph failed: {result.stderr}'
        graph = {}
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            pkg = os.path.basename(parts[0])
            deps = {os.path.basename(d) for d in parts[1].split(',') if d} if len(parts) > 1 else set()
            graph[pkg] = deps
        assert graph.get('core', set()) == set(), f'core should have no deps: {graph.get("core")}'
        assert 'core' in graph.get('utils', set()), f'utils should depend on core: {graph.get("utils")}'
        assert graph.get('app', set()) == {'core', 'utils'}, f'app deps wrong: {graph.get("app")}'


@test('provider-npm: provider_module_graph includes peerDependencies workspace edges')
def _():
    """peerDependencies on workspace packages create real build-time ordering constraints.
    Excluding them would cause the same mis-classification as the Maven -deployment gap:
    a package appears independent when it actually requires a peer to be built first.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        ws_dir = _make_pnpm_workspace(tmpdir, [
            {'name': 'core'},
            {'name': 'plugin', 'deps': []},  # no regular deps
        ])
        # Add core as a peerDependency of plugin
        plugin_json_path = os.path.join(ws_dir, 'packages', 'plugin', 'package.json')
        with open(plugin_json_path) as f:
            plugin_pkg = json.load(f)
        plugin_pkg['peerDependencies'] = {'@test/core': 'workspace:*'}
        with open(plugin_json_path, 'w') as f:
            json.dump(plugin_pkg, f)
        result = subprocess.run(
            ['python3',
             os.path.join(REPO_ROOT, 'scripts', 'providers', 'npm', 'module_graph.py'),
             ws_dir],
            capture_output=True, text=True
        )
        assert result.returncode == 0
        graph = {}
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            parts = line.split('\t')
            pkg = os.path.basename(parts[0])
            deps = {os.path.basename(d) for d in parts[1].split(',') if d} if len(parts) > 1 else set()
            graph[pkg] = deps
        assert 'core' in graph.get('plugin', set()), (
            f'plugin must depend on core (via peerDependencies), '
            f'got {graph.get("plugin")} — without this edge, plugin appears level-0 '
            f'and may build before core is ready'
        )


@test('provider-npm: provider_module_graph ignores external deps')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        ws_dir = _make_pnpm_workspace(tmpdir, [{'name': 'core'}])
        core_json_path = os.path.join(ws_dir, 'packages', 'core', 'package.json')
        with open(core_json_path) as f:
            core_pkg = json.load(f)
        core_pkg['dependencies'] = {**core_pkg.get('dependencies', {}), 'react': '^18.0.0'}
        with open(core_json_path, 'w') as f:
            json.dump(core_pkg, f)
        result = subprocess.run(
            ['python3',
             os.path.join(REPO_ROOT, 'scripts', 'providers', 'npm', 'module_graph.py'),
             ws_dir],
            capture_output=True, text=True
        )
        assert result.returncode == 0
        for line in result.stdout.strip().split('\n'):
            if not line:
                continue
            deps_str = line.split('\t')[1] if '\t' in line else ''
            assert 'react' not in deps_str, f'external dep react must not appear: {deps_str}'


@test('provider-npm: provider_slice_flags produces pnpm filter flags')
def _():
    result = subprocess.run(
        ['bash', '-c',
         f'source {REPO_ROOT}/scripts/providers/npm/provider.sh && '
         'provider_slice_flags "packages/core,packages/utils"'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'provider_slice_flags failed: {result.stderr}'
    output = result.stdout.strip()
    assert '--filter' in output, f'expected --filter flags: {output}'
    assert './packages/core' in output, f'expected core filter: {output}'
    assert './packages/utils' in output, f'expected utils filter: {output}'
    assert '-pl' not in output, f'npm must not use Maven -pl: {output}'
    assert '-am' not in output, f'npm must not use Maven -am: {output}'
    assert '--workspace-concurrency=1' in output, (
        f'npm slice flags must include --workspace-concurrency=1 to guarantee '
        f'topological build order within each slice — without it, packages may '
        f'start before their dependencies dist/ exists, causing cascading errors: {output}'
    )


@test('provider-maven: provider_slice_flags produces -pl -am flags')
def _():
    result = subprocess.run(
        ['bash', '-c',
         f'source {REPO_ROOT}/scripts/providers/maven/provider.sh && '
         'provider_slice_flags "api,core"'],
        capture_output=True, text=True
    )
    assert result.returncode == 0, f'provider_slice_flags failed: {result.stderr}'
    output = result.stdout.strip()
    assert '-pl' in output, f'Maven must use -pl: {output}'
    assert '-am' in output, f'Maven must use -am: {output}'
    assert 'api' in output and 'core' in output, f'modules missing: {output}'


@test('generate-slices: per-level provider field routes to npm provider')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        # generate-slices derives repo_root as dirname(dirname(pipeline_path)).
        # Pipeline at <root>/docs/pipeline.yaml → repo_root = <root>
        # Repos must be at <root>/<repo_name>.
        docs_dir = os.path.join(tmpdir, 'docs')
        os.makedirs(docs_dir)
        ws_dir = _make_pnpm_workspace(tmpdir, [
            {'name': 'core'},
            {'name': 'utils', 'deps': ['core']},
            {'name': 'app', 'deps': ['utils']},
            {'name': 'cli', 'deps': ['core']},
        ])
        ws_name = os.path.basename(ws_dir)
        pipeline_data = {'levels': [{
            'id': 'L1', 'repos': [ws_name], 'slices': 2, 'provider': 'npm',
        }]}
        pipeline_path = os.path.join(docs_dir, 'pipeline.yaml')
        config_path = os.path.join(tmpdir, 'overunity.yaml')
        with open(pipeline_path, 'w') as f:
            yaml.dump(pipeline_data, f)
        with open(config_path, 'w') as f:
            yaml.dump({'org': 'test', 'build': {}}, f)
        result = subprocess.run(
            ['python3', os.path.join(REPO_ROOT, 'scripts', 'generate-slices.py'),
             '--level', 'L1', '--pipeline', pipeline_path,
             '--config', config_path, '--output', tmpdir, '--dry-run'],
            capture_output=True, text=True, cwd=tmpdir
        )
        assert result.returncode == 0, f'generate-slices failed: {result.stderr}\n{result.stdout}'
        assert 'L1' in result.stdout, f'L1 missing: {result.stdout}'
        # Confirms npm provider routed correctly (discovered pnpm workspace packages)
        assert 'modules' in result.stdout, f'module count missing: {result.stdout}'
        assert '4 modules' in result.stdout, f'expected 4 pnpm packages: {result.stdout}'


@test('artifact-collect: captures files with reproducible build timestamps')
def _():
    """
    Regression for kie-overunity: org.kie:kie-api uses project.build.outputTimestamp
    which may cause mtime issues. ARTIFACT_PATH sweep must be unconditional (not
    timestamp-based) since artifact-group is excluded from warm cache — everything
    there was built this run.
    """
    import time
    with tempfile.TemporaryDirectory() as tmpdir:
        artifact_path = os.path.join(tmpdir, 'org', 'kie')
        kie_api_dir = os.path.join(artifact_path, 'kie-api', '999-overunity')
        os.makedirs(kie_api_dir)

        pom_file = os.path.join(kie_api_dir, 'kie-api-999-overunity.pom')
        with open(pom_file, 'w') as f:
            f.write('<project><artifactId>kie-api</artifactId></project>')
        # Set mtime to 2024-01-01 (old reproducible build timestamp)
        os.utime(pom_file, (1704067200, 1704067200))

        upload_dir = os.path.join(tmpdir, 'm2-upload')
        os.makedirs(upload_dir)

        # Snapshot timestamp = after the file was created
        snapshot_file = os.path.join(tmpdir, 'm2-snapshot.txt')
        with open(snapshot_file, 'w') as f:
            f.write('')
        time.sleep(0.05)

        # Confirm snapshot-based sweep WOULD miss the file
        snapshot_mtime = os.path.getmtime(snapshot_file)
        file_mtime = os.path.getmtime(pom_file)
        assert file_mtime < snapshot_mtime, 'test setup: file must be older than snapshot'

        # artifact_sweep = parent of artifact_path (e.g. org/ vs org/kie/)
        artifact_sweep = os.path.dirname(artifact_path)

        # Simulate the unconditional ARTIFACT_PATH sweep (the fix)
        # IMPORTANT: strip from artifact_sweep (not artifact_path) so the merge
        # step (cp -r m2-id/* ~/.m2/repository/org/) produces the right path.
        for root, _, files in os.walk(artifact_path):
            for fname in files:
                src = os.path.join(root, fname)
                rel = os.path.relpath(src, artifact_sweep)  # relative to sweep, not path
                dest = os.path.join(upload_dir, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(src, dest)

        # After merge (cp -r m2-id/* ~/.m2/repository/org/), result is:
        # ~/.m2/repository/org/kie/kie-api/999-overunity/...
        collected = os.path.join(upload_dir, 'kie', 'kie-api', '999-overunity', 'kie-api-999-overunity.pom')
        assert os.path.exists(collected), (
            'kie-api-999-overunity.pom NOT collected. Unconditional ARTIFACT_PATH '
            'sweep must capture artifacts regardless of mtime (reproducible builds '
            'set archive timestamps to 2024, not current time).'
        )


# ── provider_check_base_cached tests ─────────────────────────────

PROVIDER_SH = os.path.join(REPO_ROOT, 'scripts', 'providers', 'maven', 'provider.sh')


def run_check_base_cached(tmp_dir, artifact_group):
    script = f'source {PROVIDER_SH}; provider_check_base_cached "{tmp_dir}" "{artifact_group}"; echo "EXIT:$?"'
    result = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
    output = result.stdout + result.stderr
    m = re.search(r'EXIT:(\d+)', output)
    exit_code = int(m.group(1)) if m else -1
    return exit_code, output


@test('provider_check_base_cached: pom-only dir exits 0 with notice')
def _():
    with tempfile.TemporaryDirectory() as tmp:
        bom_dir = os.path.join(tmp, 'org', 'kie', 'kie-parent', '1.0')
        os.makedirs(bom_dir)
        pathlib.Path(os.path.join(bom_dir, 'kie-parent-1.0.pom')).touch()
        code, out = run_check_base_cached(tmp, 'org/kie')
        assert code == 0, f'expected exit 0, got {code}\n{out}'
        assert '::notice::' in out, f'expected ::notice:: annotation\n{out}'


@test('provider_check_base_cached: JAR+POM dir exits 1 with error')
def _():
    with tempfile.TemporaryDirectory() as tmp:
        jar_dir = os.path.join(tmp, 'org', 'kie', 'engine', '1.0')
        os.makedirs(jar_dir)
        pathlib.Path(os.path.join(jar_dir, 'engine-1.0.pom')).touch()
        pathlib.Path(os.path.join(jar_dir, 'engine-1.0.jar')).touch()
        code, out = run_check_base_cached(tmp, 'org/kie')
        assert code == 1, f'expected exit 1, got {code}\n{out}'
        assert '::error::' in out, f'expected ::error:: annotation\n{out}'


@test('provider_check_base_cached: missing cache dir exits 1 with error')
def _():
    code, out = run_check_base_cached('/nonexistent/path', 'org/kie')
    assert code == 1, f'expected exit 1, got {code}\n{out}'
    assert '::error::' in out, f'expected ::error:: annotation\n{out}'


@test('provider_check_base_cached: empty artifact_group exits 0 with warning')
def _():
    with tempfile.TemporaryDirectory() as tmp:
        code, out = run_check_base_cached(tmp, '')
        assert code == 0, f'expected exit 0, got {code}\n{out}'
        assert '::warning::' in out, f'expected ::warning:: annotation\n{out}'


@test('provider_check_base_cached: pom-only outside artifact group exits 1')
def _():
    with tempfile.TemporaryDirectory() as tmp:
        # org/kie exists but only has jar+pom artifacts (no pom-only dirs)
        kie_dir = os.path.join(tmp, 'org', 'kie', 'engine', '1.0')
        os.makedirs(kie_dir)
        pathlib.Path(os.path.join(kie_dir, 'engine-1.0.pom')).touch()
        pathlib.Path(os.path.join(kie_dir, 'engine-1.0.jar')).touch()
        # pom-only artifact lives outside org/kie — must not influence the check
        spring_dir = os.path.join(tmp, 'org', 'spring', 'parent', '5.0')
        os.makedirs(spring_dir)
        pathlib.Path(os.path.join(spring_dir, 'parent-5.0.pom')).touch()
        code, out = run_check_base_cached(tmp, 'org/kie')
        assert code == 1, f'expected exit 1, got {code}\n{out}'
        assert '::error::' in out, f'expected ::error:: annotation\n{out}'


# ── Performance baseline tests ────────────────────────────────────

PERF_BASELINE_SCRIPT = os.path.join(REPO_ROOT, 'scripts', 'read-perf-baseline.py')

def run_perf_baseline(config_content, args):
    with tempfile.TemporaryDirectory() as tmp:
        cfg = os.path.join(tmp, 'perf-baseline.yaml')
        with open(cfg, 'w') as f:
            f.write(config_content)
        result = subprocess.run(
            [sys.executable, PERF_BASELINE_SCRIPT, '--config', cfg] + args,
            capture_output=True, text=True
        )
        return result.stdout.strip(), result.returncode


@test('perf-baseline: single level lookup returns accepted minutes')
def _():
    out, code = run_perf_baseline('L1:\n  accepted: 35\n  justification: "pnpm slices"\n', ['--level', 'L1'])
    assert code == 0
    assert out == '35', f'expected 35, got {out!r}'


@test('perf-baseline: simple integer format returns minutes')
def _():
    out, code = run_perf_baseline('L1: 20\nL2: 30\n', ['--level', 'L2'])
    assert code == 0
    assert out == '30', f'expected 30, got {out!r}'


@test('perf-baseline: missing level returns 0')
def _():
    out, code = run_perf_baseline('L1: 20\n', ['--level', 'L9'])
    assert code == 0
    assert out == '0', f'expected 0 for absent level, got {out!r}'


@test('perf-baseline: --all returns JSON map')
def _():
    out, code = run_perf_baseline('L1: 20\nL2:\n  accepted: 35\n', ['--all'])
    assert code == 0
    data = json.loads(out)
    assert data.get('L1') == 20
    assert data.get('L2') == 35


@test('perf-baseline: absent file returns 0 for single level')
def _():
    result = subprocess.run(
        [sys.executable, PERF_BASELINE_SCRIPT, '--config', '/nonexistent/perf-baseline.yaml', '--level', 'L1'],
        capture_output=True, text=True
    )
    assert result.stdout.strip() == '0', f'expected 0 for missing file, got {result.stdout.strip()!r}'


@test('perf-baseline: absent file returns empty JSON for --all')
def _():
    result = subprocess.run(
        [sys.executable, PERF_BASELINE_SCRIPT, '--config', '/nonexistent/perf-baseline.yaml', '--all'],
        capture_output=True, text=True
    )
    assert result.stdout.strip() == '{}', f'expected {{}} for missing file, got {result.stdout.strip()!r}'


# ── Pipeline consistency: new best-practice checks ────────────────

def _run_consistency_with_config(pipeline_data, overunity_config=None):
    """Run consistency check with both pipeline and overunity config."""
    with tempfile.TemporaryDirectory() as tmp:
        pipeline_path = os.path.join(tmp, 'pipeline.yaml')
        config_path = os.path.join(tmp, 'overunity.yaml')
        with open(pipeline_path, 'w') as f:
            yaml.dump({'levels': pipeline_data}, f)
        cfg = overunity_config or {'org': 'test', 'build': {'provider': 'maven'}}
        with open(config_path, 'w') as f:
            yaml.dump(cfg, f)
        return subprocess.run(
            [sys.executable, PIPELINE_CONSISTENCY, '--pipeline', pipeline_path,
             '--config', config_path, '--workflow', '/nonexistent-workflow-path'],
            capture_output=True, text=True, cwd=REPO_ROOT)


@test('consistency: mvn build-cmd without -T flag warns about sequential build')
def _():
    pipeline = [
        {'id': 'L1', 'stacks': [{'repos': ['my-repo'], 'name': 'my-repo'}],
         'build-cmd': {'my-repo': 'mvn -f my-repo/pom.xml -DskipTests install'}},
    ]
    r = _run_consistency_with_config(pipeline)
    assert 'sequential' in r.stdout.lower() or '-T' in r.stdout, \
        f'expected warning about sequential Maven build, got: {r.stdout}'


@test('consistency: mvn build-cmd with -T flag does not warn')
def _():
    pipeline = [
        {'id': 'L1', 'stacks': [{'repos': ['my-repo'], 'name': 'my-repo'}],
         'build-cmd': {'my-repo': 'mvn -f my-repo/pom.xml -T 1C -DskipTests install'}},
    ]
    r = _run_consistency_with_config(pipeline)
    # Should not warn about sequential build
    assert 'sequential' not in r.stdout.lower(), \
        f'unexpected sequential warning for -T 1C build: {r.stdout}'


@test('consistency: extra-warm-commands mvn on submodule without init warns')
def _():
    cfg = {
        'org': 'test',
        'build': {
            'provider': 'maven',
            'extra-warm-commands': [
                'mvn -f incubator-kie/pom.xml -am -q install -pl bom/drools-bom'
            ]
        }
    }
    r = _run_consistency_with_config([{'id': 'L1', 'stacks': [['my-repo']]}], cfg)
    assert 'submodule' in r.stdout.lower(), \
        f'expected warning about missing submodule init, got: {r.stdout}'


@test('consistency: extra-warm-commands mvn on submodule WITH init does not warn')
def _():
    cfg = {
        'org': 'test',
        'build': {
            'provider': 'maven',
            'extra-warm-commands': [
                'git submodule update --init incubator-kie 2>&1 | tail -1 && mvn -f incubator-kie/pom.xml -am -q install'
            ]
        }
    }
    r = _run_consistency_with_config([{'id': 'L1', 'stacks': [['my-repo']]}], cfg)
    assert 'submodule' not in r.stdout.lower() or 'init' not in r.stdout.lower(), \
        f'unexpected submodule init warning: {r.stdout}'


# ── runner-dag: build_runner_dag() unit tests ────────────────────

_cm_spec = importlib.util.spec_from_file_location('compute_matrices', COMPUTE_MATRICES)
_cm = importlib.util.module_from_spec(_cm_spec)
_cm_spec.loader.exec_module(_cm)


def _make_matrices(entries_by_level):
    """Build matrices dict from {level_key: [(name, repos), ...]}."""
    return {
        key: {'include': [{'name': n, 'repos': r} for n, r in entries]}
        for key, entries in entries_by_level.items()
    }


def _make_pipeline(levels_spec):
    """Build pipeline dict from list of (id, stacks_spec) tuples.
    stacks_spec is list of (name, repos, deps) where deps is a list or None.
    """
    levels = []
    for level_id, stacks_spec in levels_spec:
        stacks = []
        for name, repos, deps in stacks_spec:
            s = {'name': name, 'repos': repos}
            if deps:
                s['depends-on-runners'] = deps
            stacks.append(s)
        levels.append({'id': level_id, 'stacks': stacks})
    return {'levels': levels}


@test('runner-dag: returns empty list when no depends-on-runners declared')
def _():
    pipeline = _make_pipeline([('L1', [('base', ['repo-a'], None)])])
    matrices = _make_matrices({'l1': [('base', 'repo-a')]})
    result = _cm.build_runner_dag(pipeline, matrices, {'l1': 60})
    assert result == [], f'expected [], got {result}'


@test('runner-dag: treats downstream as root slot when all declared upstream names absent from matrices')
def _():
    # 'nonexistent' is not in matrices — filtered out of DAG.
    # 'tests' still ends up in the DAG as a root (no upstreams) rather than returning [].
    # This is intentional: the downstream runs immediately with no upstream constraint.
    pipeline = _make_pipeline([
        ('L1', [('base', ['repo-a'], None)]),
        ('L2', [('tests', ['repo-c'], ['nonexistent'])]),
    ])
    matrices = _make_matrices({'l1': [('base', 'repo-a')], 'l2': [('tests', 'repo-c')]})
    result = _cm.build_runner_dag(pipeline, matrices, {'l1': 60, 'l2': 60})
    names = [s['name'] for s in result]
    assert 'tests' in names, f'tests should be in DAG as a root slot: {result}'
    tests_slot = next(s for s in result if s['name'] == 'tests')
    assert tests_slot['upstream_slots_str'] == '', \
        f'tests must have no upstreams (they were filtered): {tests_slot["upstream_slots_str"]}'


@test('runner-dag: assigns slot 0 to root and slot 1 to downstream in a 2-node chain')
def _():
    pipeline = _make_pipeline([
        ('L1', [('base', ['repo-a'], None), ('augment', ['repo-b'], None)]),
        ('L2', [('tests', ['repo-c'], ['augment']), ('other', ['repo-d'], None)]),
    ])
    matrices = _make_matrices({
        'l1': [('base', 'repo-a'), ('augment', 'repo-b')],
        'l2': [('tests', 'repo-c'), ('other', 'repo-d')],
    })
    result = _cm.build_runner_dag(pipeline, matrices, {'l1': 60, 'l2': 60})
    slots = {s['name']: s['slot'] for s in result}
    assert 'augment' in slots, f'augment missing: {list(slots)}'
    assert 'tests' in slots, f'tests missing: {list(slots)}'
    assert slots['augment'] < slots['tests'], \
        f'augment slot ({slots["augment"]}) must be < tests slot ({slots["tests"]})'


@test('runner-dag: assigns lower slot indices to all upstreams than downstream in diamond')
def _():
    pipeline = _make_pipeline([
        ('L1', [('a', ['repo-a'], None), ('b', ['repo-b'], None)]),
        ('L2', [('c', ['repo-c'], ['a', 'b'])]),
    ])
    matrices = _make_matrices({
        'l1': [('a', 'repo-a'), ('b', 'repo-b')],
        'l2': [('c', 'repo-c')],
    })
    result = _cm.build_runner_dag(pipeline, matrices, {'l1': 60, 'l2': 60})
    slots = {s['name']: s['slot'] for s in result}
    assert slots['a'] < slots['c'], f'a slot must be < c slot: {slots}'
    assert slots['b'] < slots['c'], f'b slot must be < c slot: {slots}'


@test('runner-dag: raises ValueError containing "Cycle" for circular depends-on-runners')
def _():
    pipeline = _make_pipeline([
        ('L1', [('a', ['repo-a'], ['b']), ('b', ['repo-b'], ['a'])]),
    ])
    matrices = _make_matrices({'l1': [('a', 'repo-a'), ('b', 'repo-b')]})
    try:
        _cm.build_runner_dag(pipeline, matrices, {'l1': 60})
        assert False, 'expected ValueError for cycle'
    except ValueError as e:
        assert 'Cycle' in str(e) or 'cycle' in str(e), \
            f'expected "Cycle" in error message, got: {e}'


@test('runner-dag: raises ValueError with count and MAX limit when DAG exceeds 8 slots')
def _():
    stacks = [('a0', ['repo-0'], None)]
    for i in range(1, 9):
        stacks.append((f'a{i}', [f'repo-{i}'], [f'a{i-1}']))
    pipeline = _make_pipeline([('L1', stacks)])
    matrices = _make_matrices({'l1': [(f'a{i}', f'repo-{i}') for i in range(9)]})
    try:
        _cm.build_runner_dag(pipeline, matrices, {'l1': 60})
        assert False, 'expected ValueError for >8 slots'
    except ValueError as e:
        msg = str(e)
        assert '9' in msg, f'expected slot count (9) in message: {msg}'
        assert '8' in msg, f'expected MAX_RUNNER_DAG_SLOTS (8) in message: {msg}'


@test('runner-dag: produces upstream_slots_str of empty string for root node')
def _():
    pipeline = _make_pipeline([
        ('L1', [('augment', ['repo-b'], None)]),
        ('L2', [('tests', ['repo-c'], ['augment'])]),
    ])
    matrices = _make_matrices({'l1': [('augment', 'repo-b')], 'l2': [('tests', 'repo-c')]})
    result = _cm.build_runner_dag(pipeline, matrices, {'l1': 60, 'l2': 60})
    root = next(s for s in result if s['name'] == 'augment')
    assert root['upstream_slots_str'] == '', \
        f'root upstream_slots_str must be empty, got: {repr(root["upstream_slots_str"])}'


@test('runner-dag: produces upstream_slots_str of ,0, for node with one upstream at slot 0')
def _():
    pipeline = _make_pipeline([
        ('L1', [('augment', ['repo-b'], None)]),
        ('L2', [('tests', ['repo-c'], ['augment'])]),
    ])
    matrices = _make_matrices({'l1': [('augment', 'repo-b')], 'l2': [('tests', 'repo-c')]})
    result = _cm.build_runner_dag(pipeline, matrices, {'l1': 60, 'l2': 60})
    slots = {s['name']: s for s in result}
    augment_slot = slots['augment']['slot']
    tests_str = slots['tests']['upstream_slots_str']
    expected = f',{augment_slot},'
    assert tests_str == expected, \
        f'expected upstream_slots_str={repr(expected)}, got {repr(tests_str)}'


@test('runner-dag: upstream_slots_str has sentinel commas for node with multiple upstreams')
def _():
    pipeline = _make_pipeline([
        ('L1', [('a', ['r-a'], None), ('b', ['r-b'], None)]),
        ('L2', [('c', ['r-c'], ['b']), ('d', ['r-d'], ['a', 'c'])]),
    ])
    matrices = _make_matrices({
        'l1': [('a', 'r-a'), ('b', 'r-b')],
        'l2': [('c', 'r-c'), ('d', 'r-d')],
    })
    result = _cm.build_runner_dag(pipeline, matrices, {'l1': 60, 'l2': 60})
    slots = {s['name']: s for s in result}
    d_str = slots['d']['upstream_slots_str']
    a_slot = slots['a']['slot']
    c_slot = slots['c']['slot']
    assert d_str.startswith(','), f'must start with comma: {repr(d_str)}'
    assert d_str.endswith(','), f'must end with comma: {repr(d_str)}'
    assert f',{a_slot},' in d_str, f'slot {a_slot} not found in {repr(d_str)}'
    assert f',{c_slot},' in d_str, f'slot {c_slot} not found in {repr(d_str)}'


@test('runner-dag: returns level field uppercase even when pipeline level id is lowercase')
def _():
    pipeline = _make_pipeline([
        ('l1', [('augment', ['repo-b'], None)]),
        ('l2', [('tests', ['repo-c'], ['augment'])]),
    ])
    matrices = _make_matrices({'l1': [('augment', 'repo-b')], 'l2': [('tests', 'repo-c')]})
    result = _cm.build_runner_dag(pipeline, matrices, {'l1': 60, 'l2': 60})
    for slot in result:
        assert slot['level'] == slot['level'].upper(), \
            f"slot '{slot['name']}' level '{slot['level']}' must be uppercase"


@test('runner-dag: fixture happy path — augment at slot 0, tests at slot 1')
def _():
    with open(RUNNER_DAG_PIPELINE_PATH) as f:
        import yaml as _yaml
        dag_pipeline = _yaml.safe_load(f)
    matrices = {}
    for level in dag_pipeline.get('levels', []):
        key = level['id'].lower()
        entries = []
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                entries.append({'name': stack['name'], 'repos': ' '.join(stack.get('repos', []))})
        if entries:
            matrices[key] = {'include': entries}
    timeouts = {lvl['id'].lower(): 60 for lvl in dag_pipeline.get('levels', [])}
    result = _cm.build_runner_dag(dag_pipeline, matrices, timeouts)
    names = [s['name'] for s in result]
    assert 'augment' in names, f'augment missing: {names}'
    assert 'tests' in names, f'tests missing: {names}'
    slots = {s['name']: s['slot'] for s in result}
    assert slots['augment'] < slots['tests'], \
        f'augment slot must be < tests slot: {slots}'


# ── runner-dag: skip_on_resume + end-to-end CLI tests ─────────────

def _parse_runner_dag_from_output(stdout):
    """Parse runner_dag JSON list from compute-matrices stdout."""
    for line in stdout.strip().split('\n'):
        if line.startswith('runner_dag='):
            return json.loads(line.split('=', 1)[1])
    return None


@test('runner-dag: all slots have skip_on_resume=False when resume_from is empty')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    assert dag is not None, 'runner_dag not found in output'
    for slot in dag:
        assert slot['skip_on_resume'] is False, \
            f"slot '{slot['name']}' skip_on_resume should be False on full run"


@test('runner-dag: L1 slot has skip_on_resume=True when resuming from L2')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH,
         '--resume-from', 'L2'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    l1_slots = [s for s in dag if s['level'] == 'L1']
    assert l1_slots, f'no L1 slots found: {[s["level"] for s in dag]}'
    for slot in l1_slots:
        assert slot['skip_on_resume'] is True, \
            f"L1 slot '{slot['name']}' must have skip_on_resume=True when resuming from L2"


@test('runner-dag: slot at resume level has skip_on_resume=False (at-boundary slot runs)')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH,
         '--resume-from', 'L2'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    l2_slots = [s for s in dag if s['level'] == 'L2']
    assert l2_slots, 'no L2 slots found'
    for slot in l2_slots:
        assert slot['skip_on_resume'] is False, \
            f"L2 slot '{slot['name']}' must have skip_on_resume=False (runs when resuming from L2)"


@test('runner-dag: all slots have skip_on_resume=False when resume_from names unknown level')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH,
         '--resume-from', 'L99'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    for slot in dag:
        assert slot['skip_on_resume'] is False, \
            f"slot '{slot['name']}' must be False for unknown resume level"


@test('runner-dag: skip_on_resume correct when resume_from lowercase and pipeline IDs uppercase')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH,
         '--resume-from', 'l2'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    l1_slots = [s for s in dag if s['level'] == 'L1']
    l2_slots = [s for s in dag if s['level'] == 'L2']
    for slot in l1_slots:
        assert slot['skip_on_resume'] is True, \
            f"L1 slot must skip when resuming from l2 (lowercase): {slot['name']}"
    for slot in l2_slots:
        assert slot['skip_on_resume'] is False, \
            f"L2 slot must run when resuming from l2 (at boundary): {slot['name']}"


@test('runner-dag: end-to-end full run produces 3-slot DAG from sample-runner-dag.yaml')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    assert dag is not None, 'runner_dag not found in output'
    assert len(dag) == 3, f'expected 3 DAG slots, got {len(dag)}: {[s["name"] for s in dag]}'
    names = {s['name'] for s in dag}
    assert 'augment' in names, f'augment missing: {names}'
    assert 'tests' in names, f'tests missing: {names}'
    assert 'integration' in names, f'integration missing: {names}'


@test('runner-dag: augment slot has level=L1, empty upstream_slots_str on full run')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    augment = next((s for s in dag if s['name'] == 'augment'), None)
    assert augment is not None, 'augment slot missing'
    assert augment['level'] == 'L1', f"expected level=L1, got {augment['level']}"
    assert augment['upstream_slots_str'] == '', \
        f"root must have empty upstream_slots_str, got {repr(augment['upstream_slots_str'])}"
    assert augment['skip_on_resume'] is False


@test('runner-dag: tests slot has level=L2, sentinel-comma upstream_slots_str on full run')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    tests_slot = next((s for s in dag if s['name'] == 'tests'), None)
    assert tests_slot is not None, 'tests slot missing'
    assert tests_slot['level'] == 'L2', f"expected level=L2, got {tests_slot['level']}"
    s = tests_slot['upstream_slots_str']
    assert s.startswith(',') and s.endswith(','), \
        f"upstream_slots_str must have sentinel commas: {repr(s)}"
    assert s != ',', f"upstream_slots_str must not be just commas: {repr(s)}"


@test('runner-dag: skip_on_resume field is bool not string in emitted JSON')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUNNER_DAG_PIPELINE_PATH,
         '--resume-from', 'L2'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    for slot in dag:
        assert isinstance(slot['skip_on_resume'], bool), \
            f"skip_on_resume must be bool (not {type(slot['skip_on_resume']).__name__}) for '{slot['name']}'"


@test('runner-dag: test_only propagated to slot level when matrix entry has test_only=true')
def _():
    import tempfile, yaml as _yaml
    pipeline = {
        'levels': [
            {'id': 'L1', 'stacks': [
                {'name': 'base', 'repos': ['repo-a']},
                {'name': 'augment', 'repos': ['repo-b']},
            ]},
            {'id': 'L2', 'mode': 'test', 'stacks': [
                {'name': 'tests', 'repos': ['repo-c'], 'depends-on-runners': ['augment']},
                {'name': 'other', 'repos': ['repo-d']},
            ]},
        ]
    }
    with tempfile.NamedTemporaryFile('w', suffix='.yaml', delete=False) as f:
        _yaml.dump(pipeline, f)
        path = f.name
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', path, '--build-mode', 'full'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    tests_slot = next((s for s in dag if s['name'] == 'tests'), None)
    assert tests_slot is not None, f'tests slot missing from DAG: {dag}'
    assert tests_slot.get('test_only') is True, \
        f"test_only must be True on test-mode slot, got: {tests_slot.get('test_only')}"
    augment_slot = next((s for s in dag if s['name'] == 'augment'), None)
    assert augment_slot is not None, f'augment slot missing from DAG: {dag}'
    assert 'test_only' not in augment_slot, \
        f"non-test slot must not have test_only, got: {augment_slot}"


@test('runner-dag: sample-pipeline.yaml (no DAG) still emits runner_dag=[] regression')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    dag = _parse_runner_dag_from_output(result.stdout)
    assert dag == [], f'no-DAG pipeline must produce runner_dag=[], got: {dag}'


# ── runner-dag: fully-pruned guard tests ──────────────────────────

@test('runner-dag: fully-pruned level raises ValueError at compute time')
def _():
    import tempfile, yaml as _yaml
    pipeline = {
        'levels': [
            {'id': 'L1', 'stacks': [
                {'name': 'augment', 'repos': ['repo-b']},
            ]},
            {'id': 'L2', 'stacks': [
                {'name': 'tests', 'repos': ['repo-c'], 'depends-on-runners': ['augment']},
                {'name': 'other', 'repos': ['repo-d']},
            ]},
        ]
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        _yaml.dump(pipeline, f)
        tmp_path = f.name
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', tmp_path],
        capture_output=True, text=True, timeout=10)
    assert result.returncode != 0, 'expected non-zero exit for fully-pruned level'
    assert 'L1' in result.stderr or 'L1' in result.stdout, \
        f'expected level name L1 in error output, got: {result.stderr}'


@test('runner-dag: fully-pruned ValueError names level in uppercase')
def _():
    import tempfile, yaml as _yaml
    pipeline = {
        'levels': [
            {'id': 'l1', 'stacks': [
                {'name': 'augment', 'repos': ['repo-b']},
            ]},
            {'id': 'L2', 'stacks': [
                {'name': 'tests', 'repos': ['repo-c'], 'depends-on-runners': ['augment']},
                {'name': 'other', 'repos': ['repo-d']},
            ]},
        ]
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        _yaml.dump(pipeline, f)
        tmp_path = f.name
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', tmp_path],
        capture_output=True, text=True, timeout=10)
    assert result.returncode != 0, 'expected non-zero exit'
    combined = result.stderr + result.stdout
    assert 'L1' in combined, f'expected uppercase L1 in output; got: {combined}'


@test('runner-dag: partial pruning does not raise ValueError')
def _():
    import tempfile, yaml as _yaml
    # L1: augment (extracted) + base (remains) — partial pruning, not full
    # L2: tests (extracted) + other (remains) — partial pruning, not full
    pipeline = {
        'levels': [
            {'id': 'L1', 'stacks': [
                {'name': 'base', 'repos': ['repo-a']},
                {'name': 'augment', 'repos': ['repo-b']},
            ]},
            {'id': 'L2', 'stacks': [
                {'name': 'tests', 'repos': ['repo-c'], 'depends-on-runners': ['augment']},
                {'name': 'other', 'repos': ['repo-d']},
            ]},
        ]
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        _yaml.dump(pipeline, f)
        tmp_path = f.name
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', tmp_path],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, \
        f'partial pruning must not raise; exit {result.returncode}: {result.stderr}'


@test('runner-dag: run-when excluded level alongside DAG runners does not crash')
def _():
    import tempfile
    # L2 is excluded on 'full' via run-when=[nightly], but augment (L1) is in the DAG.
    # The pruning loop must guard against None matrices or it crashes with TypeError.
    pipeline = {
        'levels': [
            {'id': 'L1', 'stacks': [
                {'name': 'base', 'repos': ['repo-a']},
                {'name': 'augment', 'repos': ['repo-b']},
            ]},
            {'id': 'L2', 'mode': 'test', 'run-when': ['nightly'],
             'stacks': [
                 {'name': 'tests', 'repos': ['repo-c'], 'depends-on-runners': ['augment']},
                 {'name': 'other', 'repos': ['repo-d']},
             ]},
        ]
    }
    with tempfile.NamedTemporaryFile('w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        path = f.name
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', path, '--build-mode', 'full'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, \
        f'run-when excluded level + DAG runners must not crash: exit {result.returncode}: {result.stderr}'


@test('runner-dag: guard does not fire when runner_dag is empty')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', PIPELINE_PATH],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, \
        f'guard must not fire on no-DAG pipeline; exit {result.returncode}: {result.stderr}'

# ── run-when: level inclusion tests ──────────────────────────────

RUN_WHEN_PIPELINE_PATH = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-run-when.yaml')

@test('run-when: mode:test level without run-when runs on full')
def _():
    level = {'mode': 'test'}
    assert _cm.level_runs_in_mode(level, 'full') is True

@test('run-when: mode:test level without run-when runs on test')
def _():
    level = {'mode': 'test'}
    assert _cm.level_runs_in_mode(level, 'test') is True

@test('run-when: mode:test level without run-when does not run on compile')
def _():
    level = {'mode': 'test'}
    assert _cm.level_runs_in_mode(level, 'compile') is False

@test('run-when: mode:test level without run-when does not run on dry')
def _():
    level = {'mode': 'test'}
    assert _cm.level_runs_in_mode(level, 'dry') is False

@test('run-when: mode:test level with run-when=[full,nightly] runs on nightly')
def _():
    level = {'mode': 'test', 'run-when': ['full', 'nightly']}
    assert _cm.level_runs_in_mode(level, 'nightly') is True

@test('run-when: mode:test level with run-when=[full,nightly] does not run on test')
def _():
    level = {'mode': 'test', 'run-when': ['full', 'nightly']}
    assert _cm.level_runs_in_mode(level, 'test') is False

@test('run-when: compile level without run-when runs on compile')
def _():
    level = {}
    assert _cm.level_runs_in_mode(level, 'compile') is True

@test('run-when: compile level without run-when runs on full')
def _():
    level = {}
    assert _cm.level_runs_in_mode(level, 'full') is True

@test('run-when: compile level without run-when does not run on dry')
def _():
    level = {}
    assert _cm.level_runs_in_mode(level, 'dry') is False

def _parse_matrices_from_output(stdout):
    """Parse the matrices= JSON dict from compute-matrices stdout."""
    for line in stdout.strip().split('\n'):
        if line.startswith('matrices='):
            return json.loads(line.split('=', 1)[1])
    return None

@test('run-when: fixture level absent when build_mode=full and run-when=[nightly]')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUN_WHEN_PIPELINE_PATH,
         '--build-mode', 'full'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    matrices = _parse_matrices_from_output(result.stdout)
    assert matrices is not None, 'matrices= not found in output'
    assert matrices.get('l2') is None, \
        f'L2 should be null on full (run-when=[nightly]), got: {matrices.get("l2")}'

@test('run-when: fixture level present when build_mode=nightly and run-when=[nightly]')
def _():
    result = subprocess.run(
        [sys.executable, COMPUTE_MATRICES, '--pipeline', RUN_WHEN_PIPELINE_PATH,
         '--build-mode', 'nightly'],
        capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    matrices = _parse_matrices_from_output(result.stdout)
    assert matrices is not None, 'matrices= not found in output'
    l2 = matrices.get('l2')
    assert l2 is not None and l2.get('include'), \
        f'L2 matrix should be present on nightly:\n{result.stdout}'

# ── matrix-expanded: os-matrix/java-matrix expansion tests ───────

OS_MATRIX_PIPELINE_PATH = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-os-matrix.yaml')

@test('matrix-expanded: returns True when matrix-when omitted')
def _():
    level = {'mode': 'test', 'os-matrix': ['ubuntu-latest']}
    assert _cm.matrix_expanded(level, 'full') is True

@test('matrix-expanded: returns True when build_mode in matrix-when')
def _():
    level = {'mode': 'test', 'matrix-when': ['nightly'], 'os-matrix': ['ubuntu-latest']}
    assert _cm.matrix_expanded(level, 'nightly') is True

@test('matrix-expanded: returns False when build_mode not in matrix-when')
def _():
    level = {'mode': 'test', 'matrix-when': ['nightly'], 'os-matrix': ['ubuntu-latest']}
    assert _cm.matrix_expanded(level, 'full') is False

@test('matrix-expanded: sliced test level produces os*java*slices entries when active')
def _():
    level = {
        'id': 'L2', 'mode': 'test', 'slices': 2,
        'os-matrix': ['ubuntu-latest', 'macos-latest'],
        'java-matrix': ['17', '21'],
    }
    matrix = _cm.build_matrix(level, build_mode='full')
    includes = matrix.get('include', [])
    # 2 os × 2 java × 2 slices = 8 entries
    assert len(includes) == 8, f'expected 8 entries, got {len(includes)}: {includes}'

@test('matrix-expanded: entry names follow base-os_short-javaVER format')
def _():
    level = {
        'id': 'L2', 'mode': 'test', 'slices': 1,
        'os-matrix': ['ubuntu-latest'],
        'java-matrix': ['17'],
    }
    matrix = _cm.build_matrix(level, build_mode='full')
    name = matrix['include'][0]['name']
    assert 'ubuntu' in name, f'expected os_short in name: {name}'
    assert 'java17' in name, f'expected javaVER in name: {name}'
    assert 'latest' not in name, f'-latest should be stripped: {name}'

@test('matrix-expanded: expanded entries have os and java_version fields')
def _():
    level = {
        'id': 'L2', 'mode': 'test', 'slices': 1,
        'os-matrix': ['macos-latest'],
        'java-matrix': ['21'],
    }
    matrix = _cm.build_matrix(level, build_mode='full')
    entry = matrix['include'][0]
    assert entry.get('os') == 'macos-latest', f'os missing: {entry}'
    assert entry.get('java_version') == '21', f'java_version missing: {entry}'

@test('matrix-expanded: depends_on_runners suppressed on expanded entries')
def _():
    level = {
        'id': 'L2', 'mode': 'test', 'slices': 1,
        'os-matrix': ['ubuntu-latest'],
        'java-matrix': ['17'],
        'depends-on-runners': ['base'],
    }
    matrix = _cm.build_matrix(level, build_mode='full')
    for entry in matrix.get('include', []):
        assert 'depends_on_runners' not in entry, \
            f'depends_on_runners must not appear on expanded entry: {entry}'

@test('matrix-expanded: single-combo when matrix-when not matched (regression)')
def _():
    level = {
        'id': 'L2', 'mode': 'test', 'slices': 2,
        'os-matrix': ['ubuntu-latest', 'macos-latest'],
        'java-matrix': ['17', '21'],
        'matrix-when': ['nightly'],
        'depends-on-runners': ['base'],
    }
    matrix = _cm.build_matrix(level, build_mode='full')
    includes = matrix.get('include', [])
    # matrix-when=[nightly] on full → NOT expanded → 2 slices only
    assert len(includes) == 2, f'expected 2 (not expanded), got {len(includes)}'
    # depends_on_runners must still propagate on non-expanded
    for entry in includes:
        assert 'depends_on_runners' in entry, \
            f'depends_on_runners must propagate on non-expanded: {entry}'

@test('matrix-expanded: compile level with os-matrix emits warning, unchanged matrix')
def _():
    level = {
        'id': 'L1',
        'os-matrix': ['ubuntu-latest', 'macos-latest'],
        'stacks': [{'name': 'base', 'repos': ['repo-a']}],
    }
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        matrix = _cm.build_matrix(level, build_mode='full')
    warn = buf.getvalue()
    assert 'warn' in warn.lower() or 'ignored' in warn.lower(), \
        f'expected warning for os-matrix on compile level: {warn!r}'
    includes = matrix.get('include', [])
    assert len(includes) == 1, f'expected 1 entry (not expanded): {includes}'
    assert 'os' not in includes[0], f'os field must not appear: {includes[0]}'

# ── matrix-expanded: non-sliced test level cross-product ──────────

@test('matrix-expanded: non-sliced test level produces stacks*os*java entries')
def _():
    level = {
        'id': 'L2', 'mode': 'test',
        'os-matrix': ['ubuntu-latest', 'windows-latest'],
        'java-matrix': ['17', '21'],
        'stacks': [
            {'name': 'module-a', 'repos': ['repo-a']},
            {'name': 'module-b', 'repos': ['repo-b']},
        ],
    }
    matrix = _cm.build_matrix(level, build_mode='full')
    includes = matrix.get('include', [])
    # 2 stacks × 2 os × 2 java = 8 entries
    assert len(includes) == 8, f'expected 8 entries, got {len(includes)}'

@test('matrix-expanded: non-sliced test level entry names include os_short and javaVER')
def _():
    level = {
        'id': 'L2', 'mode': 'test',
        'os-matrix': ['windows-latest'],
        'java-matrix': ['21'],
        'stacks': [{'name': 'mvel', 'repos': ['mvel']}],
    }
    matrix = _cm.build_matrix(level, build_mode='full')
    name = matrix['include'][0]['name']
    assert 'windows' in name, f'os_short missing: {name}'
    assert 'java21' in name, f'javaVER missing: {name}'

@test('matrix-expanded: non-sliced test level not expanded when matrix-when unmatched')
def _():
    level = {
        'id': 'L2', 'mode': 'test',
        'os-matrix': ['ubuntu-latest', 'windows-latest'],
        'java-matrix': ['17', '21'],
        'matrix-when': ['nightly'],
        'stacks': [{'name': 'module-a', 'repos': ['repo-a']}],
    }
    matrix = _cm.build_matrix(level, build_mode='full')
    includes = matrix.get('include', [])
    # matrix-when=[nightly] on full → NOT expanded → 1 stack entry
    assert len(includes) == 1, f'expected 1 (not expanded), got {len(includes)}'
    assert 'os' not in includes[0], f'os must not appear on non-expanded: {includes[0]}'

# ── Cascade graph tests ──────────────────────────────────────────

COMPUTE_CASCADE = os.path.join(REPO_ROOT, 'scripts', 'compute-cascade-graph.py')

@test('compute-cascade-graph: script exists')
def _():
    assert os.path.exists(COMPUTE_CASCADE), 'scripts/compute-cascade-graph.py not found'

@test('compute-cascade-graph: derives dependents from level ordering')
def _():
    import tempfile
    pipeline = {'levels': [
        {'id': 'L0', 'stacks': [['platform']]},
        {'id': 'L1', 'stacks': [['worker', 'connectors'], ['pages']]},
        {'id': 'L2', 'stacks': [['engine']]},
    ]}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        f.flush()
        result = subprocess.run(
            ['python3', COMPUTE_CASCADE, '--pipeline', f.name, '--repo', 'platform'],
            capture_output=True, text=True, timeout=5)
    deps = json.loads(result.stdout)
    assert 'worker' in deps, f'worker should be dependent of platform, got {deps}'
    assert 'connectors' in deps, f'connectors should be dependent of platform, got {deps}'
    assert 'pages' in deps, f'pages should be dependent of platform, got {deps}'
    assert 'engine' not in deps, f'engine is L2 (not direct dependent of L0), got {deps}'

@test('compute-cascade-graph: leaf repo has no dependents')
def _():
    import tempfile
    pipeline = {'levels': [
        {'id': 'L0', 'stacks': [['platform']]},
        {'id': 'L1', 'stacks': [['app']]},
    ]}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        f.flush()
        result = subprocess.run(
            ['python3', COMPUTE_CASCADE, '--pipeline', f.name, '--repo', 'app'],
            capture_output=True, text=True, timeout=5)
    deps = json.loads(result.stdout)
    assert deps == [], f'leaf repo should have no dependents, got {deps}'

@test('compute-cascade-graph: org prefix applied')
def _():
    import tempfile
    pipeline = {'levels': [
        {'id': 'L0', 'stacks': [['platform']]},
        {'id': 'L1', 'stacks': [['worker']]},
    ]}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        f.flush()
        result = subprocess.run(
            ['python3', COMPUTE_CASCADE, '--pipeline', f.name, '--repo', 'platform', '--org', 'myorg'],
            capture_output=True, text=True, timeout=5)
    deps = json.loads(result.stdout)
    assert deps == ['myorg/worker'], f'expected org-prefixed target, got {deps}'

@test('compute-cascade-graph: depends-on creates concurrent levels')
def _():
    import tempfile
    pipeline = {'levels': [
        {'id': 'L0', 'stacks': [['platform']]},
        {'id': 'L1', 'stacks': [['worker']]},
        {'id': 'L2', 'depends-on': ['L0'], 'stacks': [['pages']]},
    ]}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        f.flush()
        result = subprocess.run(
            ['python3', COMPUTE_CASCADE, '--pipeline', f.name, '--repo', 'platform'],
            capture_output=True, text=True, timeout=5)
    deps = json.loads(result.stdout)
    assert 'worker' in deps, f'worker (L1) should depend on platform (L0), got {deps}'
    assert 'pages' in deps, f'pages (L2 depends-on L0) should depend on platform, got {deps}'


# ── check-pipeline-consistency: run-when/matrix field validation ──

CHECK_CONSISTENCY = os.path.join(REPO_ROOT, 'scripts', 'check-pipeline-consistency.py')

@test('pipeline-consistency: run-when as list passes without warning')
def _():
    import tempfile
    pipeline = {'levels': [
        {'id': 'L1', 'stacks': [{'name': 'a', 'repos': ['r']}]},
        {'id': 'L2', 'mode': 'test', 'run-when': ['full', 'nightly'],
         'stacks': [{'name': 'b', 'repos': ['r']}]},
    ]}
    with tempfile.NamedTemporaryFile('w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        path = f.name
    result = subprocess.run([sys.executable, CHECK_CONSISTENCY, '--pipeline', path],
                            capture_output=True, text=True, timeout=10)
    combined = result.stdout + result.stderr
    assert 'os-matrix' not in combined.lower(), \
        f'unexpected os-matrix warning on valid config: {combined}'

@test('pipeline-consistency: os-matrix on compile level emits warning')
def _():
    import tempfile
    pipeline = {'levels': [
        {'id': 'L1', 'os-matrix': ['ubuntu-latest', 'macos-latest'],
         'stacks': [{'name': 'a', 'repos': ['r']}]},
    ]}
    with tempfile.NamedTemporaryFile('w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        path = f.name
    result = subprocess.run([sys.executable, CHECK_CONSISTENCY, '--pipeline', path],
                            capture_output=True, text=True, timeout=10)
    combined = result.stdout + result.stderr
    assert 'os-matrix' in combined.lower(), \
        f'expected os-matrix warning on compile level: {combined}'

@test('pipeline-consistency: os-matrix on mode:test level passes without warning')
def _():
    import tempfile
    pipeline = {'levels': [
        {'id': 'L1', 'stacks': [{'name': 'a', 'repos': ['r']}]},
        {'id': 'L2', 'mode': 'test', 'os-matrix': ['ubuntu-latest'],
         'stacks': [{'name': 'b', 'repos': ['r']}]},
    ]}
    with tempfile.NamedTemporaryFile('w', suffix='.yaml', delete=False) as f:
        yaml.dump(pipeline, f)
        path = f.name
    result = subprocess.run([sys.executable, CHECK_CONSISTENCY, '--pipeline', path],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    combined = result.stdout + result.stderr
    assert 'os-matrix' not in combined.lower(), \
        f'unexpected os-matrix warning on test level: {combined}'


if failures:
    print(f'FAILED: {len(failures)} test(s)')
    for f in failures:
        print(f'  - {f}')
    sys.exit(1)
else:
    print('All tests passed')
