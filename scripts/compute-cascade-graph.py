#!/usr/bin/env python3
"""
compute-cascade-graph.py — derive cascade targets from pipeline.yaml

Reads the pipeline topology and builds a repo-to-repo dependency graph.
Each repo's dependents are the repos that transitively need it — but only
direct dependents (one level down) are cascade targets.

Usage:
  # Full graph (JSON)
  python3 scripts/compute-cascade-graph.py --pipeline pipeline.yaml

  # Dependents of a specific repo
  python3 scripts/compute-cascade-graph.py --pipeline pipeline.yaml --repo platform

  # With org prefix for dispatch targets
  python3 scripts/compute-cascade-graph.py --pipeline pipeline.yaml --repo platform --org casehubio
"""

import argparse
import json
import sys
import yaml


def load_pipeline(path):
    with open(path) as f:
        return yaml.safe_load(f)


def extract_repos_per_level(pipeline):
    """Extract ordered list of (level_id, [repos]) from pipeline."""
    result = []
    for level in pipeline.get('levels', []):
        level_id = level['id']
        repos = set()
        if level.get('repos'):
            repos.update(level['repos'])
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                repos.update(stack.get('repos', []))
            elif isinstance(stack, list):
                repos.update(stack)
        for stack in level.get('extra-stacks', []):
            if isinstance(stack, dict):
                repos.update(stack.get('repos', []))
        result.append((level_id, sorted(repos)))
    return result


def build_level_deps(pipeline):
    """Build level dependency map from depends-on declarations."""
    levels = pipeline.get('levels', [])
    level_ids = [l['id'] for l in levels]
    deps = {}
    for i, level in enumerate(levels):
        level_id = level['id']
        declared = level.get('depends-on', [])
        if declared:
            deps[level_id] = declared
        elif i > 0:
            deps[level_id] = [level_ids[i - 1]]
        else:
            deps[level_id] = []
    return deps


def build_cascade_graph(pipeline):
    """Build repo-to-repo cascade graph from pipeline topology.

    If the topology has per-repo 'edges:' (from generate-topology.py),
    uses those for precise dependency routing. Otherwise falls back to
    level-based edges (every L(N-1) repo is a parent of every L(N) repo).

    Returns dict: {repo: {"dependents": [...], "parents": [...], "level": "L0"}}
    """
    levels_repos = extract_repos_per_level(pipeline)

    repo_to_level = {}
    for level_id, repos in levels_repos:
        for repo in repos:
            repo_to_level[repo] = level_id

    edges = pipeline.get('edges', {})
    if edges:
        # Per-repo edges from POM analysis — precise routing
        graph = {}
        for repo in sorted(repo_to_level.keys()):
            parents = edges.get(repo, [])
            if isinstance(parents, dict):
                parents = parents.get('depends_on', [])
            dependents = sorted(r for r, deps in edges.items()
                              if repo in (deps if isinstance(deps, list) else deps.get('depends_on', [])))
            graph[repo] = {
                'dependents': dependents,
                'parents': sorted(parents),
                'level': repo_to_level.get(repo, ''),
            }
        return graph

    # Fallback: level-based edges
    level_deps = build_level_deps(pipeline)
    level_to_repos = {level_id: repos for level_id, repos in levels_repos}

    downstream_levels = {}
    for level_id in [lr[0] for lr in levels_repos]:
        downstream_levels[level_id] = set()
        for other_id, parents in level_deps.items():
            if level_id in parents:
                downstream_levels[level_id].add(other_id)

    graph = {}
    for repo in sorted(repo_to_level.keys()):
        level = repo_to_level[repo]
        dependents = set()
        for dl in downstream_levels.get(level, set()):
            dependents.update(level_to_repos.get(dl, []))
        parents = set()
        for parent_level in level_deps.get(level, []):
            parents.update(level_to_repos.get(parent_level, []))
        graph[repo] = {
            'dependents': sorted(dependents),
            'parents': sorted(parents),
            'level': level,
        }

    return graph


def main():
    parser = argparse.ArgumentParser(description='Compute cascade graph from pipeline.yaml')
    parser.add_argument('--pipeline', required=True, help='Path to pipeline.yaml')
    parser.add_argument('--repo', help='Show dependents for a specific repo only')
    parser.add_argument('--org', help='Prefix dependents with org/ for dispatch targets')
    parser.add_argument('--json', action='store_true', help='Output as JSON (default)')
    args = parser.parse_args()

    pipeline = load_pipeline(args.pipeline)
    graph = build_cascade_graph(pipeline)

    if args.repo:
        if args.repo not in graph:
            print(f'Repo "{args.repo}" not found in pipeline. Available: {", ".join(sorted(graph.keys()))}',
                  file=sys.stderr)
            sys.exit(1)
        entry = graph[args.repo]
        dependents = entry['dependents']
        if args.org:
            dependents = [f'{args.org}/{d}' for d in dependents]
        print(json.dumps(dependents))
    else:
        if args.org:
            for repo, entry in graph.items():
                entry['dependents'] = [f'{args.org}/{d}' for d in entry['dependents']]
                entry['parents'] = [f'{args.org}/{p}' for p in entry['parents']]
        print(json.dumps(graph, indent=2))


if __name__ == '__main__':
    main()
