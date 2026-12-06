#!/usr/bin/env python3
"""Cache backend TCK — conformance tests for scripts/backends/cache/*/backend.sh"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tck_common import (
    discover_backends, backend_path, run_bash, check_function_exists,
    is_reachable, test, failures, run_and_exit
)

CACHE_FUNCTIONS = [
    'cache_check',
    'cache_url',
]

backend_arg = sys.argv[1] if len(sys.argv) > 1 else None
backends = [backend_arg] if backend_arg else discover_backends('cache')

for name in backends:
    path = backend_path('cache', name)

    # Level 1: existence
    @test(f'cache/{name}: sources without error')
    def _(p=path):
        result = run_bash(f'source {p}')
        assert result.returncode == 0, f'source failed: {result.stderr}'

    for func in CACHE_FUNCTIONS:
        @test(f'cache/{name}: {func} exists')
        def _(p=path, f=func):
            assert check_function_exists(p, f), f'{f} not declared as function'

    # Level 2: shape
    @test(f'cache/{name}: check returns exit code')
    def _(p=path):
        result = run_bash(f'source {p} && cache_check')
        assert result.returncode in (0, 1), f'unexpected exit code: {result.returncode}'

    @test(f'cache/{name}: url returns string')
    def _(p=path):
        result = run_bash(f'source {p} && cache_url')
        assert result.returncode == 0
        assert isinstance(result.stdout.strip(), str)

    # Level 3: reachability test
    if is_reachable('cache', name):
        @test(f'cache/{name}: mirror URL is reachable')
        def _(p=path):
            result = run_bash(f'source {p} && cache_check')
            assert result.returncode == 0, 'cache_check failed — mirror unreachable'
    else:
        print(f'  SKIP  cache/{name}: level 3 — mirror not reachable')

run_and_exit()
