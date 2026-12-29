"""Detects when level timeouts are tightened relative to recent run data."""
from hc_types import CheckResult

_LEVEL_JOBS = {
    'level1', 'level2', 'level3', 'level4', 'level5', 'level6', 'level7',
    'level4-concurrent', 'level4-sequential',
}
_LEVEL_KEY = {
    'level1': 'l1', 'level2': 'l2', 'level3': 'l3',
    'level4': 'l4', 'level4-concurrent': 'l4', 'level4-sequential': 'l4',
    'level5': 'l5', 'level6': 'l6', 'level7': 'l7',
}


def _extract_timeouts(yml):
    """Return {job_name: timeout_minutes} from level jobs' with.timeout inputs."""
    if yml is None:
        return {}
    timeouts = {}
    for name, job in yml.get('jobs', {}).items():
        if name not in _LEVEL_JOBS:
            continue
        # Timeout is passed as a `with:` input to the reusable workflow
        with_block = job.get('with', {}) or {}
        raw = with_block.get('timeout', '')
        # May be an expression like ${{ fromJSON(...).l1 }} — skip those
        if raw and not str(raw).startswith('${{'):
            try:
                timeouts[name] = int(raw)
            except (ValueError, TypeError):
                pass
    return timeouts


def _max_duration_min(timing, level_key):
    vals = [t['duration_s'] for t in timing if t.get('level', '').lower() == level_key]
    return max(vals) / 60 if vals else None


def check(ctx):
    after_timeouts = _extract_timeouts(ctx.after_yml)
    before_timeouts = _extract_timeouts(ctx.before_yml)

    if not after_timeouts and not ctx.timing:
        return CheckResult(name='timeout-budget', status='ok',
                           summary='no static timeouts or timing data to check')

    warnings = []
    errors = []

    for job, timeout_min in after_timeouts.items():
        level_key = _LEVEL_KEY.get(job, job)
        max_run_min = _max_duration_min(ctx.timing, level_key)

        if max_run_min is not None:
            headroom = timeout_min - max_run_min
            headroom_pct = headroom / timeout_min * 100
            if headroom_pct < 20:
                # Check if timeout was also reduced from before
                old_timeout = before_timeouts.get(job)
                if old_timeout and timeout_min < old_timeout and max_run_min > timeout_min * 0.8:
                    errors.append(
                        f'{job}: timeout reduced {old_timeout}m→{timeout_min}m but '
                        f'recent max run was {max_run_min:.0f}m (only {headroom:.0f}m headroom)'
                    )
                else:
                    warnings.append(
                        f'{job}: {max_run_min:.0f}m max run vs {timeout_min}m timeout '
                        f'({headroom_pct:.0f}% headroom)'
                    )

    if errors:
        return CheckResult(
            name='timeout-budget',
            status='error',
            summary=f'{len(errors)} timeout(s) reduced below safe headroom',
            detail='\n'.join(errors + warnings) or None,
        )
    if warnings:
        return CheckResult(
            name='timeout-budget',
            status='warn',
            summary=f'{len(warnings)} timeout(s) with <20% headroom vs recent runs',
            detail='\n'.join(warnings),
        )
    return CheckResult(name='timeout-budget', status='ok',
                       summary='all timeouts have adequate headroom')
