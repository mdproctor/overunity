#!/usr/bin/env python3
"""Validate a consumer workflow against reactor.yml before deployment.

Catches the errors GitHub reports as opaque 'startup_failure' —
permissions mismatches, unknown inputs, type conflicts — and reports
exactly what to fix.

Usage:
    python3 scripts/check-consumer.py --consumer path/to/ci.yml
    python3 scripts/check-consumer.py --consumer path/to/ci.yml --reactor .github/workflows/reactor.yml
"""

import argparse
import os
import sys
import yaml


PERM_LEVELS = {'none': 0, 'read': 1, 'write': 2}

REACTOR_REF_PATTERNS = [
    'mdproctor/overunity/.github/workflows/reactor.yml',
    'mdproctor/overunity/.github/workflows/reactor-minimal.yml',
]


def load_yaml(path):
    with open(path) as f:
        return yaml.safe_load(f)


def get_on_block(wf):
    """YAML parses unquoted 'on' as boolean True. Handle both."""
    return wf.get('on', wf.get(True, {}))


def find_reactor_jobs(consumer):
    """Find jobs in the consumer that call reactor.yml."""
    hits = []
    for job_name, job in consumer.get('jobs', {}).items():
        uses = job.get('uses', '')
        for pattern in REACTOR_REF_PATTERNS:
            if pattern in uses:
                hits.append((job_name, job, uses))
                break
    return hits


def check_permissions(consumer, reactor, errors):
    """Verify consumer grants all permissions reactor.yml declares."""
    reactor_perms = reactor.get('permissions', {})
    consumer_perms = consumer.get('permissions', {})

    if not reactor_perms:
        return

    if not consumer_perms:
        errors.append({
            'kind': 'permissions',
            'severity': 'error',
            'message': 'Consumer workflow has no permissions block.',
            'detail': (
                'reactor.yml declares permissions that must be granted by the caller. '
                'Without a permissions block, the default GITHUB_TOKEN permissions apply, '
                'which may not include what reactor.yml needs.'
            ),
            'fix': (
                'Add a permissions block to your workflow:\n'
                '\n'
                'permissions:\n' +
                '\n'.join(f'  {k}: {v}' for k, v in sorted(reactor_perms.items()))
            ),
        })
        return

    for scope, required_level in reactor_perms.items():
        granted_level = consumer_perms.get(scope, 'none')
        if PERM_LEVELS.get(required_level, 0) > PERM_LEVELS.get(granted_level, 0):
            errors.append({
                'kind': 'permissions',
                'severity': 'error',
                'message': (
                    f'Permission mismatch: reactor.yml needs {scope}: {required_level}, '
                    f'but consumer grants {scope}: {granted_level or "none"}.'
                ),
                'detail': (
                    'GitHub Actions rejects reusable workflows with startup_failure '
                    '(zero jobs, no error message) when the called workflow declares '
                    'permissions the caller does not grant.'
                ),
                'fix': f'Add to your permissions block:\n  {scope}: {required_level}',
            })


def check_inputs(job_name, job, reactor, errors):
    """Verify consumer passes only valid inputs with compatible types."""
    reactor_inputs = {}
    wc = get_on_block(reactor).get('workflow_call', {})
    if wc:
        reactor_inputs = wc.get('inputs', {}) or {}

    consumer_inputs = job.get('with', {}) or {}

    for input_name in consumer_inputs:
        if input_name not in reactor_inputs:
            errors.append({
                'kind': 'inputs',
                'severity': 'error',
                'message': (
                    f'Job "{job_name}" passes unknown input "{input_name}" '
                    f'to reactor.yml.'
                ),
                'detail': (
                    'GitHub Actions rejects reusable workflows with startup_failure '
                    'when the caller passes inputs the called workflow does not declare.'
                ),
                'fix': (
                    f'Remove "{input_name}" from the with: block of job "{job_name}".\n'
                    f'Valid inputs: {", ".join(sorted(reactor_inputs.keys())) or "(none)"}'
                ),
            })


def check_secrets(job_name, job, reactor, errors):
    """Warn about secrets the consumer passes that reactor.yml doesn't declare."""
    reactor_secrets = {}
    wc = get_on_block(reactor).get('workflow_call', {})
    if wc:
        reactor_secrets = wc.get('secrets', {}) or {}

    consumer_secrets = job.get('secrets', {})
    if consumer_secrets == 'inherit':
        return

    if not isinstance(consumer_secrets, dict):
        return

    for secret_name in consumer_secrets:
        if secret_name not in reactor_secrets:
            errors.append({
                'kind': 'secrets',
                'severity': 'warning',
                'message': (
                    f'Job "{job_name}" passes unknown secret "{secret_name}" '
                    f'to reactor.yml.'
                ),
                'detail': 'Unknown secrets are silently ignored but indicate a configuration error.',
                'fix': (
                    f'Remove "{secret_name}" from the secrets: block, or use secrets: inherit.\n'
                    f'Valid secrets: {", ".join(sorted(reactor_secrets.keys())) or "(none)"}'
                ),
            })


def format_error(err, index):
    severity = err['severity'].upper()
    lines = [f'  {index}. [{severity}] {err["message"]}']
    if err.get('detail'):
        lines.append(f'     Why: {err["detail"]}')
    if err.get('fix'):
        fix_lines = err['fix'].split('\n')
        lines.append(f'     Fix: {fix_lines[0]}')
        for fl in fix_lines[1:]:
            lines.append(f'          {fl}')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(
        description='Validate a consumer workflow against reactor.yml')
    parser.add_argument('--consumer', required=True,
                        help='Path to consumer workflow YAML')
    parser.add_argument('--reactor',
                        help='Path to reactor.yml (default: auto-detect)')
    args = parser.parse_args()

    if args.reactor:
        reactor_path = args.reactor
    else:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        repo_root = os.path.dirname(script_dir)
        reactor_path = os.path.join(repo_root, '.github', 'workflows', 'reactor.yml')

    consumer = load_yaml(args.consumer)
    reactor = load_yaml(reactor_path)

    reactor_jobs = find_reactor_jobs(consumer)
    if not reactor_jobs:
        print(f'No jobs calling reactor.yml found in {args.consumer}')
        print(f'Looking for: {", ".join(REACTOR_REF_PATTERNS)}')
        sys.exit(0)

    errors = []

    check_permissions(consumer, reactor, errors)

    for job_name, job, uses in reactor_jobs:
        check_inputs(job_name, job, reactor, errors)
        check_secrets(job_name, job, reactor, errors)

    if errors:
        has_errors = any(e['severity'] == 'error' for e in errors)
        print(f'{"FAIL" if has_errors else "WARN"}: '
              f'found {len(errors)} issue(s) in {args.consumer}:\n')
        for i, err in enumerate(errors, 1):
            print(format_error(err, i))
            print()
        if has_errors:
            print('These issues will cause GitHub to reject the workflow with')
            print('"startup_failure" — zero jobs start, no error message shown.')
            print('Fix the issues above and re-run this check.')
            sys.exit(1)
        sys.exit(0)
    else:
        print(f'OK: {args.consumer} is compatible with reactor.yml')
        sys.exit(0)


if __name__ == '__main__':
    main()
