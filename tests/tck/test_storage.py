#!/usr/bin/env python3
"""Storage backend TCK — conformance tests for scripts/backends/storage/*/backend.sh"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tck_common import (
    discover_backends, backend_path, run_bash, check_function_exists,
    is_reachable, assert_json_array, assert_json_object, assert_keys,
    test, failures, run_and_exit
)

STORAGE_FUNCTIONS = [
    'storage_flush',
    'storage_query_builds',
    'storage_query_flaky_tests',
    'storage_query_heal_stats',
    'storage_query_health_score',
]

BUILDS_SCHEMA = {
    'run_id': int,
    'repo': str,
    'commit': str,
    'branch': str,
    'started': str,
    'duration_s': int,
    'conclusion': str,
    'failure_class': (str, type(None)),
    'health_score': (int, float, type(None)),
    'total_tests': int,
    'total_failed': int,
    'total_flaky': int,
    'total_heals': int,
    'build_time': (int, type(None)),
    'test_time': (int, type(None)),
    'phase_count': int,
}

FLAKY_SCHEMA = {
    'test_name': str,
    'test_class': str,
    'flake_count': int,
    'last_seen': str,
    'flake_rate': (int, float),
}

HEAL_SCHEMA = {
    'error_class': str,
    'total': int,
    'repaired': int,
    'repair_rate': (int, float),
    'retry_success': int,
    'retry_success_rate': (int, float),
}

HEALTH_SCHEMA = {
    'score': (int, float, type(None)),
    'build_count': int,
    'daily': list,
}

backend_arg = sys.argv[1] if len(sys.argv) > 1 else None
backends = [backend_arg] if backend_arg else discover_backends('storage')

for name in backends:
    path = backend_path('storage', name)

    # Level 1: existence
    @test(f'storage/{name}: sources without error')
    def _(p=path):
        result = run_bash(f'source {p}')
        assert result.returncode == 0, f'source failed: {result.stderr}'

    for func in STORAGE_FUNCTIONS:
        @test(f'storage/{name}: {func} exists')
        def _(p=path, f=func):
            assert check_function_exists(p, f), f'{f} not declared as function'

    # Level 2: shape
    @test(f'storage/{name}: flush accepts JSON')
    def _(p=path):
        env = {'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
        result = run_bash(f'source {p} && storage_flush \'{{"run_id":1}}\'', env=env)
        assert result.returncode == 0, f'flush failed: {result.stderr}'

    @test(f'storage/{name}: query_builds returns array')
    def _(p=path):
        env = {'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
        result = run_bash(f'source {p} && storage_query_builds "2026-01-01" 50', env=env)
        assert result.returncode == 0, f'query_builds failed: {result.stderr}'
        data = assert_json_array(result.stdout)
        for item in data:
            assert_keys(item, BUILDS_SCHEMA)

    @test(f'storage/{name}: query_flaky_tests returns array')
    def _(p=path):
        env = {'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
        result = run_bash(f'source {p} && storage_query_flaky_tests 30', env=env)
        assert result.returncode == 0
        data = assert_json_array(result.stdout)
        for item in data:
            assert_keys(item, FLAKY_SCHEMA)

    @test(f'storage/{name}: query_heal_stats returns array')
    def _(p=path):
        env = {'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
        result = run_bash(f'source {p} && storage_query_heal_stats 30', env=env)
        assert result.returncode == 0
        data = assert_json_array(result.stdout)
        for item in data:
            assert_keys(item, HEAL_SCHEMA)

    @test(f'storage/{name}: query_health_score returns object')
    def _(p=path):
        env = {'OVERUNITY_STORAGE_URL': '', 'OVERUNITY_STORAGE_TOKEN': ''}
        result = run_bash(f'source {p} && storage_query_health_score 7', env=env)
        assert result.returncode == 0
        data = assert_json_object(result.stdout)
        assert_keys(data, HEALTH_SCHEMA)

    # Level 3: semantics (requires infrastructure)
    if is_reachable('storage', name):
        @test(f'storage/{name}: flush then query round-trip')
        def _(p=path):
            import time
            fixture = '{"run_id":99999,"repo":"tck/test","commit":"abc123","branch":"main","started":"2026-01-01T00:00:00Z","finished":"2026-01-01T00:01:00Z","duration_s":60,"conclusion":"success","build_mode":"full","failure_class":null,"total_tests":10,"total_failed":0,"total_flaky":0,"total_heals":0,"health_score":1.0,"queue_time":null,"setup_time":null,"build_time":30,"test_time":30,"artifact_time":null,"phases":[],"heal_events":[]}'
            result = run_bash(f"source {p} && storage_flush '{fixture}'")
            assert result.returncode == 0, f'flush failed: {result.stderr}'
            time.sleep(1)
            result = run_bash(f'source {p} && storage_query_builds "2025-01-01" 100')
            builds = assert_json_array(result.stdout)
            assert any(b.get('run_id') == 99999 for b in builds), \
                f'flushed run_id=99999 not found in query results'
    else:
        print(f'  SKIP  storage/{name}: level 3 — infrastructure not reachable')

run_and_exit()
