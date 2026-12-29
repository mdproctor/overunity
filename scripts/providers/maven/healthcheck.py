"""Maven-specific reactor.yml health checks."""
from hc_types import CheckResult


def _level_flags(yml):
    """Extract level-flags passed to build-level jobs from with: blocks."""
    if yml is None:
        return {}
    flags = {}
    for name, job in yml.get('jobs', {}).items():
        if not name.startswith('level'):
            continue
        with_block = job.get('with', {}) or {}
        raw = str(with_block.get('build_flags', '') or '')
        if raw and not raw.startswith('${{'):
            flags[name] = raw
    return flags


def _warm_cache_steps(yml):
    """Return list of step names in the warm-dependency-cache job."""
    if yml is None:
        return []
    jobs = yml.get('jobs', {})
    warm_job = jobs.get('warm', jobs.get('prepare', {}))
    return [s.get('name', '') for s in warm_job.get('steps', [])]


def _has_extra_warm(yml):
    """True if the warm job references extra-warm-commands."""
    if yml is None:
        return False
    jobs = yml.get('jobs', {})
    for job in jobs.values():
        for step in job.get('steps', []):
            env = step.get('env', {}) or {}
            run = step.get('run', '') or ''
            if 'extra-warm-commands' in str(env) or 'EXTRA_WARM' in run.upper():
                return True
    return False


def _has_submodule_init_before_warm(yml):
    """True if submodule init appears before extra-warm-commands in the warm job."""
    if yml is None:
        return False
    jobs = yml.get('jobs', {})
    # Look across all jobs for the warm-cache job
    warm_job = None
    for name, job in jobs.items():
        if 'warm' in name or 'prepare' in name:
            warm_job = job
            break
    if not warm_job:
        return False
    saw_submodule = False
    for step in warm_job.get('steps', []):
        run = step.get('run', '') or ''
        if 'submodule' in run.lower():
            saw_submodule = True
        if 'extra-warm' in run.lower() or 'EXTRA_WARM' in run.upper():
            return saw_submodule
    return True  # extra-warm not found — not an issue


def check(ctx):
    warnings = []

    # Check 1: static level-flags without -T (single-threaded Maven)
    # We can only check hard-coded flag strings — dynamic expressions are skipped.
    after_flags = _level_flags(ctx.after_yml)
    for level, flags in after_flags.items():
        if flags and '-T ' not in flags and '-T1' not in flags:
            warnings.append(f'{level}: level-flags have no -T flag — Maven build is single-threaded')

    # Check 2: extra-warm-commands without submodule init
    if _has_extra_warm(ctx.after_yml) and not _has_submodule_init_before_warm(ctx.after_yml):
        warnings.append(
            'extra-warm-commands present but no submodule init step found before it.\n'
            '  BOM POM resolution race: submodule must be init before BOM pre-install.\n'
            '  Add: git submodule update --init <submodule> before extra-warm-commands.'
        )

    if not warnings:
        return CheckResult(name='maven', status='ok', summary='no Maven-specific issues found')

    return CheckResult(
        name='maven',
        status='warn',
        summary=f'{len(warnings)} Maven issue(s) detected',
        detail='\n'.join(warnings),
    )
