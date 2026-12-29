#!/usr/bin/env python3
"""
check-reactor-impact.py — analyse the timing and structural impact of reactor.yml changes.

Discovers and runs all healthcheck.py files under:
  scripts/checks/*/healthcheck.py
  scripts/providers/*/healthcheck.py
  scripts/backends/*/*/healthcheck.py

Usage:
  python3 scripts/check-reactor-impact.py [options]

Options:
  --base=<git-ref|file>  Before snapshot (default: HEAD~1)
  --after=<file>         After snapshot (default: .github/workflows/reactor.yml)
  --pipeline=<file>      Consumer pipeline.yaml for mismatch checks
  --repo=<org/name>      GitHub repo for fetching recent run timing data
  --runs=<N>             Number of recent runs to fetch (default: 5)
  --fail-on-warn         Exit 1 on warnings (not just errors)
  --json                 Output JSON instead of human-readable report

Exit codes: 0=all ok, 1=warnings (--fail-on-warn only), 2=errors
"""

import argparse
import importlib.util
import json
import pathlib
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

try:
    import yaml
except ImportError:
    print('ERROR: PyYAML not installed. Run: pip install pyyaml', file=sys.stderr)
    sys.exit(2)

# Inject checks/ dir so all healthcheck.py files can do `from hc_types import ...`
# regardless of their location (checks/*/  providers/*/  backends/*/*/).
_CHECKS_DIR = pathlib.Path(__file__).parent / 'checks'
if str(_CHECKS_DIR) not in sys.path:
    sys.path.insert(0, str(_CHECKS_DIR))

from hc_types import CheckContext, CheckResult  # noqa: E402


# ── Snapshot loading ──────────────────────────────────────────────────────────

def load_yml(source: str, is_git_ref: bool) -> Optional[Dict]:
    if is_git_ref:
        result = subprocess.run(
            ['git', 'show', f'{source}:.github/workflows/reactor.yml'],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            return None
        return yaml.safe_load(result.stdout)
    p = pathlib.Path(source)
    if not p.exists():
        return None
    return yaml.safe_load(p.read_text())


def _is_git_ref(s: str) -> bool:
    if pathlib.Path(s).exists():
        return False
    # Treat as git ref if it looks like one (HEAD~N, sha, branch name)
    return True


# ── Timing data ───────────────────────────────────────────────────────────────

def _parse_iso(s: str) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00'))
    except ValueError:
        return None


def fetch_timing(repo: str, n_runs: int = 5) -> List[Dict]:
    try:
        r = subprocess.run(
            ['gh', 'api', f'repos/{repo}/actions/workflows/reactor.yml/runs',
             '--jq',
             f'[.workflow_runs[] | select(.conclusion=="success")] | .[:' + str(n_runs) + '] | .[].id'],
            capture_output=True, text=True, timeout=30,
        )
        if r.returncode != 0:
            print(f'::warning::gh api failed — running without timing data', file=sys.stderr)
            return []
        run_ids = [int(x) for x in r.stdout.strip().split() if x.strip()]
    except (FileNotFoundError, subprocess.TimeoutExpired):
        print('::warning::gh not installed or timed out — running without timing data', file=sys.stderr)
        return []

    timing = []
    level_re_map = {
        'L1': 'l1', 'L2': 'l2', 'L3': 'l3', 'L4': 'l4',
        'L5': 'l5', 'L6': 'l6', 'L7': 'l7',
    }
    for run_id in run_ids:
        try:
            jr = subprocess.run(
                ['gh', 'api', f'repos/{repo}/actions/runs/{run_id}/jobs',
                 '--jq',
                 '.jobs[] | select(.name | test("/ L[0-9]")) | '
                 '{name: .name, started: .started_at, completed: .completed_at}'],
                capture_output=True, text=True, timeout=30,
            )
            if jr.returncode != 0:
                continue
            for line in jr.stdout.strip().splitlines():
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                started = _parse_iso(obj.get('started'))
                completed = _parse_iso(obj.get('completed'))
                if not started or not completed:
                    continue
                dur = (completed - started).total_seconds()
                name = obj.get('name', '')
                # Extract level key: "build / L2: ..." → "l2"
                for key, lk in level_re_map.items():
                    if f'/ {key}' in name or f'/ {key}:' in name:
                        timing.append({'level': lk, 'duration_s': dur, 'run_id': run_id})
                        break
        except subprocess.TimeoutExpired:
            continue
    return timing


# ── Check discovery and execution ─────────────────────────────────────────────

def discover_checks(scripts_dir: pathlib.Path) -> List[pathlib.Path]:
    patterns = [
        'checks/*/healthcheck.py',
        'providers/*/healthcheck.py',
        'backends/*/*/healthcheck.py',
    ]
    found = []
    for pattern in patterns:
        found.extend(sorted(scripts_dir.glob(pattern)))
    return found


def run_check(path: pathlib.Path, ctx: CheckContext) -> CheckResult:
    spec = importlib.util.spec_from_file_location(f'hc_{path.parent.name}', path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        result = mod.check(ctx)
        # Normalise: allow duck-typed objects or dataclasses
        return CheckResult(
            name=getattr(result, 'name', path.parent.name),
            status=getattr(result, 'status', 'ok'),
            summary=getattr(result, 'summary', ''),
            detail=getattr(result, 'detail', None),
            impact=getattr(result, 'impact', None),
        )
    except Exception as exc:
        return CheckResult(
            name=path.parent.name,
            status='error',
            summary=f'check raised exception: {exc}',
            detail=str(exc),
        )


# ── Reporting ─────────────────────────────────────────────────────────────────

_STATUS_ICON = {'ok': '✓', 'warn': '⚠', 'error': '✗'}
_STATUS_ORDER = {'error': 0, 'warn': 1, 'ok': 2}


def print_report(results: List[CheckResult]) -> None:
    print('overunity impact check')
    print('─' * 45)
    for r in results:
        icon = _STATUS_ICON.get(r.status, '?')
        print(f'{icon}  {r.name:<28} {r.summary}')
        if r.impact:
            print(f'   Impact: {r.impact}')
        if r.detail:
            for line in r.detail.splitlines():
                print(f'   {line}')
    print()
    errors = sum(1 for r in results if r.status == 'error')
    warnings = sum(1 for r in results if r.status == 'warn')
    parts = []
    if errors:
        parts.append(f'{errors} error(s)')
    if warnings:
        parts.append(f'{warnings} warning(s)')
    print(', '.join(parts) if parts else 'All checks passed.')


def print_json(results: List[CheckResult]) -> None:
    out = [
        {'name': r.name, 'status': r.status, 'summary': r.summary,
         'detail': r.detail, 'impact': r.impact}
        for r in results
    ]
    print(json.dumps(out, indent=2))


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description='Analyse reactor.yml change impact')
    parser.add_argument('--base', default='HEAD~1', help='Before snapshot (git ref or file)')
    parser.add_argument('--after', default='.github/workflows/reactor.yml')
    parser.add_argument('--pipeline', default=None)
    parser.add_argument('--repo', default=None)
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--fail-on-warn', action='store_true')
    parser.add_argument('--json', action='store_true', dest='json_out')
    args = parser.parse_args()

    base_is_ref = _is_git_ref(args.base)
    before_yml = load_yml(args.base, base_is_ref)
    after_yml = load_yml(args.after, False)
    if after_yml is None:
        print(f'ERROR: could not load {args.after}', file=sys.stderr)
        sys.exit(2)

    pipeline = None
    if args.pipeline:
        p = pathlib.Path(args.pipeline)
        if p.exists():
            pipeline = yaml.safe_load(p.read_text())

    timing = fetch_timing(args.repo, args.runs) if args.repo else []

    ctx = CheckContext(
        before_yml=before_yml,
        after_yml=after_yml,
        pipeline=pipeline,
        timing=timing,
        repo=args.repo,
    )

    scripts_dir = pathlib.Path(__file__).parent
    # Pre-inject checks/ so healthcheck.py files can `import hc_types` reliably
    checks_dir = str(scripts_dir / 'checks')
    if checks_dir not in sys.path:
        sys.path.insert(0, checks_dir)
    check_paths = discover_checks(scripts_dir)
    if not check_paths:
        print('No healthcheck.py files found — nothing to run.', file=sys.stderr)
        sys.exit(0)

    results = [run_check(p, ctx) for p in check_paths]
    results.sort(key=lambda r: (_STATUS_ORDER.get(r.status, 3), r.name))

    if args.json_out:
        print_json(results)
    else:
        print_report(results)

    has_errors = any(r.status == 'error' for r in results)
    has_warnings = any(r.status == 'warn' for r in results)
    if has_errors:
        sys.exit(2)
    if has_warnings and args.fail_on_warn:
        sys.exit(1)
    sys.exit(0)


if __name__ == '__main__':
    main()
