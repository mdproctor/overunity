"""Detects when reactor.yml's level4 needs: diverges from pipeline.yaml depends-on."""
from hc_types import CheckResult


def _l4_reactor_mode(yml):
    """
    Returns 'concurrent', 'sequential', 'split', or 'monolithic'.
    'split'      — both level4-concurrent and level4-sequential present (new model)
    'monolithic' — single level4 job present (old model)
    'concurrent' — single level4 job depending on level2 or earlier
    'sequential' — single level4 job depending on level3
    """
    if yml is None:
        return None
    jobs = yml.get('jobs', {})
    has_concurrent = 'level4-concurrent' in jobs
    has_sequential = 'level4-sequential' in jobs
    if has_concurrent and has_sequential:
        return 'split'
    if has_concurrent:
        return 'concurrent'
    if has_sequential:
        return 'sequential'
    # Legacy monolithic level4
    if 'level4' not in jobs:
        return None
    needs = jobs['level4'].get('needs', [])
    if isinstance(needs, str):
        needs = [needs]
    if 'level3' in needs:
        return 'sequential'
    return 'concurrent'


def _pipeline_l4_dep(pipeline):
    """
    Returns the highest-level declared dependency for L4 in pipeline.yaml.
    Returns 'l3', 'l2', 'l1', or None.
    """
    if pipeline is None:
        return None
    for level in pipeline.get('levels', []):
        if level.get('id', '').upper() == 'L4':
            deps = [d.lower() for d in level.get('depends-on', [])]
            if 'l3' in deps:
                return 'l3'
            if 'l2' in deps:
                return 'l2'
            if 'l1' in deps:
                return 'l1'
            return None
    return None


def check(ctx):
    if ctx.pipeline is None:
        return CheckResult(
            name='dependency-mismatch',
            status='ok',
            summary='no pipeline provided — skipping mismatch check',
        )

    reactor_mode = _l4_reactor_mode(ctx.after_yml)
    pipeline_dep = _pipeline_l4_dep(ctx.pipeline)

    if reactor_mode == 'split':
        # New model: both slots present, routing is controlled by config output — ok
        return CheckResult(
            name='dependency-mismatch',
            status='ok',
            summary='level4 uses split-slot model — dependency routed via config output',
        )

    if reactor_mode == 'monolithic':
        return CheckResult(
            name='dependency-mismatch',
            status='warn',
            summary='level4 is monolithic — pipeline cannot express parallel L3∥L4',
            detail=(
                'reactor.yml has a single level4 job with a hardcoded needs: dependency.\n'
                'Replace with level4-concurrent + level4-sequential slots so consumers\n'
                'can opt into concurrent L3∥L4 via pipeline.yaml depends-on.'
            ),
        )

    if pipeline_dep is None:
        return CheckResult(
            name='dependency-mismatch',
            status='ok',
            summary='pipeline declares no explicit L4 dependency — reactor default applies',
        )

    # Check alignment
    if pipeline_dep == 'l3' and reactor_mode == 'sequential':
        return CheckResult(
            name='dependency-mismatch',
            status='ok',
            summary='L4 dependency aligned: pipeline declares l3, reactor uses sequential',
        )
    if pipeline_dep in ('l2', 'l1') and reactor_mode == 'concurrent':
        return CheckResult(
            name='dependency-mismatch',
            status='ok',
            summary=f'L4 dependency aligned: pipeline declares {pipeline_dep}, reactor uses concurrent',
        )

    # Mismatch
    return CheckResult(
        name='dependency-mismatch',
        status='error',
        summary=f'L4 mismatch: pipeline declares depends-on [{pipeline_dep}] but reactor uses {reactor_mode}',
        detail=(
            f'pipeline.yaml L4 depends-on: [{pipeline_dep}]\n'
            f'reactor.yml level4 mode: {reactor_mode}\n\n'
            'Either update pipeline.yaml depends-on to match reactor.yml wiring,\n'
            'or update reactor.yml to use the split-slot model so the consumer\n'
            'gets the correct execution order automatically.'
        ),
    )
