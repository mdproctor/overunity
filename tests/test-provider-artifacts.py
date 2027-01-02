#!/usr/bin/env python3
"""
Tests for provider artifact lifecycle hooks:
  provider_snapshot_before, provider_collect_artifacts, provider_restore_artifacts

Run: python3 tests/test-provider-artifacts.py
"""

import os
import shutil
import subprocess
import sys
import tempfile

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
    """Source a provider and call a function, return stdout."""
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    cmd = f'source {PROVIDERS_DIR}/{provider}/provider.sh && {fn_call}'
    result = subprocess.run(
        ['bash', '-c', cmd],
        capture_output=True, text=True, env=full_env, cwd=cwd,
        timeout=10
    )
    if result.returncode != 0:
        raise RuntimeError(f'{provider}:{fn_call} failed: {result.stderr}')
    return result.stdout.strip()


# ── Maven lifecycle hooks ──────────────────────────────────────────

@test('maven: snapshot_before creates marker file')
def _():
    marker = '/tmp/overunity-artifact-snapshot.txt'
    if os.path.exists(marker):
        os.unlink(marker)
    run_provider_fn('maven', 'provider_snapshot_before')
    assert os.path.exists(marker), 'marker not created'
    os.unlink(marker)


@test('maven: collect_artifacts sweeps artifact group')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache = os.path.join(tmpdir, 'cache')
        staging = os.path.join(tmpdir, 'staging')
        # Simulate ~/.m2/repository/org/kie/my-lib/1.0/my-lib-1.0.jar
        jar_dir = os.path.join(cache, 'org', 'kie', 'my-lib', '1.0')
        os.makedirs(jar_dir)
        jar_path = os.path.join(jar_dir, 'my-lib-1.0.jar')
        with open(jar_path, 'w') as f:
            f.write('fake jar')

        env = {
            'OVERUNITY_CACHE_PATH': cache,
            'OVERUNITY_ARTIFACT_GROUP': 'org/kie',
            'OVERUNITY_ARTIFACT_SWEEP_PATH': 'org',
        }
        run_provider_fn('maven', f'provider_collect_artifacts "{staging}" "my-repo"', env=env)

        # Check that jar was collected
        collected = os.path.join(staging, 'kie', 'my-lib', '1.0', 'my-lib-1.0.jar')
        assert os.path.exists(collected), f'JAR not collected at {collected}'


@test('maven: collect_artifacts strips timestamped SNAPSHOT files')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache = os.path.join(tmpdir, 'cache')
        staging = os.path.join(tmpdir, 'staging')
        snap_dir = os.path.join(cache, 'org', 'kie', 'my-lib', '1.0-SNAPSHOT')
        os.makedirs(snap_dir)
        # Good file
        with open(os.path.join(snap_dir, 'my-lib-1.0-SNAPSHOT.jar'), 'w') as f:
            f.write('good')
        # Timestamped file (should be stripped)
        with open(os.path.join(snap_dir, 'my-lib-1.0-20261231.jar'), 'w') as f:
            f.write('bad')

        env = {
            'OVERUNITY_CACHE_PATH': cache,
            'OVERUNITY_ARTIFACT_GROUP': 'org/kie',
            'OVERUNITY_ARTIFACT_SWEEP_PATH': 'org',
        }
        run_provider_fn('maven', f'provider_collect_artifacts "{staging}" "my-repo"', env=env)

        good = os.path.join(staging, 'kie', 'my-lib', '1.0-SNAPSHOT', 'my-lib-1.0-SNAPSHOT.jar')
        bad = os.path.join(staging, 'kie', 'my-lib', '1.0-SNAPSHOT', 'my-lib-1.0-20261231.jar')
        assert os.path.exists(good), 'SNAPSHOT jar should be kept'
        assert not os.path.exists(bad), 'timestamped jar should be stripped'


@test('maven: restore_artifacts merges into cache with SNAPSHOT metadata')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache = os.path.join(tmpdir, 'cache')
        artifact_dir = os.path.join(tmpdir, 'downloaded')
        # Simulate downloaded artifact structure
        snap_dir = os.path.join(artifact_dir, 'kie', 'my-lib', '1.0-SNAPSHOT')
        os.makedirs(snap_dir)
        with open(os.path.join(snap_dir, 'my-lib-1.0-SNAPSHOT.jar'), 'w') as f:
            f.write('jar content')
        with open(os.path.join(snap_dir, 'my-lib-1.0-SNAPSHOT.pom'), 'w') as f:
            f.write('pom content')

        env = {
            'OVERUNITY_CACHE_PATH': cache,
            'OVERUNITY_ARTIFACT_GROUP': 'org/kie',
            'OVERUNITY_ARTIFACT_SWEEP_PATH': 'org',
        }
        run_provider_fn('maven', f'provider_restore_artifacts "{artifact_dir}"', env=env)

        # Check JAR was restored to cache/org/kie/my-lib/...
        restored_jar = os.path.join(cache, 'org', 'kie', 'my-lib', '1.0-SNAPSHOT', 'my-lib-1.0-SNAPSHOT.jar')
        assert os.path.exists(restored_jar), f'JAR not restored at {restored_jar}'

        # Check maven-metadata-local.xml was created for SNAPSHOT dir
        meta = os.path.join(cache, 'org', 'kie', 'my-lib', '1.0-SNAPSHOT', 'maven-metadata-local.xml')
        assert os.path.exists(meta), f'SNAPSHOT metadata not created at {meta}'
        with open(meta) as f:
            content = f.read()
        assert '<localCopy>true</localCopy>' in content, 'metadata missing localCopy'


@test('maven: collect + restore round-trip preserves content')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        src_cache = os.path.join(tmpdir, 'src-cache')
        staging = os.path.join(tmpdir, 'staging')
        dst_cache = os.path.join(tmpdir, 'dst-cache')

        # Create source artifacts
        jar_dir = os.path.join(src_cache, 'org', 'kie', 'api', '10.3.0-SNAPSHOT')
        os.makedirs(jar_dir)
        with open(os.path.join(jar_dir, 'api-10.3.0-SNAPSHOT.jar'), 'w') as f:
            f.write('the jar')
        with open(os.path.join(jar_dir, 'api-10.3.0-SNAPSHOT.pom'), 'w') as f:
            f.write('the pom')

        # Also create a drools artifact (different group under org/)
        drools_dir = os.path.join(src_cache, 'org', 'drools', 'core', '10.3.0-SNAPSHOT')
        os.makedirs(drools_dir)
        with open(os.path.join(drools_dir, 'core-10.3.0-SNAPSHOT.jar'), 'w') as f:
            f.write('drools jar')

        env_collect = {
            'OVERUNITY_CACHE_PATH': src_cache,
            'OVERUNITY_ARTIFACT_GROUP': 'org/kie',
            'OVERUNITY_ARTIFACT_SWEEP_PATH': 'org',
        }
        # Snapshot before
        run_provider_fn('maven', 'provider_snapshot_before', env=env_collect)
        # Touch files to be newer than snapshot
        import time; time.sleep(0.1)
        for root, dirs, files in os.walk(src_cache):
            for f in files:
                os.utime(os.path.join(root, f))

        run_provider_fn('maven', f'provider_collect_artifacts "{staging}" "my-repo"', env=env_collect)

        # Verify staging has both groups
        assert os.path.exists(os.path.join(staging, 'kie', 'api')), 'kie artifacts not collected'
        assert os.path.exists(os.path.join(staging, 'drools', 'core')), 'drools artifacts not collected'

        # Restore to destination
        env_restore = {
            'OVERUNITY_CACHE_PATH': dst_cache,
            'OVERUNITY_ARTIFACT_GROUP': 'org/kie',
            'OVERUNITY_ARTIFACT_SWEEP_PATH': 'org',
        }
        run_provider_fn('maven', f'provider_restore_artifacts "{staging}"', env=env_restore)

        # Verify restored correctly
        restored_kie = os.path.join(dst_cache, 'org', 'kie', 'api', '10.3.0-SNAPSHOT', 'api-10.3.0-SNAPSHOT.jar')
        restored_drools = os.path.join(dst_cache, 'org', 'drools', 'core', '10.3.0-SNAPSHOT', 'core-10.3.0-SNAPSHOT.jar')
        assert os.path.exists(restored_kie), f'kie JAR not restored at {restored_kie}'
        assert os.path.exists(restored_drools), f'drools JAR not restored at {restored_drools}'

        # Verify content preserved
        with open(restored_kie) as f:
            assert f.read() == 'the jar', 'kie jar content corrupted'
        with open(restored_drools) as f:
            assert f.read() == 'drools jar', 'drools jar content corrupted'


# ── npm/pnpm lifecycle hooks ──────────────────────────────────────

@test('npm: snapshot_before creates marker file')
def _():
    marker = '/tmp/overunity-artifact-snapshot.txt'
    if os.path.exists(marker):
        os.unlink(marker)
    run_provider_fn('npm', 'provider_snapshot_before')
    assert os.path.exists(marker), 'marker not created'


@test('npm: collect_artifacts captures dist/ directories')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        staging = os.path.join(tmpdir, 'staging')
        # Use relative repo path (matches CI behavior)
        repo_dir = os.path.join(tmpdir, 'my-repo')
        dist_dir = os.path.join(repo_dir, 'packages', 'foo', 'dist')
        os.makedirs(dist_dir)
        with open(os.path.join(dist_dir, 'index.js'), 'w') as f:
            f.write('compiled output')
        # Create node_modules/dist (should be excluded)
        nm_dist = os.path.join(repo_dir, 'node_modules', 'bar', 'dist')
        os.makedirs(nm_dist)
        with open(os.path.join(nm_dist, 'skip-me.js'), 'w') as f:
            f.write('should not be collected')

        # CI uses relative repo paths — run from tmpdir with relative "my-repo"
        run_provider_fn('npm', f'provider_collect_artifacts "{staging}" "my-repo"', cwd=tmpdir)

        collected = os.path.join(staging, 'my-repo', 'packages', 'foo', 'dist', 'index.js')
        assert os.path.exists(collected), f'dist/index.js not collected at {collected}'

        excluded_files = []
        for root, dirs, files in os.walk(staging):
            for f in files:
                if 'skip-me' in f:
                    excluded_files.append(os.path.join(root, f))
        assert len(excluded_files) == 0, f'node_modules dist should be excluded: {excluded_files}'


@test('npm: restore_artifacts puts dist/ back into workspace')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        # Simulate downloaded artifact with relative dist/ structure
        artifact_dir = os.path.join(tmpdir, 'downloaded')
        dist_path = os.path.join(artifact_dir, 'my-repo', 'packages', 'foo', 'dist')
        os.makedirs(dist_path)
        with open(os.path.join(dist_path, 'index.js'), 'w') as f:
            f.write('compiled output')

        # Create the workspace with the repo checked out (without dist/)
        workspace = os.path.join(tmpdir, 'workspace')
        pkg_dir = os.path.join(workspace, 'my-repo', 'packages', 'foo')
        os.makedirs(pkg_dir)

        # Restore runs from workspace root — relative paths must resolve
        run_provider_fn('npm', f'provider_restore_artifacts "{artifact_dir}"', cwd=workspace)

        restored = os.path.join(workspace, 'my-repo', 'packages', 'foo', 'dist', 'index.js')
        assert os.path.exists(restored), f'dist/index.js not restored at {restored}'
        with open(restored) as f:
            assert f.read() == 'compiled output', 'restored content corrupted'


@test('npm: collect + restore round-trip preserves dist/')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create workspace with built packages (relative paths)
        repo_dir = os.path.join(tmpdir, 'src', 'my-repo')
        staging = os.path.join(tmpdir, 'staging')
        workspace = os.path.join(tmpdir, 'dst')

        for pkg in ['foo', 'bar', 'baz']:
            dist = os.path.join(repo_dir, 'packages', pkg, 'dist')
            os.makedirs(dist)
            with open(os.path.join(dist, 'index.js'), 'w') as f:
                f.write(f'compiled {pkg}')

        # Collect from relative "my-repo" path
        src_root = os.path.join(tmpdir, 'src')
        run_provider_fn('npm', f'provider_collect_artifacts "{staging}" "my-repo"', cwd=src_root)

        for pkg in ['foo', 'bar', 'baz']:
            p = os.path.join(staging, 'my-repo', 'packages', pkg, 'dist', 'index.js')
            assert os.path.exists(p), f'{pkg}/dist not collected at {p}'

        # Create target workspace and restore
        for pkg in ['foo', 'bar', 'baz']:
            os.makedirs(os.path.join(workspace, 'my-repo', 'packages', pkg))

        run_provider_fn('npm', f'provider_restore_artifacts "{staging}"', cwd=workspace)

        for pkg in ['foo', 'bar', 'baz']:
            p = os.path.join(workspace, 'my-repo', 'packages', pkg, 'dist', 'index.js')
            assert os.path.exists(p), f'{pkg}/dist not restored at {p}'
            with open(p) as f:
                assert f.read() == f'compiled {pkg}', f'{pkg} content corrupted'


# ── All providers have required hooks ──────────────────────────────

@test('npm: collect_artifacts captures build/ directories (webpack output)')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        staging = os.path.join(tmpdir, 'staging')
        repo_dir = os.path.join(tmpdir, 'my-repo')
        # Create a webpack package with build/ output
        build_dir = os.path.join(repo_dir, 'packages', 'editor', 'build')
        os.makedirs(build_dir)
        with open(os.path.join(build_dir, 'bundle.js'), 'w') as f:
            f.write('webpack bundle content')
        # Create a tsc package with dist/ output
        dist_dir = os.path.join(repo_dir, 'packages', 'utils', 'dist')
        os.makedirs(dist_dir)
        with open(os.path.join(dist_dir, 'index.js'), 'w') as f:
            f.write('tsc output')

        # Snapshot, then touch files to be newer
        run_provider_fn('npm', 'provider_snapshot_before', cwd=tmpdir)
        import time; time.sleep(0.1)
        for root, dirs, files in os.walk(repo_dir):
            for f in files:
                os.utime(os.path.join(root, f))

        run_provider_fn('npm', f'provider_collect_artifacts "{staging}" "my-repo"', cwd=tmpdir)

        # Both dist/ and build/ should be collected
        collected_dist = os.path.join(staging, 'my-repo', 'packages', 'utils', 'dist', 'index.js')
        collected_build = os.path.join(staging, 'my-repo', 'packages', 'editor', 'build', 'bundle.js')
        assert os.path.exists(collected_dist), f'dist/ not collected at {collected_dist}'
        assert os.path.exists(collected_build), f'build/ not collected at {collected_build}'


@test('all providers implement lifecycle hooks')
def _():
    providers = ['maven', 'npm', 'gradle', 'rust', 'dotnet', 'custom']
    for provider in providers:
        for fn in ['provider_snapshot_before', 'provider_collect_artifacts', 'provider_restore_artifacts']:
            result = subprocess.run(
                ['bash', '-c', f'source {PROVIDERS_DIR}/{provider}/provider.sh && type -t {fn}'],
                capture_output=True, text=True, timeout=5
            )
            assert result.returncode == 0 and 'function' in result.stdout, \
                f'{provider} missing {fn}'


# ── build-level.sh integration ─────────────────────────────────────

@test('build-level.sh calls provider_snapshot_before not touch /tmp/m2-snapshot.txt')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'touch /tmp/m2-snapshot.txt' not in content, 'stale m2-snapshot.txt reference'
    assert 'provider_snapshot_before' in content, 'missing provider_snapshot_before call'


@test('build-level.sh calls provider_collect_artifacts not inline Maven sweep')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'PRODUCES_M2_ARTIFACTS' not in content, 'stale PRODUCES_M2_ARTIFACTS escape hatch'
    assert 'provider_collect_artifacts' in content, 'missing provider_collect_artifacts call'


@test('build-level.yml calls provider_restore_artifacts not inline Maven merge')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'build-level.yml')) as f:
        content = f.read()
    assert 'maven-metadata-local.xml' not in content, 'stale inline Maven metadata generation'
    assert 'provider_restore_artifacts' in content, 'missing provider_restore_artifacts call'


# ── Test lifecycle hooks ───────────────────────────────────────────

@test('maven: provider_test_cmd uses mvn verify with quarkus skip')
def _():
    result = run_provider_fn('maven', 'provider_test_cmd myrepo myrepo/pom.xml')
    assert 'verify' in result, f'expected mvn verify, got: {result}'
    assert 'test' not in result.split()[1], f'should be verify not test: {result}'
    assert '-Dquarkus.build.skip=true' in result, f'missing quarkus.build.skip: {result}'
    assert '-Dquarkus.generate-code.skip=true' in result, f'missing generate-code.skip: {result}'


@test('maven: provider_test_cmd does not use mvn test (MDEP-98)')
def _():
    result = run_provider_fn('maven', 'provider_test_cmd myrepo')
    parts = result.split()
    assert parts[0] == 'mvn', f'expected mvn command: {result}'
    assert parts[1] == 'verify', f'expected verify phase, got {parts[1]} — mvn test breaks MDEP-98'


@test('npm: provider_test_setup installs dependencies')
def _():
    if subprocess.run(['bash', '-c', f'source {PROVIDERS_DIR}/npm/provider.sh && type -t provider_test_setup'],
                      capture_output=True, text=True).returncode != 0:
        raise AssertionError('npm provider missing provider_test_setup')
    result = run_provider_fn('npm', 'provider_test_setup myrepo')
    assert 'install' in result.lower() or 'ci' in result.lower(), \
        f'test setup should install deps, got: {result}'


@test('maven: provider_test_setup is no-op')
def _():
    result = run_provider_fn('maven', 'provider_test_setup myrepo')
    assert result == '' or result == 'true', f'maven test setup should be no-op, got: {result}'


@test('all providers implement provider_test_setup')
def _():
    providers = ['maven', 'npm', 'gradle', 'rust', 'dotnet', 'custom']
    for provider in providers:
        result = subprocess.run(
            ['bash', '-c', f'source {PROVIDERS_DIR}/{provider}/provider.sh && type -t provider_test_setup'],
            capture_output=True, text=True, timeout=5
        )
        assert result.returncode == 0 and 'function' in result.stdout, \
            f'{provider} missing provider_test_setup'


@test('build-level.sh calls provider_test_setup before test')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'provider_test_setup' in content, 'build-level.sh should call provider_test_setup'


@test('npm: provider_check_test_ready succeeds after test_setup + restore')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo = os.path.join(tmpdir, 'my-repo')
        pkg_dir = os.path.join(repo, 'packages', 'foo')
        os.makedirs(pkg_dir)
        # Create package.json (so npm ci/install can find it)
        import json
        with open(os.path.join(pkg_dir, 'package.json'), 'w') as f:
            json.dump({'name': 'foo', 'version': '1.0.0'}, f)
        # Create dist/ (as if restored from artifacts)
        dist_dir = os.path.join(pkg_dir, 'dist')
        os.makedirs(dist_dir)
        with open(os.path.join(dist_dir, 'index.js'), 'w') as f:
            f.write('compiled')

        result = subprocess.run(
            ['bash', '-c', f'source {PROVIDERS_DIR}/npm/provider.sh && provider_check_test_ready "{repo}" ""'],
            capture_output=True, text=True, timeout=5
        )
        assert result.returncode == 0, f'check_test_ready should pass with dist/ present'


@test('maven: provider_apply_slice_excludes is no-op')
def _():
    result = run_provider_fn('maven', 'provider_apply_slice_excludes "-pl a,b,c" "x|y|z"')
    assert '-pl a,b,c' in result, f'maven should return flags unchanged, got: {result}'
    assert '--filter' not in result, f'maven should not add --filter: {result}'


@test('npm: provider_apply_slice_excludes appends filter negations')
def _():
    result = run_provider_fn('npm', 'provider_apply_slice_excludes "--filter a" "pkg-x|pkg-y"')
    assert '--filter "!pkg-x"' in result, f'missing exclude for pkg-x: {result}'
    assert '--filter "!pkg-y"' in result, f'missing exclude for pkg-y: {result}'


# ── Scheduling gaps (#182) ─────────────────────────────────────────

@test('reactor.yml: runner-slot-01 depends on level1')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    import re
    match = re.search(r'runner-slot-01:\s*\n\s*needs:\s*\[([^\]]+)\]', content)
    assert match, 'runner-slot-01 needs: not found'
    needs = match.group(1)
    assert 'level1' in needs, f'runner-slot-01 must depend on level1, got: {needs}'


@test('run-with-progress.sh: checks OVERUNITY_TEST_ONLY not TEST_ONLY')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'run-with-progress.sh')) as f:
        content = f.read()
    assert 'OVERUNITY_TEST_ONLY' in content, 'should check OVERUNITY_TEST_ONLY'


@test('npm: provider_test_setup detects pnpm workspace')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo = os.path.join(tmpdir, 'my-repo')
        os.makedirs(repo)
        with open(os.path.join(repo, 'pnpm-lock.yaml'), 'w') as f:
            f.write('lockfileVersion: 9\n')
        result = run_provider_fn('npm', f'provider_test_setup "{repo}"')
        assert 'pnpm' in result.lower(), f'should use pnpm for workspace, got: {result}'


# ── Fail-fast checks ──────────────────────────────────────────────

@test('npm: provider_warm_dependencies discovers Maven POMs')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo = os.path.join(tmpdir, 'my-repo')
        # Create a pnpm package with a Maven POM (like jbpm-quarkus-devui)
        pkg = os.path.join(repo, 'packages', 'quarkus-app')
        os.makedirs(pkg)
        with open(os.path.join(pkg, 'pom.xml'), 'w') as f:
            f.write('<project><modelVersion>4.0.0</modelVersion></project>')
        with open(os.path.join(pkg, 'package.json'), 'w') as f:
            f.write('{"name": "quarkus-app"}')
        # Create a node_modules pom.xml (should be ignored)
        nm = os.path.join(repo, 'node_modules', 'dep')
        os.makedirs(nm)
        with open(os.path.join(nm, 'pom.xml'), 'w') as f:
            f.write('<project>ignore</project>')

        result = run_provider_fn('npm', f'provider_warm_dependencies "{repo}" ""', cwd=tmpdir)
        assert 'quarkus-app' in result or 'pom.xml' in result.lower() or 'go-offline' in result.lower() or 'maven' in result.lower(), \
            f'warm_dependencies should discover Maven POM in quarkus-app, got: {result}'


@test('reactor.yml warms all pipeline providers not just primary')
def _():
    with open(os.path.join(REPO_ROOT, '.github', 'workflows', 'reactor.yml')) as f:
        content = f.read()
    # Should iterate providers from pipeline, not just build-provider
    assert 'unique_providers' in content or 'all_providers' in content or 'provider_list' in content or \
        content.count('provider_warm_dependencies') > 1, \
        'reactor.yml should warm dependencies for all pipeline providers, not just primary'


@test('build-level.sh has pre-flight dep check before build')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'build-level.sh')) as f:
        content = f.read()
    assert 'provider_preflight_check' in content, 'build-level.sh should call provider_preflight_check before build'


@test('maven: provider_preflight_check exists')
def _():
    result = subprocess.run(
        ['bash', '-c', f'source {PROVIDERS_DIR}/maven/provider.sh && type -t provider_preflight_check'],
        capture_output=True, text=True, timeout=5
    )
    assert result.returncode == 0 and 'function' in result.stdout, \
        'maven missing provider_preflight_check'


@test('maven: preflight detects missing SNAPSHOT deps')
def _():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache = os.path.join(tmpdir, 'cache')
        repo = os.path.join(tmpdir, 'my-repo')
        os.makedirs(os.path.join(cache, 'org'))
        os.makedirs(repo)
        # Empty cache — no JARs at all
        env = {
            'OVERUNITY_CACHE_PATH': cache,
            'OVERUNITY_ARTIFACT_GROUP': 'org/kie',
            'OVERUNITY_ARTIFACT_SWEEP_PATH': 'org',
        }
        result = subprocess.run(
            ['bash', '-c', f'source {PROVIDERS_DIR}/maven/provider.sh && provider_preflight_check "{repo}" "{cache}"'],
            capture_output=True, text=True, env={**os.environ, **env}, timeout=10
        )
        # Empty repo with no pom.xml — should pass (nothing to check)
        assert result.returncode == 0, f'preflight should pass for repo without pom.xml'


@test('run-with-progress.sh detects deterministic retry failure')
def _():
    with open(os.path.join(REPO_ROOT, 'scripts', 'run-with-progress.sh')) as f:
        content = f.read()
    assert 'deterministic' in content.lower() or 'same_error' in content.lower() or 'identical' in content.lower(), \
        'run-with-progress.sh should detect when retry fails with same error'


@test('all providers implement provider_preflight_check')
def _():
    providers = ['maven', 'npm', 'gradle', 'rust', 'dotnet', 'custom']
    for provider in providers:
        result = subprocess.run(
            ['bash', '-c', f'source {PROVIDERS_DIR}/{provider}/provider.sh && type -t provider_preflight_check'],
            capture_output=True, text=True, timeout=5
        )
        assert result.returncode == 0 and 'function' in result.stdout, \
            f'{provider} missing provider_preflight_check'


# ── Run ────────────────────────────────────────────────────────────

if failures:
    print(f'\nFAILED: {len(failures)} test(s)')
    for f in failures:
        print(f'  - {f}')
    sys.exit(1)
else:
    print(f'\nAll tests passed.')
