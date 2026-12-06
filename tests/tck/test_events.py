#!/usr/bin/env python3
"""Events backend TCK — conformance tests for scripts/backends/events/*/backend.sh"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tck_common import (
    discover_backends, backend_path, run_bash, check_function_exists,
    is_reachable, assert_json_array, test, failures, run_and_exit
)

EVENTS_FUNCTIONS = [
    'events_emit',
    'events_query',
]

backend_arg = sys.argv[1] if len(sys.argv) > 1 else None
backends = [backend_arg] if backend_arg else discover_backends('events')

for name in backends:
    path = backend_path('events', name)

    # Level 1: existence
    @test(f'events/{name}: sources without error')
    def _(p=path):
        result = run_bash(f'source {p}')
        assert result.returncode == 0, f'source failed: {result.stderr}'

    for func in EVENTS_FUNCTIONS:
        @test(f'events/{name}: {func} exists')
        def _(p=path, f=func):
            assert check_function_exists(p, f), f'{f} not declared as function'

    # Level 2: shape
    @test(f'events/{name}: emit accepts type and JSON')
    def _(p=path, n=name):
        env = {'CI_DASHBOARD_URL': '', 'OVERUNITY_EVENT_SUBSCRIBERS': '[]'}
        result = run_bash(
            f'source {p} && events_emit "build.started" \'{{"run_id":1}}\'',
            env=env
        )
        assert result.returncode == 0

    @test(f'events/{name}: query returns array')
    def _(p=path, n=name):
        env = {'CI_DASHBOARD_URL': ''}
        result = run_bash(
            f'source {p} && events_query "0" "build.*"',
            env=env
        )
        assert result.returncode == 0
        assert_json_array(result.stdout)

    # Level 3: semantics
    # github-artifacts supports local round-trip (file-based, no infra)
    if name == 'github-artifacts':
        @test(f'events/{name}: emit then query round-trip')
        def _(p=path):
            import time, tempfile
            events_file = tempfile.mktemp(suffix='.json')
            env = {'OVERUNITY_EVENTS_FILE': events_file}
            ts = str(int(time.time() * 1000) - 1000)
            result = run_bash(
                f'source {p} && events_emit "build.started" \'{{"run_id":99999}}\'',
                env=env
            )
            assert result.returncode == 0
            result = run_bash(f'source {p} && events_query "{ts}" "build.*"', env=env)
            events = assert_json_array(result.stdout)
            assert len(events) > 0, 'no events returned after emit'
            assert any(e.get('run_id') == 99999 for e in events), \
                f'emitted run_id=99999 not found: {events}'
            os.unlink(events_file)
    elif name == 'webhook':
        print(f'  SKIP  events/{name}: level 3 — push-only backend, no query')
    elif is_reachable('events', name):
        @test(f'events/{name}: emit then query round-trip')
        def _(p=path):
            import time
            ts = str(int(time.time() * 1000) - 1000)
            result = run_bash(
                f'source {p} && events_emit "build.started" \'{{"run_id":99999}}\''
            )
            assert result.returncode == 0
            time.sleep(1)
            result = run_bash(f'source {p} && events_query "{ts}" "build.*"')
            events = assert_json_array(result.stdout)
            assert len(events) > 0, 'no events returned after emit'
    else:
        print(f'  SKIP  events/{name}: level 3 — infrastructure not reachable')

run_and_exit()
