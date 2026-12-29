"""Detects changes to level job dependency order and estimates critical-path impact."""
from hc_types import CheckResult

_LEVEL_JOBS = {
    'level1', 'level2', 'level3', 'level4', 'level5', 'level6', 'level7',
    'level4-concurrent', 'level4-sequential',
}


def _extract_deps(yml):
    """Return {job_name: [level_job_deps]} for all level jobs in yml."""
    if yml is None:
        return {}
    deps = {}
    for name, job in yml.get('jobs', {}).items():
        if name not in _LEVEL_JOBS:
            continue
        needs = job.get('needs', [])
        if isinstance(needs, str):
            needs = [needs]
        level_needs = [n for n in needs if n in _LEVEL_JOBS]
        deps[name] = level_needs
    return deps


def _avg_duration(timing, level):
    """Average duration in seconds for a given level key (e.g. 'l2')."""
    vals = [t['duration_s'] for t in timing if t.get('level', '').lower() == level]
    return sum(vals) / len(vals) if vals else None


def _critical_path(deps, timing):
    """Compute critical path length in seconds via topological DP."""
    # Build duration map: job -> avg seconds (or 0 if unknown)
    dur = {}
    level_map = {
        'level1': 'l1', 'level2': 'l2', 'level3': 'l3',
        'level4': 'l4', 'level4-concurrent': 'l4', 'level4-sequential': 'l4',
        'level5': 'l5', 'level6': 'l6', 'level7': 'l7',
    }
    for job in deps:
        avg = _avg_duration(timing, level_map.get(job, job))
        dur[job] = avg if avg is not None else 0

    # Memoised longest path
    memo = {}
    def longest(job):
        if job in memo:
            return memo[job]
        parents = deps.get(job, [])
        parent_max = max((longest(p) for p in parents), default=0)
        memo[job] = parent_max + dur.get(job, 0)
        return memo[job]

    return max((longest(j) for j in deps), default=0)


def check(ctx):
    before = _extract_deps(ctx.before_yml)
    after = _extract_deps(ctx.after_yml)

    changes = []
    all_jobs = set(before) | set(after)
    for job in sorted(all_jobs):
        b = set(before.get(job, []))
        a = set(after.get(job, []))
        if b != a:
            added = sorted(a - b)
            removed = sorted(b - a)
            changes.append((job, removed, added))

    if not changes:
        return CheckResult(name='level-dependency-order', status='ok',
                           summary='no level dependency changes')

    if not ctx.timing:
        lines = [f'{job}: removed={removed} added={added}' for job, removed, added in changes]
        return CheckResult(
            name='level-dependency-order',
            status='warn',
            summary=f'{len(changes)} level dependency change(s) — no timing data for impact estimate',
            detail='\n'.join(lines) + '\nManual review required.',
        )

    cp_before = _critical_path(before, ctx.timing)
    cp_after = _critical_path(after, ctx.timing)
    delta = cp_after - cp_before
    delta_m = delta / 60

    impact_str = f'{delta_m:+.0f}m to critical path'
    lines = [f'{job}: {before.get(job, [])} → {after.get(job, [])}' for job, _, _ in changes]
    detail = '\n'.join(lines) + f'\nBefore critical path: {cp_before/60:.0f}m  After: {cp_after/60:.0f}m'

    status = 'warn' if delta > 60 else 'ok'
    summary = f'{len(changes)} dependency change(s) — {impact_str}'
    return CheckResult(name='level-dependency-order', status=status,
                       summary=summary, detail=detail, impact=impact_str)
