"""Detects when level jobs that were concurrent become sequential, or vice versa."""
from hc_types import CheckResult

_LEVEL_JOBS = {
    'level1', 'level2', 'level3', 'level4', 'level5', 'level6', 'level7',
    'level4-concurrent', 'level4-sequential',
}


def _build_graph(yml):
    if yml is None:
        return {}
    graph = {}
    for name, job in yml.get('jobs', {}).items():
        if name not in _LEVEL_JOBS:
            continue
        needs = job.get('needs', [])
        if isinstance(needs, str):
            needs = [needs]
        graph[name] = [n for n in needs if n in _LEVEL_JOBS]
    return graph


def _ancestors(graph, job, memo=None):
    """Return set of all transitive ancestors of job."""
    if memo is None:
        memo = {}
    if job in memo:
        return memo[job]
    result = set()
    for parent in graph.get(job, []):
        result.add(parent)
        result |= _ancestors(graph, parent, memo)
    memo[job] = result
    return result


def _concurrent_pairs(graph):
    """Return set of frozensets {a, b} where a and b can run in parallel."""
    jobs = list(graph.keys())
    pairs = set()
    memos = {}
    for i, a in enumerate(jobs):
        anc_a = _ancestors(graph, a, memos)
        for b in jobs[i+1:]:
            anc_b = _ancestors(graph, b, memos)
            if a not in anc_b and b not in anc_a:
                pairs.add(frozenset([a, b]))
    return pairs


def _avg_duration(timing, level_key):
    vals = [t['duration_s'] for t in timing if t.get('level', '').lower() == level_key]
    return sum(vals) / len(vals) if vals else None


def check(ctx):
    before_graph = _build_graph(ctx.before_yml)
    after_graph = _build_graph(ctx.after_yml)

    before_pairs = _concurrent_pairs(before_graph)
    after_pairs = _concurrent_pairs(after_graph)

    became_sequential = before_pairs - after_pairs
    became_concurrent = after_pairs - before_pairs

    if not became_sequential and not became_concurrent:
        return CheckResult(name='concurrency-change', status='ok',
                           summary='no concurrency changes')

    lines = []
    total_cost = 0

    level_key_map = {
        'level1': 'l1', 'level2': 'l2', 'level3': 'l3',
        'level4': 'l4', 'level4-concurrent': 'l4', 'level4-sequential': 'l4',
        'level5': 'l5', 'level6': 'l6', 'level7': 'l7',
    }

    for pair in sorted(became_sequential, key=sorted):
        a, b = sorted(pair)
        dur_a = _avg_duration(ctx.timing, level_key_map.get(a, a))
        dur_b = _avg_duration(ctx.timing, level_key_map.get(b, b))
        if dur_a and dur_b:
            cost = min(dur_a, dur_b)
            total_cost += cost
            lines.append(f'{a} ∥ {b} → sequential  (cost: +{cost/60:.0f}m)')
        else:
            lines.append(f'{a} ∥ {b} → sequential  (cost: unknown — no timing data)')

    for pair in sorted(became_concurrent, key=sorted):
        a, b = sorted(pair)
        dur_a = _avg_duration(ctx.timing, level_key_map.get(a, a))
        dur_b = _avg_duration(ctx.timing, level_key_map.get(b, b))
        if dur_a and dur_b:
            saved = min(dur_a, dur_b)
            lines.append(f'{a} → {b} sequential → concurrent  (saves: -{saved/60:.0f}m)')
        else:
            lines.append(f'{a} → {b} sequential → concurrent  (savings: unknown)')

    status = 'warn' if became_sequential else 'ok'
    impact = f'+{total_cost/60:.0f}m to critical path' if total_cost > 0 else None
    n_seq = len(became_sequential)
    n_par = len(became_concurrent)
    summary = ', '.join(filter(None, [
        f'{n_seq} pair(s) now sequential' if n_seq else None,
        f'{n_par} pair(s) now concurrent' if n_par else None,
    ]))

    return CheckResult(name='concurrency-change', status=status,
                       summary=summary, detail='\n'.join(lines), impact=impact)
