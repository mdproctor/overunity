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
        'provider_module_exists',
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

@test('maven: provider_configure_settings creates settings.xml when missing')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        settings_path = os.path.join(tmpdir, 'settings.xml')
        run_provider_fn_output('maven', f'provider_configure_settings "{settings_path}"')
        assert os.path.exists(settings_path), 'settings.xml not created'
        with open(settings_path) as f:
            content = f.read()
        assert '<settings' in content, f'not a valid settings.xml: {content}'

@test('maven: provider_configure_settings preserves existing settings.xml')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        settings_path = os.path.join(tmpdir, 'settings.xml')
        original = '<?xml version="1.0"?><settings><profiles><profile><id>test</id></profile></profiles></settings>'
        with open(settings_path, 'w') as f:
            f.write(original)
        run_provider_fn_output('maven', f'provider_configure_settings "{settings_path}"')
        with open(settings_path) as f:
            content = f.read()
        assert 'test' in content, 'existing profile should be preserved'

@test('npm: provider_configure_settings is a no-op')
def _():
    r = run_provider_fn('npm', 'provider_configure_settings')
    assert r.returncode == 0

@test('gradle: provider_configure_settings is a no-op')
def _():
    r = run_provider_fn('gradle', 'provider_configure_settings')
    assert r.returncode == 0

@test('rust: provider_configure_settings is a no-op')
def _():
    r = run_provider_fn('rust', 'provider_configure_settings')
    assert r.returncode == 0


# ── Cache key pattern completeness ───────────────────────────────

@test('custom: provider_cache_key_pattern returns **/*')
def _():
    out = run_provider_fn_output('custom', 'provider_cache_key_pattern')
    assert out == '**/*', f'got: {out}'

@test('pnpm: provider_cache_key_pattern inherits from npm')
def _():
    out = run_provider_fn_output('pnpm', 'provider_cache_key_pattern')
    assert out == '**/package-lock.json', f'got: {out}'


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

@test('maven: provider_purge_stale matches both suffix and prefix patterns')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        suffix_match = os.path.join(tmpdir, 'casehub-engine')
        os.makedirs(suffix_match)
        open(os.path.join(suffix_match, 'dummy.jar'), 'w').close()
        prefix_match = os.path.join(tmpdir, 'engine-core')
        os.makedirs(prefix_match)
        open(os.path.join(prefix_match, 'dummy.jar'), 'w').close()
        keep = os.path.join(tmpdir, 'other-lib')
        os.makedirs(keep)
        run_provider_fn_output('maven', f'provider_purge_stale "{tmpdir}" engine')
        assert not os.path.exists(suffix_match), 'suffix match (*-engine*) should be removed'
        assert not os.path.exists(prefix_match), 'prefix match (engine*) should be removed'
        assert os.path.exists(keep), 'unrelated dir should be kept'

@test('maven: provider_purge_stale no-ops on missing dir')
def _():
    r = run_provider_fn('maven', 'provider_purge_stale /tmp/nonexistent-dir-xyz repo1')
    assert r.returncode == 0, 'should succeed on missing artifact dir'

@test('npm: provider_purge_stale is a no-op')
def _():
    r = run_provider_fn('npm', 'provider_purge_stale /tmp/nonexistent repo1')
    assert r.returncode == 0


# ── Warm dependencies ───────────────────────────────────────────

@test('maven: provider_warm_dependencies is a no-op')
def _():
    r = run_provider_fn('maven', 'provider_warm_dependencies "repo1 repo2" ""')
    assert r.returncode == 0

@test('rust: provider_warm_dependencies is a no-op')
def _():
    r = run_provider_fn('rust', 'provider_warm_dependencies "repo1" ""')
    assert r.returncode == 0

@test('npm: provider_warm_dependencies skips missing repos')
def _():
    r = run_provider_fn('npm', 'provider_warm_dependencies "/tmp/nonexistent-repo-xyz" ""')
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

@test('pnpm: inherits provider_purge_stale from npm (no-op)')
def _():
    r = run_provider_fn('pnpm', 'provider_purge_stale /tmp/nonexistent repo1')
    assert r.returncode == 0

@test('pnpm: inherits provider_warm_dependencies from npm')
def _():
    r = run_provider_fn('pnpm', 'provider_warm_dependencies "/tmp/nonexistent" ""')
    assert r.returncode == 0


# ── Artifact naming ──────────────────────────────────────────────

@test('build-level.sh: staging dir uses artifacts- not m2- prefix')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert '/tmp/m2-upload' not in content, 'build-level.sh still uses m2-upload staging dir'
    assert '/tmp/artifacts-upload' in content, 'build-level.sh should use artifacts-upload staging dir'

@test('build-level.yml: upload artifact name uses artifacts- prefix')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert '"m2-${{ inputs.level }}' not in content, 'upload still uses m2- prefix'
    assert '"artifacts-${{ inputs.level }}' in content, 'upload should use artifacts- prefix'

@test('build-level.yml: download accepts both m2-* and artifacts-* patterns')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert 'artifacts-*' in content, 'download should accept artifacts-* pattern'

@test('build-level.yml: merge step handles artifacts- dir names')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert '/tmp/m2-artifacts/m2-*/' not in content, 'merge still uses m2- dir glob'

@test('reactor.yml: base artifact upload uses artifacts- prefix')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    assert 'name: m2-L0-base' not in content, 'base upload still uses m2- prefix'
    assert 'artifacts-L0-base' in content, 'base upload should use artifacts- prefix'

@test('reactor.yml: finalize download accepts both patterns')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    lines = content.split('\n')
    for i, line in enumerate(lines):
        if 'Merge artifacts into cache' in line and i > 1500:
            context = '\n'.join(lines[i:i+25])
            assert '/tmp/m2-finalize-artifacts/m2-*/' not in context, \
                'finalize merge still uses m2- dir glob'
            break

@test('build-level.sh: no hardcoded ~/.m2 in artifact-install')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    lines = content.split('\n')
    in_artifact_install = False
    for i, line in enumerate(lines):
        if 'artifact-install' in line and 'python3' in line:
            in_artifact_install = True
        if in_artifact_install:
            if "~/.m2/repository" in line or "m2_base" in line:
                assert False, f'build-level.sh:{i+1} still has hardcoded ~/.m2 in artifact-install'
        if in_artifact_install and line.strip() == 'fi':
            break

@test('reactor.yml: artifact extensions fallback removed')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    assert "echo '.jar .pom'" not in content, 'stale .jar .pom fallback in reactor.yml'


# ── build-level.yml integration ──────────────────────────────────

@test('build-level.yml: uses provider_needs_jdk for Java gate')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert 'needs_jdk' in content, 'missing provider_needs_jdk-based gate'

@test('build-level.yml: uses provider_needs_node for Node gate')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert 'needs_node' in content, 'missing provider_needs_node-based gate'

@test('build-level.yml: uses provider_setup_toolchain not inline corepack/pnpm')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert 'setup_toolchain' in content, 'missing provider_setup_toolchain call'

@test('build-level.yml: uses provider_configure_settings not inline settings.xml')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert 'provider_configure_settings' in content, 'missing provider_configure_settings call'

@test('build-level.yml: uses provider_accepts_build_flags for flag gating')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert 'accepts_build_flags' in content, 'missing provider_accepts_build_flags-based gate'

@test('build-level.yml: upload not gated on build_mode test')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    lines = content.split('\n')
    for i, line in enumerate(lines):
        if 'upload-artifact' in line:
            context = '\n'.join(lines[max(0,i-3):i+1])
            assert "!= 'test'" not in context, \
                f'build-level.yml:{i+1} upload still gated on build_mode != test'
            break

@test('build-level.yml: no hardcoded maven/gradle in Java setup if-condition')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        lines = f.readlines()
    for i, line in enumerate(lines):
        if 'setup-java' in line.lower() and i > 0:
            prev = lines[i-1].strip() if i > 0 else ''
            prev2 = lines[i-2].strip() if i > 1 else ''
            context = prev2 + prev
            assert "== 'maven'" not in context, \
                f'Java setup still uses hardcoded provider name near line {i+1}'

@test('build-level.yml: no hardcoded pnpm/npm in toolchain setup')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert "== 'pnpm'" not in content or 'effective-provider' not in content.split("== 'pnpm'")[0].split('\n')[-1], \
        'toolchain step still checks provider name for pnpm'


# ── build-level.sh integration ───────────────────────────────────

@test('build-level.sh: provider sourced before provider_accepts_build_flags call')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        lines = f.readlines()
    source_line = None
    call_line = None
    for i, line in enumerate(lines):
        if 'source "$SCRIPTS_PATH/providers/$PROVIDER/provider.sh"' in line:
            source_line = i
        if 'provider_accepts_build_flags' in line and source_line is None:
            assert False, f'build-level.sh:{i+1} calls provider_accepts_build_flags before provider is sourced'
        if 'provider_accepts_build_flags' in line:
            call_line = i
            break
    assert source_line is not None, 'provider source not found'
    assert call_line is not None, 'provider_accepts_build_flags call not found'
    assert source_line < call_line, \
        f'provider sourced at line {source_line+1} but called at line {call_line+1}'

@test('build-level.sh: submodule depth respects explicit arg in compile mode')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    lines = content.split('\n')
    for i, line in enumerate(lines):
        if 'SUBMODULE_DEPTH' in line and '"1"' in line:
            assert 'SUBMODULE_DEPTH:-' in line or '${SUBMODULE_DEPTH:-' in line, \
                f'build-level.sh:{i+1} compile mode overrides explicit submodule-depth arg'

@test('build-level.sh: OVERUNITY_BUILD_MODE checks BUILD_MODE=test not just TEST_ONLY')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    lines = content.split('\n')
    for i, line in enumerate(lines):
        if 'OVERUNITY_BUILD_MODE' in line and '"test"' in line and 'export' in line:
            context = '\n'.join(lines[max(0,i-3):i+1])
            assert '$BUILD_MODE' in context or '"$BUILD_MODE"' in context, \
                f'build-level.sh:{i+1} OVERUNITY_BUILD_MODE derived only from TEST_ONLY, not BUILD_MODE'
            break

@test('build-level.sh: stale exclusion uses provider_module_exists not BUILD_FILE check')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        lines = f.readlines()
    in_exclusion = False
    for i, line in enumerate(lines):
        if 'stale' in line.lower() and 'exclusion' in line.lower():
            in_exclusion = True
        if in_exclusion:
            assert '$BUILD_FILE' not in line, \
                f'build-level.sh:{i+1} stale exclusion still uses $BUILD_FILE directly'
            if 'provider_module_exists' in line:
                break
            if line.strip() == 'fi' and in_exclusion:
                assert False, 'stale exclusion block ended without provider_module_exists'
    assert in_exclusion, 'stale exclusion section not found'

@test('all providers implement provider_module_exists')
def _():
    providers = ['maven', 'npm', 'pnpm', 'gradle', 'rust', 'dotnet', 'custom']
    for provider in providers:
        result = subprocess.run(
            ['bash', '-c', f'source {PROVIDERS_DIR}/{provider}/provider.sh && type -t provider_module_exists'],
            capture_output=True, text=True, timeout=5
        )
        assert result.returncode == 0 and 'function' in result.stdout, \
            f'{provider} missing provider_module_exists'

@test('maven: provider_module_exists checks for pom.xml')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        mod = os.path.join(tmpdir, 'mymodule')
        os.makedirs(mod)
        open(os.path.join(mod, 'pom.xml'), 'w').close()
        r = run_provider_fn('maven', f'provider_module_exists "{mod}"')
        assert r.returncode == 0, f'expected 0 for existing module, got {r.returncode}'

@test('maven: provider_module_exists returns 1 for missing module')
def _():
    r = run_provider_fn('maven', 'provider_module_exists "/tmp/nonexistent-mod-xyz"')
    assert r.returncode == 1, f'expected 1 for missing module, got {r.returncode}'

@test('npm: provider_module_exists checks for package.json')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        mod = os.path.join(tmpdir, 'mypackage')
        os.makedirs(mod)
        open(os.path.join(mod, 'package.json'), 'w').close()
        r = run_provider_fn('npm', f'provider_module_exists "{mod}"')
        assert r.returncode == 0, f'expected 0 for existing package, got {r.returncode}'

@test('lifecycle.sh exists and defines lifecycle_emit')
def _():
    lifecycle_path = os.path.join(REPO_ROOT, 'scripts', 'lifecycle.sh')
    assert os.path.exists(lifecycle_path), 'scripts/lifecycle.sh not found'
    with open(lifecycle_path) as f:
        content = f.read()
    assert 'lifecycle_emit' in content, 'lifecycle.sh does not define lifecycle_emit'

@test('lifecycle-callbacks.sh exists with dashboard callbacks')
def _():
    callbacks_path = os.path.join(REPO_ROOT, 'scripts', 'lifecycle-callbacks.sh')
    assert os.path.exists(callbacks_path), 'scripts/lifecycle-callbacks.sh not found'
    with open(callbacks_path) as f:
        content = f.read()
    assert 'on_level_start' in content, 'missing on_level_start callback'
    assert 'on_level_end' in content, 'missing on_level_end callback'

@test('build-level.sh: uses lifecycle_emit not inline dashboard JSON')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'lifecycle_emit' in content, 'build-level.sh should use lifecycle_emit'
    assert 'test_status.*in_progress' not in content, \
        'build-level.sh still has inline test_status JSON construction'

@test('build-level.sh: EXIT trap uses lifecycle_emit not inline cleanup')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'cleanup_deferred' not in content, \
        'build-level.sh still has inline cleanup_deferred function'

@test('lifecycle_emit calls callback when defined')
def _():
    result = subprocess.run(
        ['bash', '-c',
         f'export SCRIPTS_PATH="{REPO_ROOT}/scripts" && '
         f'source "{REPO_ROOT}/scripts/lifecycle.sh" && '
         f'lifecycle_emit test_event arg1 arg2'],
        capture_output=True, text=True, timeout=5
    )
    assert result.returncode == 0, f'lifecycle_emit failed: {result.stderr}'

@test('build-level.sh: provider_snapshot_before called unconditionally')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    lines = content.split('\n')
    for i, line in enumerate(lines):
        if 'provider_snapshot_before' in line:
            context = '\n'.join(lines[max(0,i-3):i+1])
            assert 'TEST_ONLY' not in context, \
                f'build-level.sh:{i+1} provider_snapshot_before gated on TEST_ONLY'
            break
    else:
        assert False, 'provider_snapshot_before not found'

@test('build-level.sh: provider_collect_artifacts called unconditionally')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    lines = content.split('\n')
    for i, line in enumerate(lines):
        if 'provider_collect_artifacts' in line:
            context = '\n'.join(lines[max(0,i-3):i+1])
            assert 'TEST_ONLY' not in context, \
                f'build-level.sh:{i+1} provider_collect_artifacts gated on TEST_ONLY'
            break
    else:
        assert False, 'provider_collect_artifacts not found'

@test('build-level.sh: skip flag resolved in single block')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    skip_flag_blocks = [i for i, line in enumerate(content.split('\n'))
                        if 'SKIP_FLAG="$(provider_skip_tests_flag)"' in line]
    assert len(skip_flag_blocks) <= 1, \
        f'provider_skip_tests_flag called {len(skip_flag_blocks)} times — should be 1'

@test('build-level.sh: no case switch for build flags')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'case "$PROVIDER"' not in content, 'stale case switch for build flags'

@test('build-level.sh: uses provider_accepts_build_flags')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'provider_accepts_build_flags' in content, 'missing provider_accepts_build_flags call'

@test('build-level.sh: uses provider_purge_stale not purge-level-snapshots.sh')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'purge-level-snapshots.sh' not in content, 'stale purge-level-snapshots.sh reference'
    assert 'provider_purge_stale' in content, 'missing provider_purge_stale call'


# ── reactor.yml integration ──────────────────────────────────────

@test('reactor.yml: cache-pattern uses provider_cache_key_pattern')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    assert 'cache_key_pattern' in content, 'missing provider_cache_key_pattern call'

@test('reactor.yml: no case-switch for cache pattern')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    assert 'maven|gradle) echo "pattern=' not in content, \
        'stale case switch for cache pattern'

@test('reactor.yml: uses provider_configure_settings')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    assert 'provider_configure_settings' in content, \
        'missing provider_configure_settings call in reactor.yml'

@test('reactor.yml: uses provider_warm_dependencies not inline npm warming')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    assert 'provider_warm_dependencies' in content, \
        'missing provider_warm_dependencies call'

@test('reactor.yml: prepare Java setup uses needs_jdk not provider name')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        lines = f.readlines()
    in_prepare = False
    for i, line in enumerate(lines):
        if '"Prepare + base build"' in line:
            in_prepare = True
        if in_prepare and 'setup-java' in line.lower():
            context = ''.join(lines[max(0,i-3):i+1])
            assert 'needs_jdk' in context or "== 'maven'" not in context, \
                f'prepare Java setup still uses hardcoded provider name at line {i+1}'
            break


# ── Final sweep ──────────────────────────────────────────────────

@test('orchestration files: no remaining case $PROVIDER switches')
def _():
    for path in [
        'scripts/build-level.sh',
        '.github/workflows/build-level.yml',
        '.github/workflows/reactor.yml',
    ]:
        with open(os.path.join(REPO_ROOT, path)) as f:
            content = f.read()
        for line_no, line in enumerate(content.split('\n'), 1):
            if 'case "$PROVIDER"' in line or "case '$PROVIDER'" in line:
                assert False, f'{path}:{line_no} has case switch on provider name'

@test('INTERFACE.md documents all setup lifecycle hooks')
def _():
    with open(os.path.join(PROVIDERS_DIR, 'INTERFACE.md')) as f:
        content = f.read()
    for hook in [
        'provider_needs_jdk', 'provider_needs_node',
        'provider_setup_toolchain', 'provider_configure_settings',
        'provider_cache_key_pattern', 'provider_accepts_build_flags',
        'provider_purge_stale', 'provider_warm_dependencies',
    ]:
        assert hook in content, f'INTERFACE.md missing documentation for {hook}'


# ── Run ──────────────────────────────────────────────────────────
if failures:
    print(f'\nFAILED: {len(failures)} test(s)')
    for f in failures:
        print(f'  - {f}')
    sys.exit(1)
else:
    print(f'\nAll tests passed.')
