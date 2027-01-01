#!/usr/bin/env python3
"""Tests for provider setup lifecycle hooks."""
import os
import subprocess
import sys
import tempfile
import shutil

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
PROVIDERS_DIR = os.path.join(REPO_ROOT, 'scripts', 'providers')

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

def run_provider_fn(provider, fn_call, env=None, cwd=None):
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    cmd = f'source {PROVIDERS_DIR}/{provider}/provider.sh && {fn_call}'
    result = subprocess.run(
        ['bash', '-c', cmd],
        capture_output=True, text=True, env=full_env, cwd=cwd, timeout=10
    )
    return result

def run_provider_fn_output(provider, fn_call, env=None, cwd=None):
    result = run_provider_fn(provider, fn_call, env=env, cwd=cwd)
    if result.returncode != 0:
        raise RuntimeError(f'{provider}:{fn_call} failed: {result.stderr}')
    return result.stdout.strip()


# ── All providers implement hooks ─────────────────────────────────

@test('all providers implement setup hooks')
def _():
    providers = ['maven', 'npm', 'pnpm', 'gradle', 'rust', 'dotnet', 'custom']
    hooks = [
        'provider_needs_jdk', 'provider_needs_node',
        'provider_setup_toolchain', 'provider_configure_settings',
        'provider_cache_key_pattern', 'provider_accepts_build_flags',
        'provider_purge_stale', 'provider_warm_dependencies',
    ]
    for provider in providers:
        for fn in hooks:
            result = subprocess.run(
                ['bash', '-c', f'source {PROVIDERS_DIR}/{provider}/provider.sh && type -t {fn}'],
                capture_output=True, text=True, timeout=5
            )
            assert result.returncode == 0 and 'function' in result.stdout, \
                f'{provider} missing {fn}'


# ── JDK requirements ─────────────────────────────────────────────

@test('maven: provider_needs_jdk returns 0 (needs JDK)')
def _():
    r = run_provider_fn('maven', 'provider_needs_jdk')
    assert r.returncode == 0, f'expected 0, got {r.returncode}'

@test('gradle: provider_needs_jdk returns 0 (needs JDK)')
def _():
    r = run_provider_fn('gradle', 'provider_needs_jdk')
    assert r.returncode == 0, f'expected 0, got {r.returncode}'

@test('npm: provider_needs_jdk returns 1 (no JDK)')
def _():
    r = run_provider_fn('npm', 'provider_needs_jdk')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'

@test('rust: provider_needs_jdk returns 1 (no JDK)')
def _():
    r = run_provider_fn('rust', 'provider_needs_jdk')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'

@test('dotnet: provider_needs_jdk returns 1 (no JDK)')
def _():
    r = run_provider_fn('dotnet', 'provider_needs_jdk')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'

@test('custom: provider_needs_jdk returns 1 (no JDK)')
def _():
    r = run_provider_fn('custom', 'provider_needs_jdk')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'


# ── Node requirements ────────────────────────────────────────────

@test('npm: provider_needs_node returns 0 (needs Node)')
def _():
    r = run_provider_fn('npm', 'provider_needs_node')
    assert r.returncode == 0, f'expected 0, got {r.returncode}'

@test('pnpm: provider_needs_node returns 0 (needs Node)')
def _():
    r = run_provider_fn('pnpm', 'provider_needs_node')
    assert r.returncode == 0, f'expected 0, got {r.returncode}'

@test('maven: provider_needs_node returns 1 (no Node)')
def _():
    r = run_provider_fn('maven', 'provider_needs_node')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'

@test('rust: provider_needs_node returns 1 (no Node)')
def _():
    r = run_provider_fn('rust', 'provider_needs_node')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'

@test('dotnet: provider_needs_node returns 1 (no Node)')
def _():
    r = run_provider_fn('dotnet', 'provider_needs_node')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'


# ── Cache key patterns ───────────────────────────────────────────

@test('maven: provider_cache_key_pattern returns **/*.xml')
def _():
    out = run_provider_fn_output('maven', 'provider_cache_key_pattern')
    assert out == '**/*.xml', f'got: {out}'

@test('npm: provider_cache_key_pattern returns **/package-lock.json')
def _():
    out = run_provider_fn_output('npm', 'provider_cache_key_pattern')
    assert out == '**/package-lock.json', f'got: {out}'

@test('gradle: provider_cache_key_pattern returns **/*.gradle*')
def _():
    out = run_provider_fn_output('gradle', 'provider_cache_key_pattern')
    assert '*.gradle' in out, f'got: {out}'

@test('rust: provider_cache_key_pattern returns **/Cargo.lock')
def _():
    out = run_provider_fn_output('rust', 'provider_cache_key_pattern')
    assert out == '**/Cargo.lock', f'got: {out}'

@test('dotnet: provider_cache_key_pattern returns **/*.csproj')
def _():
    out = run_provider_fn_output('dotnet', 'provider_cache_key_pattern')
    assert out == '**/*.csproj', f'got: {out}'


# ── Build flags acceptance ───────────────────────────────────────

@test('maven: provider_accepts_build_flags returns 0 (accepts)')
def _():
    r = run_provider_fn('maven', 'provider_accepts_build_flags')
    assert r.returncode == 0, f'expected 0, got {r.returncode}'

@test('gradle: provider_accepts_build_flags returns 0 (accepts)')
def _():
    r = run_provider_fn('gradle', 'provider_accepts_build_flags')
    assert r.returncode == 0, f'expected 0, got {r.returncode}'

@test('npm: provider_accepts_build_flags returns 1 (rejects)')
def _():
    r = run_provider_fn('npm', 'provider_accepts_build_flags')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'

@test('rust: provider_accepts_build_flags returns 1 (rejects)')
def _():
    r = run_provider_fn('rust', 'provider_accepts_build_flags')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'

@test('dotnet: provider_accepts_build_flags returns 1 (rejects)')
def _():
    r = run_provider_fn('dotnet', 'provider_accepts_build_flags')
    assert r.returncode == 1, f'expected 1, got {r.returncode}'


# ── Toolchain setup ──────────────────────────────────────────────

@test('maven: provider_setup_toolchain is empty (no-op)')
def _():
    out = run_provider_fn_output('maven', 'provider_setup_toolchain')
    assert out == '', f'expected empty, got: {out}'

@test('npm: provider_setup_toolchain outputs corepack enable')
def _():
    out = run_provider_fn_output('npm', 'provider_setup_toolchain')
    assert 'corepack enable' in out, f'got: {out}'

@test('pnpm: provider_setup_toolchain outputs pnpm install')
def _():
    out = run_provider_fn_output('pnpm', 'provider_setup_toolchain')
    assert 'pnpm' in out, f'got: {out}'


# ── Configure settings ──────────────────────────────────────────

@test('npm: provider_configure_settings is a no-op')
def _():
    r = run_provider_fn('npm', 'provider_configure_settings')
    assert r.returncode == 0


# ── Purge stale ──────────────────────────────────────────────────

@test('maven: provider_purge_stale removes matching SNAPSHOT dirs')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        stale = os.path.join(tmpdir, 'casehub-engine')
        os.makedirs(stale)
        open(os.path.join(stale, 'dummy.jar'), 'w').close()
        keep = os.path.join(tmpdir, 'other-lib')
        os.makedirs(keep)
        open(os.path.join(keep, 'other.jar'), 'w').close()
        run_provider_fn_output('maven', f'provider_purge_stale "{tmpdir}" engine')
        assert not os.path.exists(stale), 'stale dir should be removed'
        assert os.path.exists(keep), 'unrelated dir should be kept'

@test('npm: provider_purge_stale is a no-op')
def _():
    r = run_provider_fn('npm', 'provider_purge_stale /tmp/nonexistent repo1')
    assert r.returncode == 0


# ── pnpm inherits from npm ───────────────────────────────────────

@test('pnpm: inherits provider_needs_node from npm')
def _():
    r = run_provider_fn('pnpm', 'provider_needs_node')
    assert r.returncode == 0

@test('pnpm: inherits provider_accepts_build_flags from npm')
def _():
    r = run_provider_fn('pnpm', 'provider_accepts_build_flags')
    assert r.returncode == 1


# ── Run ──────────────────────────────────────────────────────────
if failures:
    print(f'\nFAILED: {len(failures)} test(s)')
    for f in failures:
        print(f'  - {f}')
    sys.exit(1)
else:
    print(f'\nAll tests passed.')
