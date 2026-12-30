#!/usr/bin/env python3
"""
cascade-gate.py — check if all upstream parents have completed in this cascade wave.

Called by reactor.yml before the build starts. If not all parents are ready,
exits with code 78 (EX_CONFIG) to signal "skip build, wait for more parents."

Usage:
  python3 scripts/cascade-gate.py \
    --pipeline /path/to/topology.yaml \
    --repo platform \
    --org casehubio \
    --cascade-started-at 2026-12-30T08:47:28Z

Checks each parent repo's latest successful CI run. If all parents have
a success AFTER cascade-started-at, the gate opens (exit 0). Otherwise
exits 78 — the next parent's dispatch will re-trigger and re-check.
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone


def get_cascade_graph(pipeline_path, repo, org):
    """Get parent repos from the cascade graph."""
    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    graph_script = os.path.join(scripts_dir, 'compute-cascade-graph.py')
    result = subprocess.run(
        [sys.executable, graph_script, '--pipeline', pipeline_path,
         '--repo', repo, '--format', 'json'],
        capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        print(f'::warning::Failed to compute cascade graph: {result.stderr}')
        return []
    # compute-cascade-graph outputs dependents for --repo, not parents
    # We need a different approach — parse the full graph and get parents
    return []


def get_parents(pipeline_path, repo):
    """Get parent repos from the full cascade graph."""
    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    graph_script = os.path.join(scripts_dir, 'compute-cascade-graph.py')
    result = subprocess.run(
        [sys.executable, graph_script, '--pipeline', pipeline_path],
        capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        print(f'::warning::Failed to compute cascade graph: {result.stderr}')
        return []
    graph = json.loads(result.stdout)
    entry = graph.get(repo, {})
    return entry.get('parents', [])


def check_parent_status(parent_repo, cascade_started_at, gh_token):
    """Check if a parent repo has a successful CI run after the cascade started."""
    result = subprocess.run(
        ['gh', 'run', 'list', '--repo', parent_repo,
         '--workflow', 'overunity-ci.yml',
         '--status', 'success', '--limit', '1',
         '--json', 'createdAt,databaseId'],
        capture_output=True, text=True, timeout=15,
        env={**os.environ, 'GH_TOKEN': gh_token})

    if result.returncode != 0:
        print(f'  ⚠ {parent_repo}: failed to query — {result.stderr.strip()[:80]}')
        return False

    runs = json.loads(result.stdout)
    if not runs:
        print(f'  ✗ {parent_repo}: no successful runs found')
        return False

    run = runs[0]
    run_time = datetime.fromisoformat(run['createdAt'].replace('Z', '+00:00'))

    if run_time >= cascade_started_at:
        print(f'  ✓ {parent_repo}: success at {run["createdAt"]} (run {run["databaseId"]})')
        return True
    else:
        print(f'  ✗ {parent_repo}: latest success at {run["createdAt"]} — before cascade started at {cascade_started_at.isoformat()}')
        return False


def main():
    parser = argparse.ArgumentParser(description='Cascade gate — wait for all parents')
    parser.add_argument('--pipeline', required=True, help='Path to topology YAML')
    parser.add_argument('--repo', required=True, help='Current repo name (directory name in topology)')
    parser.add_argument('--org', required=True, help='GitHub org')
    parser.add_argument('--cascade-started-at', required=True, help='ISO timestamp of cascade root trigger')
    args = parser.parse_args()

    cascade_started = datetime.fromisoformat(args.cascade_started_at.replace('Z', '+00:00'))
    gh_token = os.environ.get('GH_TOKEN', '')

    parents = get_parents(args.pipeline, args.repo)

    if not parents:
        print('::notice::No upstream parents — gate open')
        sys.exit(0)

    parent_repos = [f'{args.org}/{p}' for p in parents]
    print(f'Checking {len(parent_repos)} parent(s): {", ".join(parent_repos)}')

    all_ready = True
    for parent in parent_repos:
        if not check_parent_status(parent, cascade_started, gh_token):
            all_ready = False

    if all_ready:
        print(f'::notice::All {len(parent_repos)} parents ready — gate open')
        sys.exit(0)
    else:
        print(f'::notice::Not all parents ready — gate closed, waiting for next dispatch')
        sys.exit(78)  # EX_CONFIG — signal "skip, not an error"


if __name__ == '__main__':
    main()
