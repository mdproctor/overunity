"""pnpm/slice-specific health checks."""
import os
from hc_types import CheckResult

SLICE_LABELS = 'abcdefghijklmnopqrstuvwxyz'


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


def _check_slice_pins(pipeline, errors, warnings):
    """Validate slice-pins config in every sliceable level."""
    if not pipeline:
        return
    for level in pipeline.get('levels', []):
        level_id = level.get('id', '?')
        n_slices = level.get('slices', 0)
        pins = level.get('slice-pins', {})
        if not pins or not n_slices:
            continue

        valid_labels = set(SLICE_LABELS[:n_slices])
        seen_modules = {}

        for module_path, label in pins.items():
            # Error: same module pinned twice
            if module_path in seen_modules:
                errors.append(
                    f'[{level_id}] slice-pin duplicate: {module_path} pinned to '
                    f'both {seen_modules[module_path]!r} and {label!r}. '
                    f'Only the last pin would take effect.'
                )
            seen_modules[module_path] = label

            # Error: pin target label out of range
            if label not in valid_labels:
                errors.append(
                    f'[{level_id}] slice-pin {module_path}→{label!r}: label out of '
                    f'range — level has {n_slices} slice(s) '
                    f'({SLICE_LABELS[:n_slices]!r}). Pin will be skipped.'
                )

            # Warning: pinned path does not exist in the repo
            repos = level.get('repos', [])
            repo_name = repos[0] if repos else ''
            if repo_name and ctx_repo_root:
                full_path = os.path.join(ctx_repo_root, repo_name, module_path)
                if not os.path.exists(full_path):
                    warnings.append(
                        f'[{level_id}] slice-pin {module_path}→{label!r}: '
                        f'path does not exist in {repo_name}/. '
                        f'Pin will silently have no effect.'
                    )

        # Note: dependent-spillover detection happens in generate-slices.py at
        # build time (requires the full provider module graph). This check covers
        # only the structural config validations possible without the workspace.


# Module-level mutable so _check_slice_pins can reach ctx.repo_root
ctx_repo_root = None


def check(ctx):
    global ctx_repo_root
    ctx_repo_root = getattr(ctx, 'repo_root', None)
    errors = []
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

    # Check 3: slice-pins config validation
    _check_slice_pins(ctx.pipeline, errors, warnings)

    if not errors and not warnings:
        return CheckResult(name='pnpm', status='ok',
                           summary='no pnpm slice issues detected')

    if errors:
        return CheckResult(
            name='pnpm',
            status='error',
            summary=f'{len(errors)} slice-pin error(s), {len(warnings)} warning(s)',
            detail='\n'.join(errors + warnings),
        )

    return CheckResult(
        name='pnpm',
        status='warn',
        summary=f'{len(warnings)} pnpm slice issue(s) detected',
        detail='\n'.join(warnings),
    )
