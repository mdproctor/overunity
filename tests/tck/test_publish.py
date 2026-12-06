#!/usr/bin/env python3
"""Publish backend TCK — conformance tests for scripts/backends/publish/*/backend.sh"""

import sys
import os
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tck_common import (
    discover_backends, backend_path, run_bash, check_function_exists,
    test, failures, run_and_exit
)

PUBLISH_FUNCTIONS = [
    'publish_upload',
    'publish_finalize',
    'publish_check',
]

backend_arg = sys.argv[1] if len(sys.argv) > 1 else None
backends = [backend_arg] if backend_arg else discover_backends('publish')

for name in backends:
    path = backend_path('publish', name)

    # Level 1: existence
    @test(f'publish/{name}: sources without error')
    def _(p=path):
        result = run_bash(f'source {p}')
        assert result.returncode == 0, f'source failed: {result.stderr}'

    for func in PUBLISH_FUNCTIONS:
        @test(f'publish/{name}: {func} exists')
        def _(p=path, f=func):
            assert check_function_exists(p, f), f'{f} not declared as function'

    # Level 2: shape
    @test(f'publish/{name}: check returns exit code')
    def _(p=path, n=name):
        env = {'OVERUNITY_PUBLISH_URL': '', 'OVERUNITY_PUBLISH_REPO': '',
               'GH_TOKEN': '', 'GITHUB_TOKEN': ''}
        result = run_bash(f'source {p} && publish_check', env=env)
        assert result.returncode in (0, 1), f'unexpected exit code: {result.returncode}'

    @test(f'publish/{name}: upload accepts key and path')
    def _(p=path, n=name):
        env = {'OVERUNITY_PUBLISH_URL': '', 'OVERUNITY_PUBLISH_REPO': '',
               'GH_TOKEN': '', 'GITHUB_TOKEN': '', 'R2_PACKAGES_TOKEN': '',
               'R2_PACKAGES_URL': ''}
        with tempfile.NamedTemporaryFile(suffix='.txt', delete=False) as f:
            f.write(b'tck test')
            tmppath = f.name
        try:
            result = run_bash(f'source {p} && publish_upload "tck/test.txt" "{tmppath}"', env=env)
            if n == 'none':
                assert result.returncode == 0, f'upload failed: {result.stderr}'
            # non-none backends may fail without URL — curl exits non-zero
        finally:
            os.unlink(tmppath)

    # Level 3: skipped by design — finalize does irreversible actions
    print(f'  SKIP  publish/{name}: level 3 — publish actions are irreversible')

run_and_exit()
