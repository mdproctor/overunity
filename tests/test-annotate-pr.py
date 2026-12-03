#!/usr/bin/env python3
"""
Tests for PR annotation script.

Run: python3 tests/test-annotate-pr.py
"""

import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
ANNOTATE_SCRIPT = os.path.join(REPO_ROOT, 'scripts', 'annotate-pr.sh')
FIXTURE_FAILURE = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-storage-payload-failure.json')
FIXTURE_SUCCESS = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-storage-payload-success.json')
FIXTURE_CANCELLED = os.path.join(SCRIPT_DIR, 'fixtures', 'sample-storage-payload-cancelled.json')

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


def run_render(payload_path, env_overrides=None):
    """Run annotate-pr.sh in render-only mode and return the markdown output."""
    env = {
        'PR_NUMBER': '42',
        'GITHUB_RUN_ID': '99999',
        'GITHUB_SHA': 'abc1234def5678',
        'GITHUB_REPOSITORY': 'myorg/myrepo',
        'STORAGE_PAYLOAD': payload_path,
        'OVERUNITY_STORAGE_BACKEND': 'none',
        'CI_DASHBOARD_URL': '',
        'RENDER_ONLY': '1',
        'PATH': os.environ.get('PATH', ''),
    }
    if env_overrides:
        env.update(env_overrides)
    result = subprocess.run(
        ['bash', ANNOTATE_SCRIPT],
        capture_output=True, text=True, timeout=10, env=env)
    return result


# ── Comment rendering tests ──────────────────────────────────────

@test('render: failure build has marker comment')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '<!-- overunity-build:99999 -->' in result.stdout

@test('render: failure build shows failed status')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'Failed' in result.stdout

@test('render: failure build shows test counts')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '40 passed' in result.stdout
    assert '2 failed' in result.stdout
    assert '1 flaky' in result.stdout

@test('render: failure build shows test failure details section')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'com.example.FooTest#testBar' in result.stdout
    assert 'com.example.BazTest#testQux' in result.stdout

@test('render: failure build shows heal events section')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'corrupt_jar' in result.stdout
    assert 'Healed' in result.stdout

@test('render: success build shows passed status')
def _():
    result = run_render(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'Passed' in result.stdout

@test('render: success build has no failure details section')
def _():
    result = run_render(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'test failure' not in result.stdout.lower()

@test('render: success build has no heal section')
def _():
    result = run_render(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'self-healed' not in result.stdout.lower()
    assert 'corrupt_jar' not in result.stdout

@test('render: no PR number exits cleanly with no output')
def _():
    result = run_render(FIXTURE_SUCCESS, {'PR_NUMBER': ''})
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert result.stdout.strip() == '', f'expected no output, got: {result.stdout}'

@test('render: dashboard link included when URL set')
def _():
    result = run_render(FIXTURE_SUCCESS, {'CI_DASHBOARD_URL': 'https://dash.example.com'})
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'https://dash.example.com' in result.stdout
    assert 'View dashboard' in result.stdout

@test('render: no dashboard link when URL empty')
def _():
    result = run_render(FIXTURE_SUCCESS, {'CI_DASHBOARD_URL': ''})
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'View dashboard' not in result.stdout

@test('render: health score shown')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '0.92' in result.stdout

@test('render: duration formatted as minutes and seconds')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '4m 32s' in result.stdout

@test('render: flaky tests flagged in failure table')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    lines = result.stdout.split('\n')
    foo_line = [l for l in lines if 'FooTest#testBar' in l]
    assert len(foo_line) > 0, 'FooTest#testBar not found'
    assert 'Yes' in foo_line[0], f'flaky flag missing: {foo_line[0]}'

@test('render: collapsible details sections used')
def _():
    result = run_render(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '<details>' in result.stdout
    assert '</details>' in result.stdout

@test('render: cancelled build shows cancelled status')
def _():
    result = run_render(FIXTURE_CANCELLED)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert 'Cancelled' in result.stdout

@test('render: missing payload file exits with warning')
def _():
    result = run_render('/nonexistent/payload.json')
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    assert '::warning::' in result.stdout, f'expected warning, got: {result.stdout}'
    assert 'Overunity Build' not in result.stdout, 'should not render comment body'


def run_check_run_payload(payload_path, env_overrides=None):
    """Run annotate-pr.sh in check-run-payload mode and return the JSON."""
    env = {
        'PR_NUMBER': '42',
        'GITHUB_RUN_ID': '99999',
        'GITHUB_SHA': 'abc1234def5678',
        'GITHUB_REPOSITORY': 'myorg/myrepo',
        'STORAGE_PAYLOAD': payload_path,
        'OVERUNITY_STORAGE_BACKEND': 'none',
        'CI_DASHBOARD_URL': '',
        'CHECK_RUN_PAYLOAD_ONLY': '1',
        'PATH': os.environ.get('PATH', ''),
    }
    if env_overrides:
        env.update(env_overrides)
    result = subprocess.run(
        ['bash', ANNOTATE_SCRIPT],
        capture_output=True, text=True, timeout=10, env=env)
    return result


# ── Check Run payload tests ──────────────────────────────────────

@test('check-run: failure build has correct conclusion')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['conclusion'] == 'failure'

@test('check-run: success build has correct conclusion')
def _():
    result = run_check_run_payload(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['conclusion'] == 'success'

@test('check-run: title contains test counts')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert '42 tests' in data['output']['title']

@test('check-run: annotations present for failures')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    annotations = data['output']['annotations']
    assert len(annotations) == 2, f'expected 2 annotations, got {len(annotations)}'
    assert annotations[0]['annotation_level'] == 'failure'
    assert 'FooTest#testBar' in annotations[0]['message']

@test('check-run: no annotations for success build')
def _():
    result = run_check_run_payload(FIXTURE_SUCCESS)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert len(data['output']['annotations']) == 0

@test('check-run: name is Overunity Build')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['name'] == 'Overunity Build'

@test('check-run: summary contains comment markdown')
def _():
    result = run_check_run_payload(FIXTURE_FAILURE)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    summary = data['output']['summary']
    assert len(summary) > 0, 'summary should not be empty'
    assert 'Overunity Build' in summary
    assert '<!-- overunity-build:' not in summary

@test('check-run: cancelled build has correct conclusion')
def _():
    result = run_check_run_payload(FIXTURE_CANCELLED)
    assert result.returncode == 0, f'exit {result.returncode}: {result.stderr}'
    data = json.loads(result.stdout)
    assert data['conclusion'] == 'cancelled'


# ── Main ─────────────────────────────────────────────────────────

if __name__ == '__main__':
    print()
    if failures:
        print(f'\n{len(failures)} FAILED:')
        for f in failures:
            print(f'  {f}')
        sys.exit(1)
    else:
        print('\nAll tests passed.')
