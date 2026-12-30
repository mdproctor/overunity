#!/usr/bin/env python3
"""
generate-topology.py — derive pipeline.yaml from POM dependencies across repos.

Walks a directory of sibling repos (or a submodule checkout), parses Maven
POMs to find inter-repo dependencies, topologically sorts repos into levels,
and outputs a pipeline.yaml suitable for reactor or ad-hoc cascade builds.

Usage:
  # From a directory of sibling repos
  python3 scripts/generate-topology.py --repos-dir /path/to/repos --group-id io.casehub

  # From a submodule checkout
  python3 scripts/generate-topology.py --repos-dir /path/to/casehub-all --group-id io.casehub

  # Output as pipeline.yaml (default) or JSON graph
  python3 scripts/generate-topology.py --repos-dir /path --group-id io.casehub --format json

  # With repo name mapping (directory name → GitHub repo name)
  python3 scripts/generate-topology.py --repos-dir /path --group-id io.casehub --repo-map artifact-repo-map.csv

  # Exclude repos
  python3 scripts/generate-topology.py --repos-dir /path --group-id io.casehub --exclude parent,distributions
"""

import argparse
import csv
import json
import os
import sys
import xml.etree.ElementTree as ET

NS = {'m': 'http://maven.apache.org/POM/4.0.0'}


def find_repos(repos_dir, exclude):
    """Find repo directories (each has a pom.xml at root)."""
    repos = []
    for name in sorted(os.listdir(repos_dir)):
        if name in exclude or name.startswith('.'):
            continue
        path = os.path.join(repos_dir, name)
        if os.path.isdir(path) and os.path.isfile(os.path.join(path, 'pom.xml')):
            repos.append(name)
    return repos


def parse_pom_coords(pom_path):
    """Extract groupId and artifactId from a POM."""
    try:
        tree = ET.parse(pom_path)
        root = tree.getroot()
        gid_el = root.find('m:groupId', NS)
        aid_el = root.find('m:artifactId', NS)
        parent_gid_el = root.find('m:parent/m:groupId', NS)
        gid = gid_el.text if gid_el is not None else (parent_gid_el.text if parent_gid_el is not None else '')
        aid = aid_el.text if aid_el is not None else ''
        return gid, aid
    except ET.ParseError:
        return '', ''


def discover_all_artifacts(repo_dir, group_id):
    """Discover all artifact coordinates (groupId:artifactId) in a repo."""
    artifacts = set()

    def walk(pom_path):
        try:
            root = ET.parse(pom_path).getroot()
            gid_el = root.find('m:groupId', NS)
            aid_el = root.find('m:artifactId', NS)
            parent_gid_el = root.find('m:parent/m:groupId', NS)
            gid = gid_el.text if gid_el is not None else (parent_gid_el.text if parent_gid_el is not None else '')
            aid = aid_el.text if aid_el is not None else ''
            if gid and aid and matches_group(gid, group_id):
                artifacts.add(f'{gid}:{aid}')
            for mod_el in root.findall('m:modules/m:module', NS) or root.findall('modules/module'):
                if mod_el.text:
                    sub_pom = os.path.join(os.path.dirname(pom_path), mod_el.text, 'pom.xml')
                    if os.path.isfile(sub_pom):
                        walk(sub_pom)
        except ET.ParseError:
            pass

    walk(os.path.join(repo_dir, 'pom.xml'))
    return artifacts


def collect_dependencies(repo_dir, group_id):
    """Collect inter-group compile/runtime dependencies from a repo's POMs.

    Only compile (default) and runtime scope create build ordering constraints.
    Test and provided scope are excluded — they don't require the upstream
    to be built first for compilation to succeed.
    """
    deps = set()
    SKIP_SCOPES = {'test', 'provided'}

    def _is_ordering_dep(dep_el):
        scope_el = dep_el.find('m:scope', NS)
        scope = scope_el.text.strip() if scope_el is not None and scope_el.text else 'compile'
        return scope not in SKIP_SCOPES

    def walk(pom_path):
        try:
            root = ET.parse(pom_path).getroot()
            # Parent POM inheritance — a version change in the parent BOM
            # affects all children, so this is a build ordering edge
            parent_el = root.find('m:parent', NS)
            if parent_el is not None:
                pg = parent_el.find('m:groupId', NS)
                pa = parent_el.find('m:artifactId', NS)
                if pg is not None and pa is not None and matches_group(pg.text, group_id):
                    deps.add(f'{pg.text}:{pa.text}')
            for dep in root.findall('m:dependencies/m:dependency', NS):
                g = dep.find('m:groupId', NS)
                a = dep.find('m:artifactId', NS)
                if g is not None and a is not None and matches_group(g.text, group_id) and _is_ordering_dep(dep):
                    deps.add(f'{g.text}:{a.text}')
            for dep in root.findall('m:profiles/m:profile/m:dependencies/m:dependency', NS):
                g = dep.find('m:groupId', NS)
                a = dep.find('m:artifactId', NS)
                if g is not None and a is not None and matches_group(g.text, group_id) and _is_ordering_dep(dep):
                    deps.add(f'{g.text}:{a.text}')
            for dep in root.findall('m:build/m:plugins/m:plugin/m:dependencies/m:dependency', NS):
                g = dep.find('m:groupId', NS)
                a = dep.find('m:artifactId', NS)
                if g is not None and a is not None and matches_group(g.text, group_id):
                    deps.add(f'{g.text}:{a.text}')
            for mod_el in root.findall('m:modules/m:module', NS) or root.findall('modules/module'):
                if mod_el.text:
                    sub_pom = os.path.join(os.path.dirname(pom_path), mod_el.text, 'pom.xml')
                    if os.path.isfile(sub_pom):
                        walk(sub_pom)
        except ET.ParseError:
            pass

    walk(os.path.join(repo_dir, 'pom.xml'))
    return deps


def matches_group(gid, group_id):
    return gid and (gid == group_id or gid.startswith(group_id + '.'))


def build_repo_graph(repos_dir, repo_names, group_id):
    """Build repo-to-repo dependency graph from POM analysis."""
    artifact_to_repo = {}
    repo_artifacts = {}
    repo_deps = {}

    for repo in repo_names:
        repo_dir = os.path.join(repos_dir, repo)
        artifacts = discover_all_artifacts(repo_dir, group_id)
        repo_artifacts[repo] = artifacts
        for art in artifacts:
            artifact_to_repo[art] = repo
            if art.endswith('-deployment'):
                base = art[:-len('-deployment')]
                artifact_to_repo[base + '-deployment'] = repo

    for repo in repo_names:
        repo_dir = os.path.join(repos_dir, repo)
        deps = collect_dependencies(repo_dir, group_id)
        upstream_repos = set()
        for dep in deps:
            source_repo = artifact_to_repo.get(dep)
            if source_repo is None and dep.endswith('-deployment'):
                source_repo = artifact_to_repo.get(dep[:-len('-deployment')])
            if source_repo and source_repo != repo:
                upstream_repos.add(source_repo)
        repo_deps[repo] = sorted(upstream_repos)

    return repo_deps


def find_sccs(repo_deps):
    """Find strongly connected components (Tarjan's algorithm).

    Repos in the same SCC have mutual dependencies and must be built
    together (same level). Returns list of sets, each a component.
    """
    index_counter = [0]
    stack = []
    lowlink = {}
    index = {}
    on_stack = set()
    result = []
    all_repos = set(repo_deps.keys())

    def strongconnect(v):
        index[v] = index_counter[0]
        lowlink[v] = index_counter[0]
        index_counter[0] += 1
        stack.append(v)
        on_stack.add(v)

        for w in repo_deps.get(v, []):
            if w not in all_repos:
                continue
            if w not in index:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], index[w])

        if lowlink[v] == index[v]:
            component = set()
            while True:
                w = stack.pop()
                on_stack.discard(w)
                component.add(w)
                if w == v:
                    break
            result.append(component)

    for v in sorted(all_repos):
        if v not in index:
            strongconnect(v)

    return result


def topological_levels(repo_deps):
    """Sort repos into levels, collapsing cycles into the same level.

    Uses Tarjan's SCC algorithm to find mutual dependencies, then
    contracts each SCC into a single node for topological sorting.
    """
    sccs = find_sccs(repo_deps)
    all_repos = set(repo_deps.keys())

    repo_to_scc = {}
    for i, scc in enumerate(sccs):
        for repo in scc:
            repo_to_scc[repo] = i

    scc_deps = {i: set() for i in range(len(sccs))}
    for repo, deps in repo_deps.items():
        src_scc = repo_to_scc.get(repo)
        if src_scc is None:
            continue
        for dep in deps:
            if dep not in all_repos:
                continue
            dst_scc = repo_to_scc.get(dep)
            if dst_scc is not None and dst_scc != src_scc:
                scc_deps[src_scc].add(dst_scc)

    in_degree = {i: 0 for i in range(len(sccs))}
    for scc_id, deps in scc_deps.items():
        in_degree[scc_id] = len(deps)

    levels = []
    remaining = set(range(len(sccs)))

    while remaining:
        level_sccs = sorted(i for i in remaining if in_degree[i] == 0)
        if not level_sccs:
            print(f'Warning: unresolvable cycle in SCC graph', file=sys.stderr)
            level_sccs = sorted(remaining)
        level_repos = []
        for scc_id in level_sccs:
            level_repos.extend(sorted(sccs[scc_id]))
        levels.append(sorted(level_repos))
        remaining -= set(level_sccs)
        for i in remaining:
            in_degree[i] = len(scc_deps[i] & remaining)

    return levels


def format_pipeline_yaml(levels, repo_deps, repo_map=None):
    """Format topology as edges-first YAML with derived levels.

    Edges are the source of truth (from POM analysis).
    Levels are a derived view for reactor pipeline execution.
    """
    lines = [
        '# Topology — auto-generated from POM dependency analysis',
        '#',
        '# edges: source of truth — actual per-repo dependencies',
        '# levels: derived view — grouped for reactor pipeline execution',
        '',
        'edges:',
    ]
    for repo in sorted(repo_deps.keys()):
        display = repo_map.get(repo, repo) if repo_map else repo
        deps = repo_deps.get(repo, [])
        mapped_deps = [repo_map.get(d, d) if repo_map else d for d in deps]
        if mapped_deps:
            lines.append(f'  {display}: [{", ".join(mapped_deps)}]')
        else:
            lines.append(f'  {display}: []')
    lines.append('')
    lines.append('# Levels derived from edges via topological sort.')
    lines.append('# Hand-tune for runner efficiency (merge levels, adjust stacks).')
    lines.append('levels:')
    for i, repos in enumerate(levels):
        lines.append(f'  - id: L{i}')
        if i > 0:
            lines.append(f'    resume: true')
        lines.append(f'    stacks:')
        for repo in repos:
            display = repo_map.get(repo, repo) if repo_map else repo
            lines.append(f'      - [{display}]')
    return '\n'.join(lines) + '\n'


def format_json(levels, repo_deps, repo_map=None):
    """Format as JSON graph with levels and edges."""
    result = {
        'levels': [],
        'edges': {},
    }
    for i, repos in enumerate(levels):
        result['levels'].append({
            'id': f'L{i}',
            'repos': [repo_map.get(r, r) if repo_map else r for r in repos],
        })
    for repo, deps in sorted(repo_deps.items()):
        name = repo_map.get(repo, repo) if repo_map else repo
        result['edges'][name] = {
            'depends_on': [repo_map.get(d, d) if repo_map else d for d in deps],
        }
    return json.dumps(result, indent=2)


def load_repo_map(path):
    """Load artifact-repo-map.csv: directory_name,github_repo_name."""
    mapping = {}
    with open(path) as f:
        reader = csv.reader(f)
        for row in reader:
            if len(row) >= 2 and not row[0].startswith('#'):
                mapping[row[0].strip()] = row[1].strip()
    return mapping


def main():
    parser = argparse.ArgumentParser(description='Generate pipeline topology from POM dependencies')
    parser.add_argument('--repos-dir', required=True, help='Directory containing repo subdirectories')
    parser.add_argument('--group-id', required=True, help='Maven groupId to track (e.g. io.casehub)')
    parser.add_argument('--format', choices=['yaml', 'json'], default='yaml', help='Output format')
    parser.add_argument('--repo-map', help='CSV mapping directory names to display names')
    parser.add_argument('--exclude', default='', help='Comma-separated repos to exclude')
    parser.add_argument('--output', help='Output file (default: stdout)')
    args = parser.parse_args()

    exclude = set(args.exclude.split(',')) if args.exclude else set()
    repo_names = find_repos(args.repos_dir, exclude)

    if not repo_names:
        print(f'No repos found in {args.repos_dir}', file=sys.stderr)
        sys.exit(1)

    repo_map = load_repo_map(args.repo_map) if args.repo_map else None
    repo_deps = build_repo_graph(args.repos_dir, repo_names, args.group_id)
    levels = topological_levels(repo_deps)

    if args.format == 'yaml':
        output = format_pipeline_yaml(levels, repo_deps, repo_map)
    else:
        output = format_json(levels, repo_deps, repo_map)

    if args.output:
        with open(args.output, 'w') as f:
            f.write(output)
        print(f'Wrote {args.output} ({len(repo_names)} repos, {len(levels)} levels)', file=sys.stderr)
    else:
        print(output)


if __name__ == '__main__':
    main()
