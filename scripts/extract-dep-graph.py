#!/usr/bin/env python3
"""
extract-dep-graph.py — extract cross-repo Maven dependency edges from POM files.

Scans a directory tree for pom.xml files, identifies dependencies within
the specified org groupId, and outputs the dependency graph as JSON.

Usage:
  python3 scripts/extract-dep-graph.py --root /path/to/repos --org-group io.casehub
  python3 scripts/extract-dep-graph.py --root /path/to/repos --org-group io.casehub --json
"""

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET


def parse_pom(pom_path):
    try:
        tree = ET.parse(pom_path)
    except ET.ParseError:
        return None, []

    root = tree.getroot()
    ns = ''
    if '}' in root.tag:
        ns = root.tag.split('}')[0] + '}'

    group_id = root.findtext(f'{ns}groupId', '')
    artifact_id = root.findtext(f'{ns}artifactId', '')

    if not group_id:
        parent = root.find(f'{ns}parent')
        if parent is not None:
            group_id = parent.findtext(f'{ns}groupId', '')

    deps = []
    for dep_section in [f'{ns}dependencies', f'{ns}dependencyManagement/{ns}dependencies']:
        section = root.find(dep_section)
        if section is not None:
            for dep in section.findall(f'{ns}dependency'):
                dep_group = dep.findtext(f'{ns}groupId', '')
                dep_artifact = dep.findtext(f'{ns}artifactId', '')
                if dep_group and dep_artifact:
                    deps.append((dep_group, dep_artifact))

    return (group_id, artifact_id), deps


def extract_graph(root_dir, org_group):
    artifact_to_repo = {}
    repo_deps = {}

    for entry in os.listdir(root_dir):
        pom_path = os.path.join(root_dir, entry, 'pom.xml')
        if not os.path.isfile(pom_path):
            continue

        identity, deps = parse_pom(pom_path)
        if identity is None:
            continue

        group_id, artifact_id = identity
        if not artifact_id:
            continue

        artifact_to_repo[artifact_id] = entry
        repo_deps[entry] = [(g, a) for g, a in deps if g == org_group]

    graph = {}
    for repo, deps in repo_deps.items():
        dep_repos = []
        for dep_group, dep_artifact in deps:
            if dep_artifact in artifact_to_repo:
                dep_repo = artifact_to_repo[dep_artifact]
                if dep_repo != repo:
                    dep_repos.append(dep_repo)
        graph[repo] = sorted(set(dep_repos))

    return graph


def main():
    parser = argparse.ArgumentParser(description='Extract cross-repo Maven dependency graph')
    parser.add_argument('--root', required=True, help='Root directory containing repo directories')
    parser.add_argument('--org-group', required=True, help='Maven groupId to filter for (e.g. io.casehub)')
    parser.add_argument('--json', action='store_true', help='Output as JSON')
    args = parser.parse_args()

    graph = extract_graph(args.root, args.org_group)

    if args.json:
        print(json.dumps(graph, indent=2, sort_keys=True))
    else:
        for repo in sorted(graph):
            deps = graph[repo]
            if deps:
                print(f'{repo} → {", ".join(deps)}')
            else:
                print(f'{repo} (leaf)')


if __name__ == '__main__':
    main()
