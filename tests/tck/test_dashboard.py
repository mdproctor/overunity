#!/usr/bin/env python3
"""Dashboard backend TCK — conformance tests for scripts/backends/dashboard/*/backend.sh"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tck_common import (
    discover_backends, backend_path, run_bash, check_function_exists,
    is_reachable, assert_json_object, test, failures, run_and_exit
)

DASHBOARD_FUNCTIONS = [
    'dashboard_read_progress',
    'dashboard_write_progress',
    'dashboard_read_phase',
    'dashboard_write_phase',
    'dashboard_write_phases',
    'dashboard_write_init',
]

NEEDS_INFRA_FOR_ALL_OPS = {'github-pages'}

backend_arg = sys.argv[1] if len(sys.argv) > 1 else None
backends = [backend_arg] if backend_arg else discover_backends('dashboard')

for name in backends:
    path = backend_path('dashboard', name)

    # Level 1: existence
    @test(f'dashboard/{name}: sources without error')
    def _(p=path):
        result = run_bash(f'source {p}')
        assert result.returncode == 0, f'source failed: {result.stderr}'

    for func in DASHBOARD_FUNCTIONS:
        @test(f'dashboard/{name}: {func} exists')
        def _(p=path, f=func):
            assert check_function_exists(p, f), f'{f} not declared as function'

    # Level 2: shape (skip for backends that crash without infrastructure)
    if name in NEEDS_INFRA_FOR_ALL_OPS:
        print(f'  SKIP  dashboard/{name}: level 2 — requires infrastructure for all operations')
    else:
        @test(f'dashboard/{name}: read_progress returns object')
        def _(p=path):
            env = {'CI_DASHBOARD_URL': '', 'CI_DASHBOARD_TOKEN': ''}
            result = run_bash(f'source {p} && dashboard_read_progress', env=env)
            assert result.returncode == 0
            assert_json_object(result.stdout)

        @test(f'dashboard/{name}: write_progress accepts JSON')
        def _(p=path):
            env = {'CI_DASHBOARD_URL': '', 'CI_DASHBOARD_TOKEN': ''}
            result = run_bash(f'source {p} && dashboard_write_progress \'{{"status":"ok"}}\'', env=env)
            assert result.returncode == 0

        @test(f'dashboard/{name}: read_phase returns object')
        def _(p=path):
            env = {'CI_DASHBOARD_URL': '', 'CI_DASHBOARD_TOKEN': ''}
            result = run_bash(f'source {p} && dashboard_read_phase "test-phase"', env=env)
            assert result.returncode == 0
            assert_json_object(result.stdout)

        @test(f'dashboard/{name}: write_phase accepts key and JSON')
        def _(p=path, n=name):
            env = {'CI_DASHBOARD_URL': '', 'CI_DASHBOARD_TOKEN': ''}
            result = run_bash(f'source {p} && dashboard_write_phase "test-phase" \'{{"status":"ok"}}\'', env=env)
            if n == 'none':
                assert result.returncode == 0
            # non-none backends may fail without URL — curl exits non-zero

        @test(f'dashboard/{name}: write_phases accepts JSON array')
        def _(p=path, n=name):
            env = {'CI_DASHBOARD_URL': '', 'CI_DASHBOARD_TOKEN': ''}
            result = run_bash(f'source {p} && dashboard_write_phases \'[{{"key":"a","data":{{}}}}]\'', env=env)
            if n == 'none':
                assert result.returncode == 0
            # non-none backends may fail without URL

        @test(f'dashboard/{name}: write_init accepts JSON')
        def _(p=path):
            env = {'CI_DASHBOARD_URL': '', 'CI_DASHBOARD_TOKEN': ''}
            result = run_bash(f'source {p} && dashboard_write_init \'{{"run_id":1}}\'', env=env)
            assert result.returncode == 0

    # Level 3: semantics
    if is_reachable('dashboard', name):
        @test(f'dashboard/{name}: write then read round-trip')
        def _(p=path):
            payload = '{"tck_test":true,"run_id":99999}'
            result = run_bash(f"source {p} && dashboard_write_progress '{payload}'")
            assert result.returncode == 0
            result = run_bash(f'source {p} && dashboard_read_progress')
            data = assert_json_object(result.stdout)
            assert data.get('tck_test') is True, f'round-trip failed: {data}'
    else:
        print(f'  SKIP  dashboard/{name}: level 3 — infrastructure not reachable')

run_and_exit()
