#!/usr/bin/env python3
"""Shared helpers for backend TCK suites."""

import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(SCRIPT_DIR))
BACKENDS_DIR = os.path.join(REPO_ROOT, 'scripts', 'backends')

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


def run_and_exit():
    print()
    if failures:
        print(f'FAILED: {len(failures)} test(s)')
        for f in failures:
            print(f'  - {f}')
        sys.exit(1)
    else:
        print('All tests passed')


def discover_backends(backend_type):
    type_dir = os.path.join(BACKENDS_DIR, backend_type)
    backends = []
    for entry in sorted(os.listdir(type_dir)):
        candidate = os.path.join(type_dir, entry, 'backend.sh')
        if os.path.isfile(candidate):
            backends.append(entry)
    return backends


def backend_path(backend_type, name):
    return os.path.join(BACKENDS_DIR, backend_type, name, 'backend.sh')


def run_bash(cmd, env=None, timeout=30):
    run_env = {**os.environ, **(env or {})}
    return subprocess.run(
        ['bash', '-c', cmd],
        capture_output=True, text=True, timeout=timeout, env=run_env
    )


def check_function_exists(backend_sh, func_name):
    result = run_bash(f'source {backend_sh} && type -t {func_name}')
    return result.returncode == 0 and result.stdout.strip() == 'function'


REACHABILITY_ENV = {
    'storage': 'OVERUNITY_STORAGE_URL',
    'dashboard': 'CI_DASHBOARD_URL',
    'events': 'CI_DASHBOARD_URL',
    'publish': 'OVERUNITY_PUBLISH_URL',
    'cache': None,
    'counter': 'OVERUNITY_COUNTER_URL',
}


def is_reachable(backend_type, name):
    if name == 'none':
        return False
    env_var = REACHABILITY_ENV.get(backend_type)
    if env_var is None:
        path = backend_path(backend_type, name)
        result = run_bash(f'source {path} && cache_check')
        return result.returncode == 0
    return bool(os.environ.get(env_var))


def assert_json_array(stdout):
    data = json.loads(stdout.strip())
    assert isinstance(data, list), f'expected array, got {type(data).__name__}'
    return data


def assert_json_object(stdout):
    data = json.loads(stdout.strip())
    assert isinstance(data, dict), f'expected object, got {type(data).__name__}'
    return data


def assert_keys(obj, schema):
    for key, expected_type in schema.items():
        assert key in obj, f'missing key: {key}'
        if isinstance(expected_type, tuple):
            assert isinstance(obj[key], expected_type), \
                f'{key}: expected one of {expected_type}, got {type(obj[key]).__name__}: {obj[key]!r}'
        else:
            assert isinstance(obj[key], expected_type), \
                f'{key}: expected {expected_type.__name__}, got {type(obj[key]).__name__}: {obj[key]!r}'


if __name__ == '__main__':
    @test('discover_backends: finds storage backends')
    def _():
        result = discover_backends('storage')
        assert 'none' in result, f'none not found: {result}'
        assert 'turso' in result, f'turso not found: {result}'

    @test('discover_backends: excludes dirs without backend.sh')
    def _():
        result = discover_backends('storage')
        for name in result:
            path = backend_path('storage', name)
            assert os.path.isfile(path), f'{path} not a file'

    @test('discover_backends: finds all 6 backend types')
    def _():
        for bt in ['storage', 'dashboard', 'events', 'publish', 'cache', 'counter']:
            result = discover_backends(bt)
            assert len(result) >= 1, f'{bt}: no backends found'
            assert 'none' in result, f'{bt}: none backend missing'

    @test('check_function_exists: storage_flush in none')
    def _():
        path = backend_path('storage', 'none')
        assert check_function_exists(path, 'storage_flush')

    @test('check_function_exists: bogus function')
    def _():
        path = backend_path('storage', 'none')
        assert not check_function_exists(path, 'nonexistent_func')

    @test('assert_json_array: valid array')
    def _():
        result = assert_json_array('[1, 2, 3]')
        assert result == [1, 2, 3]

    @test('assert_json_array: rejects object')
    def _():
        try:
            assert_json_array('{"a": 1}')
            assert False, 'should have raised'
        except AssertionError as e:
            assert 'expected array' in str(e)

    @test('assert_json_object: valid object')
    def _():
        result = assert_json_object('{"a": 1}')
        assert result == {"a": 1}

    @test('assert_json_object: rejects array')
    def _():
        try:
            assert_json_object('[1, 2]')
            assert False, 'should have raised'
        except AssertionError as e:
            assert 'expected object' in str(e)

    @test('assert_keys: validates types')
    def _():
        obj = {"name": "test", "count": 5, "rate": 0.5}
        assert_keys(obj, {"name": str, "count": int, "rate": (int, float)})

    @test('assert_keys: catches missing key')
    def _():
        try:
            assert_keys({"a": 1}, {"b": int})
            assert False, 'should have raised'
        except AssertionError as e:
            assert 'missing key' in str(e)

    @test('assert_keys: accepts None for nullable types')
    def _():
        obj = {"value": None}
        assert_keys(obj, {"value": (int, type(None))})

    run_and_exit()
