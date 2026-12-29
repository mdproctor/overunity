"""pnpm/slice-specific health checks."""
from hc_types import CheckResult


def _l2_slice_count(yml):
    """Return number of matrix include entries for the level2 job."""
    if yml is None:
        return None
    jobs = yml.get('jobs', {})
    level2 = jobs.get('level2', {})
    with_block = level2.get('with', {}) or {}
    matrix_json = str(with_block.get('matrix_json', '') or '')
    # Only count if it's a literal (not a GH Actions expression)
    if matrix_json.startswith('${{'):
        return None
    try:
        import json
        m = json.loads(matrix_json)
        return len(m.get('include', []))
    except Exception:
        return None


def check(ctx):
    warnings = []

    # Check 1: L2 slice timing variance
    l2_timings = [t for t in ctx.timing if t.get('level', '').lower() == 'l2']
    if l2_timings:
        durations = [t['duration_s'] for t in l2_timings]
        max_dur = max(durations)
        min_dur = min(durations)
        if min_dur > 0:
            ratio = max_dur / min_dur
            if ratio > 1.3:
                diff = max_dur - min_dur
                warnings.append(
                    f'L2 slice variance {ratio:.1f}x across recent runs — may indicate slice imbalance.\n'
                    f'  Slowest observed: {max_dur/60:.0f}m  Fastest: {min_dur/60:.0f}m\n'
                    f'  Note: variance includes runner speed differences, not just slice imbalance.\n'
                    f'  If runners are consistent and ratio persists, rebalance:\n'
                    f'  Run: python3 scripts/generate-slices.py --rebalance'
                )

    # Check 2: slice count reduction
    before_slices = _l2_slice_count(ctx.before_yml)
    after_slices = _l2_slice_count(ctx.after_yml)
    if before_slices and after_slices and after_slices < before_slices:
        warnings.append(
            f'L2 slice count reduced {before_slices} → {after_slices}. '
            f'Each slice now carries ~{before_slices/after_slices:.1f}x the work — '
            f'verify total wall-clock does not regress.'
        )

    if not warnings:
        return CheckResult(name='pnpm', status='ok',
                           summary='no pnpm slice issues detected')

    return CheckResult(
        name='pnpm',
        status='warn',
        summary=f'{len(warnings)} pnpm slice issue(s) detected',
        detail='\n'.join(warnings),
    )
