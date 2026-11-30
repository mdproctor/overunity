#!/usr/bin/env python3
"""
assemble-storage-payload.py — transform dashboard progress into storage flush payload.

Reads the dashboard progress JSON and produces the storage flush payload
schema defined in backends/storage/INTERFACE.md.

Usage:
  python3 scripts/assemble-storage-payload.py --progress /tmp/progress.json --finished 2026-11-30T10:45:00Z
"""

import argparse
import json
import sys
from datetime import datetime, timezone


def assemble(progress_data, finished_time):
    current = progress_data.get('current', {})
    if not current:
        return None

    started = current.get('started', '')
    duration_s = 0
    if started and finished_time:
        try:
            t_start = datetime.fromisoformat(started.replace('Z', '+00:00'))
            t_end = datetime.fromisoformat(finished_time.replace('Z', '+00:00'))
            duration_s = int((t_end - t_start).total_seconds())
        except (ValueError, TypeError):
            duration_s = sum(p.get('duration_s', 0) for p in current.get('phases', []))

    phases_raw = current.get('phases', [])
    conclusion = 'success'
    for p in phases_raw:
        if p.get('status') == 'failure':
            conclusion = 'failure'
            break

    phases = []
    all_heal_events = []
    for p in phases_raw:
        stats = p.get('stats', {})
        test_errors = stats.get('test_errors', [])
        failed_tests = [e['test'] for e in test_errors if isinstance(e, dict) and 'test' in e]
        flaky_count = stats.get('tests_flaky', 0)
        flaky_tests = failed_tests[:flaky_count] if flaky_count > 0 else []

        phases.append({
            'name': p['name'],
            'status': p.get('status', 'unknown'),
            'duration_s': p.get('duration_s', 0),
            'tests_run': stats.get('tests_run', p.get('tests_run', 0)),
            'tests_failed': stats.get('tests_failed', p.get('tests_failed', 0)),
            'tests_skipped': stats.get('tests_skipped', p.get('tests_skipped', 0)),
            'failed_tests': failed_tests,
            'flaky_tests': flaky_tests,
        })

        for he in stats.get('heal_events', []):
            all_heal_events.append({
                'phase': p['name'],
                'class': he.get('class', ''),
                'target': he.get('target', ''),
                'result': he.get('result', ''),
                'retry_outcome': he.get('retry_outcome', ''),
            })

    return {
        'run_id': current.get('run_id', 0),
        'repo': current.get('repo', ''),
        'commit': current.get('commit', ''),
        'branch': current.get('branch', ''),
        'started': started,
        'finished': finished_time,
        'duration_s': duration_s,
        'conclusion': conclusion,
        'build_mode': current.get('build_mode', current.get('test_mode', 'full')),
        'phases': phases,
        'heal_events': all_heal_events,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--progress', required=True, help='Path to progress JSON')
    parser.add_argument('--finished', required=True, help='ISO-8601 finish time')
    args = parser.parse_args()

    with open(args.progress) as f:
        progress = json.load(f)

    payload = assemble(progress, args.finished)
    if payload is None:
        print('{}')
        return

    print(json.dumps(payload))


if __name__ == '__main__':
    main()
