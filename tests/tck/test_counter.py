#!/usr/bin/env python3
"""Counter backend TCK — conformance tests for scripts/backends/counter/*/backend.sh"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tck_common import (
    discover_backends, backend_path, run_bash, check_function_exists,
    is_reachable, assert_json_array, assert_json_object, assert_keys,
    test, failures, run_and_exit
)

COUNTER_FUNCTIONS = [
    'counter_record_build',
    'counter_record_heal',
    'counter_record_tests',
    'counter_query_sparkline',
    'counter_query_rates',
]

SPARKLINE_SCHEMA = {
    'ts': str,
    'value': (int, float),
    'run_id': int,
}

RATES_SCHEMA = {
    'metric': str,
    'window_days': int,
    'total': int,
    'succeeded': int,
    'rate': (int, float),
    'breakdown': dict,
}

backend_arg = sys.argv[1] if len(sys.argv) > 1 else None
backends = [backend_arg] if backend_arg else discover_backends('counter')

for name in backends:
    path = backend_path('counter', name)

    # Level 1: existence
    @test(f'counter/{name}: sources without error')
    def _(p=path):
        result = run_bash(f'source {p}')
        assert result.returncode == 0, f'source failed: {result.stderr}'

    for func in COUNTER_FUNCTIONS:
        @test(f'counter/{name}: {func} exists')
        def _(p=path, f=func):
            assert check_function_exists(p, f), f'{f} not declared as function'

    # Level 2: shape
    @test(f'counter/{name}: record_build accepts JSON')
    def _(p=path):
        env = {'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
        result = run_bash(f'source {p} && counter_record_build \'{{"run_id":1}}\'', env=env)
        assert result.returncode == 0

    @test(f'counter/{name}: record_heal accepts JSON')
    def _(p=path):
        env = {'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
        result = run_bash(
            f'source {p} && counter_record_heal \'{{"run_id":1,"heal_events":[]}}\'',
            env=env
        )
        assert result.returncode == 0

    @test(f'counter/{name}: record_tests accepts JSON')
    def _(p=path):
        env = {'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
        result = run_bash(
            f'source {p} && counter_record_tests \'{{"run_id":1,"total_tests":10}}\'',
            env=env
        )
        assert result.returncode == 0

    @test(f'counter/{name}: query_sparkline returns array')
    def _(p=path):
        env = {'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
        result = run_bash(f'source {p} && counter_query_sparkline build_duration 7', env=env)
        assert result.returncode == 0
        data = assert_json_array(result.stdout)
        for item in data:
            assert_keys(item, SPARKLINE_SCHEMA)

    @test(f'counter/{name}: query_rates returns object')
    def _(p=path):
        env = {'OVERUNITY_COUNTER_URL': '', 'OVERUNITY_COUNTER_TOKEN': ''}
        result = run_bash(f'source {p} && counter_query_rates heal_rate 7', env=env)
        assert result.returncode == 0
        stdout = result.stdout.strip()
        if stdout != '{}':
            data = assert_json_object(result.stdout)
            assert_keys(data, RATES_SCHEMA)
        else:
            assert_json_object(result.stdout)

    # Level 3: semantics
    if is_reachable('counter', name):
        @test(f'counter/{name}: record then query round-trip')
        def _(p=path):
            import time
            build_json = '{"run_id":99999,"repo":"tck/test","started":"2026-01-01T00:00:00Z","duration_s":60,"conclusion":"success","total_tests":10,"total_failed":0,"total_flaky":0,"health_score":1.0}'
            result = run_bash(f"source {p} && counter_record_build '{build_json}'")
            assert result.returncode == 0
            time.sleep(1)
            result = run_bash(f'source {p} && counter_query_sparkline build_duration 7')
            data = assert_json_array(result.stdout)
            assert len(data) > 0, 'no sparkline data after record'
    else:
        print(f'  SKIP  counter/{name}: level 3 — infrastructure not reachable')

run_and_exit()
