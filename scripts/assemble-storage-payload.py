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


OTEL_RESULT_MAP = {
    'code_failure': 'failure',
    'test_failure': 'failure',
    'infra_failure': 'error',
    'infra_healed': 'error',
    'stale_cache': 'error',
    'timeout': 'timeout',
    'unknown': 'failure',
    'flaky_test': 'success',
}

OTEL_CONCLUSION_MAP = {
    'success': 'success',
    'failure': 'failure',
    'cancelled': 'cancellation',
}


def assemble(progress_data, finished_time, cancelled=False):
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
    if cancelled:
        conclusion = 'cancelled'
    else:
        conclusion = 'success'
        for p in phases_raw:
            if p.get('status') == 'failure':
                conclusion = 'failure'
                break

    phases = []
    all_heal_events = []
    total_tests = 0
    total_failed = 0
    total_flaky = 0
    total_build_time = 0
    total_test_time = 0
    failure_classes = {}

    for i, p in enumerate(phases_raw):
        tests_run = p.get('tests_run', 0)
        tests_failed = p.get('tests_failed', 0)
        tests_flaky = p.get('tests_flaky', 0)
        tests_skipped = p.get('tests_skipped', 0)

        fc = p.get('failure_class', '')
        if fc == 'flaky_test':
            tests_flaky = tests_failed
            tests_failed = 0

        total_tests += tests_run
        total_failed += tests_failed
        total_flaky += tests_flaky

        tb = p.get('timing_breakdown', {})
        build_time = tb.get('build_time')
        test_time = tb.get('test_time')
        if build_time is not None:
            total_build_time += build_time
        if test_time is not None:
            total_test_time += test_time

        if fc:
            failure_classes[fc] = failure_classes.get(fc, 0) + 1

        test_errors = p.get('test_errors', [])
        if not test_errors:
            stats = p.get('stats', {})
            test_errors = stats.get('test_errors', [])
        failed_tests = [e['test'] for e in test_errors if isinstance(e, dict) and 'test' in e]
        flaky_count = tests_flaky
        flaky_tests_list = failed_tests[:flaky_count] if flaky_count > 0 else []
        otel_task_type = 'test' if (fc == 'test_failure' or fc == 'flaky_test' or tests_flaky > 0 or (tests_run > 0 and tests_failed > 0)) else 'build'
        if fc:
            otel_task_result = OTEL_RESULT_MAP.get(fc, 'failure')
        elif p.get('status') == 'success':
            otel_task_result = 'success'
        else:
            otel_task_result = 'failure'

        phase_dict = {
            'name': p['name'],
            'level': i,
            'status': p.get('status', 'unknown'),
            'duration_s': p.get('duration_s', 0),
            'failure_class': fc or None,
            'tests_run': tests_run,
            'tests_failed': tests_failed,
            'tests_flaky': tests_flaky,
            'tests_skipped': tests_skipped,
            'build_time': build_time,
            'test_time': test_time,
            'failed_tests': failed_tests,
            'flaky_tests': flaky_tests_list,
            'test_results': p.get('test_results', []),
            'cicd.pipeline.task.name': p['name'],
            'cicd.pipeline.task.run.result': otel_task_result,
            'cicd.pipeline.task.type': otel_task_type,
        }
        if fc:
            phase_dict['overunity.failure.class'] = fc
        phases.append(phase_dict)

        phase_heal_events = p.get('heal_events', [])
        if phase_heal_events:
            for evt in phase_heal_events:
                if 'remedy_succeeded' not in evt and 'retry_outcome' in evt:
                    evt['remedy_succeeded'] = 1 if evt['retry_outcome'] == 'success' else 0
            all_heal_events.extend(phase_heal_events)
        else:
            sh = p.get('self_healing', {})
            if sh and 'result' in sh:
                classes = sh.get('classes', [])
                result = sh.get('result', '')
                for cls in classes:
                    all_heal_events.append({
                        'phase': p['name'],
                        'error_class': cls,
                        'detected': 1,
                        'remedy': None,
                        'remedy_attempted': 1,
                        'remedy_succeeded': 1 if result == 'success' else 0,
                    })

    dominant_fc = None
    if failure_classes:
        dominant_fc = max(failure_classes, key=failure_classes.get)

    test_pass_rate = 1.0 if total_tests == 0 else 1.0 - (total_failed / total_tests)
    heals_succeeded = sum(1 for h in all_heal_events
                          if h.get('remedy_succeeded', 0) == 1
                          or h.get('retry_outcome') == 'success')
    total_heals = len(all_heal_events)
    heal_success_rate = 1.0 if total_heals == 0 else heals_succeeded / total_heals
    no_infra_failures = 0.0 if any(
        p.get('failure_class') == 'infra_failure' for p in phases
    ) else 1.0
    health_score = round(0.6 * test_pass_rate + 0.3 * heal_success_rate + 0.1 * no_infra_failures, 3)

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
        'failure_class': dominant_fc,
        'total_tests': total_tests,
        'total_failed': total_failed,
        'total_flaky': total_flaky,
        'total_heals': total_heals,
        'health_score': health_score,
        'queue_time': None,
        'setup_time': None,
        'build_time': total_build_time if total_build_time > 0 else None,
        'test_time': total_test_time if total_test_time > 0 else None,
        'artifact_time': None,
        'phases': phases,
        'heal_events': all_heal_events,
        'cicd.pipeline.result': OTEL_CONCLUSION_MAP.get(conclusion, conclusion),
        'cicd.pipeline.name': current.get('cicd.pipeline.name', ''),
        'cicd.pipeline.run.id': str(current.get('run_id', '')),
        'cicd.pipeline.run.url.full': current.get('run_url', ''),
        'vcs.repository.url.full': current.get('vcs.repository.url.full', f"https://github.com/{current.get('repo', '')}"),
        'vcs.ref.head.revision': current.get('vcs.ref.head.revision', current.get('commit', '')),
        'vcs.ref.head.name': current.get('vcs.ref.head.name', current.get('branch', '')),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--progress', required=True, help='Path to progress JSON')
    parser.add_argument('--finished', required=True, help='ISO-8601 finish time')
    parser.add_argument('--cancelled', action='store_true',
        help='Build was cancelled — sets conclusion to cancelled')
    args = parser.parse_args()

    with open(args.progress) as f:
        progress = json.load(f)

    payload = assemble(progress, args.finished, cancelled=args.cancelled)
    if payload is None:
        print('{}')
        return

    print(json.dumps(payload))


if __name__ == '__main__':
    main()
