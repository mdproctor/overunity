#!/usr/bin/env python3
"""
init-dashboard.py — build CI dashboard init payload from pipeline.yaml.

Outputs JSON to stdout. The caller pipes it to curl for the actual write.
This separation keeps the script testable without network access.

Usage:
  python3 scripts/init-dashboard.py \
    --run-id 12345 --run-url "https://..." --commit "abc1234" \
    --resume-from "" --retry-count 0 \
    --pipeline pipeline.yaml \
    --old-progress /tmp/old-progress.json \
  | curl -sf -X PUT "$WORKER/progress" -H "..." -d @-
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone


def load_pipeline(pipeline_path):
    import yaml
    with open(pipeline_path) as f:
        return yaml.safe_load(f)


def phase_names_for_level(level, next_level=None):
    names = []
    if 'base' in level:
        names.append(level['base'])
    name_overrides = level.get('names', {})
    for stack in level.get('stacks', []):
        if isinstance(stack, dict):
            if 'test_slices' in stack:
                # The compile phase uses the repo name
                names.append(', '.join(stack['repos']))
            else:
                names.append(stack.get('name', ', '.join(stack['repos'])))
        elif isinstance(stack, str):
            names.append(stack)
        else:
            for repo in stack:
                names.append(name_overrides.get(repo, repo))
    if 'convergence' in level:
        names.append(level['convergence'])
    return names


def test_slice_names_for_level(level):
    """Get test slice names that should appear at the NEXT level.

    Handles three test_slices formats:
      - list of dicts (manual): [{name, modules}, ...]
      - integer (auto): N → repo-tests-a, repo-tests-b, ...
      - object (auto with pinning): {count: N, ...}
    """
    labels = 'abcdefghijklmnopqrstuvwxyz'
    names = []
    for stack in level.get('stacks', []):
        if isinstance(stack, dict) and 'test_slices' in stack:
            ts_config = stack['test_slices']
            if isinstance(ts_config, list):
                for ts in ts_config:
                    names.append(ts['name'])
            elif isinstance(ts_config, int):
                repo = stack['repos'][0]
                for i in range(ts_config):
                    names.append(f'{repo}-tests-{labels[i]}')
            elif isinstance(ts_config, dict):
                repo = stack['repos'][0]
                count = ts_config.get('count', 2)
                for i in range(count):
                    names.append(f'{repo}-tests-{labels[i]}')
    return names


def load_phases(pipeline):
    phases = []
    levels = pipeline.get('levels', [])
    for i, level in enumerate(levels):
        # Inject test slice names from the PREVIOUS level (they run at this level)
        if i > 0:
            phases.extend(test_slice_names_for_level(levels[i - 1]))
        phases.extend(phase_names_for_level(level))
    return phases


def phase_level_map(pipeline):
    """Return {phase_name: level_index} for in_progress inference."""
    mapping = {}
    levels = pipeline.get('levels', [])
    for i, level in enumerate(levels):
        if i > 0:
            for name in test_slice_names_for_level(levels[i - 1]):
                mapping[name] = i
        for name in phase_names_for_level(level):
            mapping[name] = i
    return mapping


def carry_forward_compile_data(dashboard_url, source_run_id, phase_list):
    """Fetch compile build's phase data and merge into test build phases."""
    if not dashboard_url or not source_run_id:
        return [{'name': p, 'status': 'pending'} for p in phase_list]

    try:
        import urllib.request
        resp = urllib.request.urlopen(f"{dashboard_url}/progress", timeout=10)
        data = json.loads(resp.read())
    except Exception:
        return [{'name': p, 'status': 'pending'} for p in phase_list]

    source = None
    current = data.get('current', {})
    if str(current.get('run_id')) == str(source_run_id):
        source = current
    else:
        for h in data.get('history', []):
            if str(h.get('run_id')) == str(source_run_id):
                source = h
                break

    if not source:
        return [{'name': p, 'status': 'pending'} for p in phase_list]

    source_phases = {p['name']: p for p in source.get('phases', [])}

    phases = []
    for p_name in phase_list:
        if p_name in source_phases:
            sp = dict(source_phases[p_name])
            sp['status'] = 'testing'
            sp['compiled_at'] = source.get('started')
            sp['compiled_duration_s'] = sp.pop('duration_s', None)
            sp['compiled_status'] = source_phases[p_name].get('status')
            sp['tests_run'] = 0
            sp['tests_failed'] = 0
            sp['tests_flaky'] = 0
            sp['test_duration_s'] = None
            phases.append(sp)
        else:
            phases.append({'name': p_name, 'status': 'pending'})

    return phases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-id', required=True, type=int)
    parser.add_argument('--run-url', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--resume-from', default='')
    parser.add_argument('--retry-count', type=int, default=0)
    parser.add_argument('--pipeline', default='pipeline.yaml')
    parser.add_argument('--old-progress', default=None)
    parser.add_argument('--build-mode', default='compile')
    parser.add_argument('--source-run-id', default='')
    args = parser.parse_args()

    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    old = {}
    if args.old_progress:
        try:
            with open(args.old_progress) as f:
                old = json.load(f)
        except Exception:
            old = {}

    history = old.get('history', [])
    prev = old.get('current')
    if prev and prev.get('run_id') and not prev.get('conclusion'):
        phases = prev.get('phases', [])
        entry = {
            'run_id': prev.get('run_id'),
            'run_url': prev.get('run_url'),
            'commit': prev.get('commit'),
            'started': prev.get('started', now),
            'ended': now,
            'resume_from': prev.get('resume_from'),
            'build_mode': prev.get('build_mode') or prev.get('test_mode'),
            'total_tests': sum(p.get('tests_run', 0) for p in phases),
            'total_modules': sum(p.get('modules', 0) for p in phases),
            'total_flaky': sum(p.get('tests_flaky', 0) for p in phases),
            'phases': phases,
        }
        for p in phases:
            if p.get('status') == 'in_progress':
                p['status'] = 'cancelled'
        failed = [p for p in phases if p.get('status') == 'failure']
        incomplete = [p for p in phases if p.get('status') in ('pending', 'cancelled') and not p.get('cached')]
        if failed:
            entry['conclusion'] = 'failure'
        elif incomplete:
            entry['conclusion'] = 'cancelled'
        elif any(p.get('status') == 'success' for p in phases):
            entry['conclusion'] = 'success'
        else:
            entry['conclusion'] = 'unknown'
        dur = prev.get('duration_s')
        if not dur and prev.get('started'):
            try:
                from datetime import datetime as dt
                s = dt.fromisoformat(prev['started'].replace('Z', '+00:00'))
                e = dt.fromisoformat(now.replace('Z', '+00:00'))
                dur = int((e - s).total_seconds())
            except Exception:
                pass
        if dur:
            entry['duration_s'] = dur
        history.insert(0, entry)

    # Retroactive fix: entries with no conclusion that have pending phases
    # were interrupted (cancelled). Only override entries WITHOUT a conclusion —
    # the finalize step sets the authoritative conclusion from workflow status.
    # Test slices stay "pending" on compile-only builds; overriding the
    # finalize's "success" with "cancelled" is wrong.
    for h in history:
        if not h.get('conclusion'):
            phases = h.get('phases', [])
            has_pending = any(p.get('status') in ('pending', 'in_progress')
                             and not p.get('cached') for p in phases)
            if has_pending:
                h['conclusion'] = 'cancelled'

    pipeline = load_pipeline(args.pipeline)
    phase_list = load_phases(pipeline)
    level_map = phase_level_map(pipeline)

    with open(args.pipeline) as f:
        topology_yaml = f.read()

    # On resume: carry forward previous run's phase data for levels before resume point
    prev_phase_map = {}
    cached_phases = set()
    if args.resume_from and history:
        resume_level_idx = None
        for i, level in enumerate(pipeline.get('levels', [])):
            if level.get('id') == args.resume_from:
                resume_level_idx = i
                break

        if resume_level_idx is not None:
            # Cache all levels before the resume point
            for level in pipeline.get('levels', [])[:resume_level_idx]:
                for name in phase_names_for_level(level):
                    cached_phases.add(name)
            # Also cache phases AT the resume level that passed in history
            # (per-repo resume may only rebuild failed repos, skipping the rest)
            resume_level = pipeline['levels'][resume_level_idx]
            for name in phase_names_for_level(resume_level):
                cached_phases.add(name)

        # Search history (most recent first) for best data per cached phase
        for entry in history[:10]:
            for p in entry.get('phases', []):
                if p.get('name') in cached_phases and p['name'] not in prev_phase_map:
                    if p.get('status') == 'success' and (p.get('duration_s') or p.get('tests_run')):
                        prev_phase_map[p['name']] = p

    if args.build_mode == 'test':
        dashboard_url = os.environ.get('CI_DASHBOARD_URL', '')
        phase_objects = carry_forward_compile_data(
            dashboard_url, args.source_run_id, phase_list)
    else:
        phase_objects = []
        for p_name in phase_list:
            if p_name in cached_phases:
                if p_name in prev_phase_map:
                    prev = dict(prev_phase_map[p_name])
                    prev['name'] = p_name
                    prev['cached'] = True
                    prev['status'] = 'success'
                else:
                    prev = {'name': p_name, 'status': 'success', 'cached': True}
                phase_objects.append(prev)
            else:
                phase_objects.append({'name': p_name, 'status': 'pending'})

        if phase_objects and not args.resume_from:
            phase_objects[0]['status'] = 'in_progress'
            phase_objects[0]['started'] = now

    for p in phase_objects:
        if p['name'] in level_map:
            p['level'] = level_map[p['name']]

    data = {
        'current': {
            'run_id': args.run_id,
            'run_url': args.run_url,
            'commit': args.commit,
            'started': now,
            'resume_from': args.resume_from or None,
            'retry_count': args.retry_count,
            'build_mode': args.build_mode,
            'source_run_id': args.source_run_id or None,
            'phases': phase_objects,
            'cicd.pipeline.name': os.environ.get('GITHUB_WORKFLOW', ''),
            'cicd.pipeline.run.id': str(args.run_id),
            'cicd.pipeline.run.url.full': args.run_url,
            'vcs.repository.url.full': f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ.get('GITHUB_REPOSITORY', '')}",
            'vcs.ref.head.revision': os.environ.get('GITHUB_SHA', args.commit),
            'vcs.ref.head.name': os.environ.get('GITHUB_REF_NAME', ''),
        },
        'history': history[:200],
        '_archives': old.get('_archives', []),
        'topology_yaml': topology_yaml,
    }

    json.dump(data, sys.stdout, indent=2)


if __name__ == '__main__':
    main()
