#!/usr/bin/env python3
"""
cascade-gate.py — verify all upstream parents have a successful build.

Gate for ad-hoc DAG cascade. Checks that every parent repo (from the
topology's per-repo edges) has at least one successful CI run. No
timestamp or wave-scoping — correctness comes from artifact download
pulling each parent's LATEST successful run artifacts.

Design rationale (use cases):
  UC1 (root push):  Full cascade. Parents succeed as the wave flows.
  UC2 (mid-graph):  Only changed repo rebuilds. Stable parents have
                    old successes — their artifacts are still correct.
  UC3 (SCC cycle):  Same-level parents are skipped (deadlock prevention).
  UC4 (concurrent): Multiple waves queue. Each run downloads latest
                    artifacts — last writer wins, both are correct.

Exit codes:
  0  — all parents have a successful run, gate open
  78 — a parent has never had a successful run (broken repo)

Usage:
  python3 scripts/cascade-gate.py \
    --pipeline /path/to/topology.yaml \
    --repo engine \
    --org casehubio
"""

import argparse
import json
import os
import subprocess
import sys


def get_parents(pipeline_path, repo):
    """Get parent repos from the cascade graph, excluding same-level SCC members."""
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
    my_level = entry.get('level', '')
    all_parents = entry.get('parents', [])
    filtered = []
    for p in all_parents:
        p_entry = graph.get(p, {})
        p_level = p_entry.get('level', '')
        if p_level and p_level == my_level:
            print(f'::notice::Skipping same-level parent {p} (both at {my_level}, SCC cycle)')
        else:
            filtered.append(p)
    return filtered


def check_parent_status(parent_repo, gh_token):
    """Check if a parent repo has any successful CI run.

    Returns (ready, run_id) — run_id of latest success for artifact download.
    """
    result = subprocess.run(
        ['gh', 'run', 'list', '--repo', parent_repo,
         '--workflow', 'overunity-ci.yml',
         '--status', 'success', '--limit', '1',
         '--json', 'createdAt,databaseId'],
        capture_output=True, text=True, timeout=15,
        env={**os.environ, 'GH_TOKEN': gh_token})

    if result.returncode != 0:
        print(f'  ⚠ {parent_repo}: failed to query — {result.stderr.strip()[:80]}')
        return False, None

    runs = json.loads(result.stdout)
    if not runs:
        print(f'  ✗ {parent_repo}: no successful runs ever — repo has never built')
        return False, None

    run = runs[0]
    print(f'  ✓ {parent_repo}: latest success at {run["createdAt"][:19]} (run {run["databaseId"]})')
    return True, str(run['databaseId'])


def main():
    parser = argparse.ArgumentParser(description='Cascade gate — verify parents have successful builds')
    parser.add_argument('--pipeline', required=True, help='Path to topology YAML')
    parser.add_argument('--repo', required=True, help='Current repo name (directory name in topology)')
    parser.add_argument('--org', required=True, help='GitHub org')
    # Legacy args — accepted but ignored (design simplified to no-timestamp)
    parser.add_argument('--cascade-started-at', default='', help='(ignored — kept for backward compat)')
    parser.add_argument('--source-repo', default='', help='(ignored — kept for backward compat)')
    args = parser.parse_args()

    gh_token = os.environ.get('GH_TOKEN', '')

    parents = get_parents(args.pipeline, args.repo)

    if not parents:
        print('::notice::No upstream parents (or all same-level) — gate open')
        sys.exit(0)

    parent_repos = [f'{args.org}/{p}' for p in parents]
    print(f'Checking {len(parent_repos)} parent(s): {", ".join(parent_repos)}')

    all_ready = True
    parent_runs = []
    for parent in parent_repos:
        ready, run_id = check_parent_status(parent, gh_token)
        if not ready:
            all_ready = False
        elif run_id:
            parent_runs.append({'repo': parent, 'run_id': run_id})

    if all_ready:
        print(f'::notice::All {len(parent_repos)} parents have successful runs — gate open')
        output_file = os.environ.get('GITHUB_OUTPUT', '')
        if output_file:
            with open(output_file, 'a') as f:
                f.write(f'parent_runs={json.dumps(parent_runs)}\n')
        sys.exit(0)
    else:
        print(f'::notice::One or more parents have never built successfully — gate closed')
        sys.exit(78)


if __name__ == '__main__':
    main()
