#!/usr/bin/env python3
"""
detect-cross-level-deps.py — auto-detect modules with dependencies on
later-level repos or same-level repos in a different stack.

Reads a pre-computed artifact→repo→level JSON map (from check-cycles.py
--output-map) and scans module POMs for dependencies that cannot be
satisfied at the current build level.

If the artifact map is unavailable, exits 0 (no exclusions — safe default).
Cache-aware: skips exclusion when the dependency artifact already exists
in the local Maven cache.

Usage:
  python3 scripts/detect-cross-level-deps.py \
    --level L3 \
    --repos "engine" \
    --artifact-group "io/casehub" \
    --cache-path "~/.m2/repository" \
    --artifact-map /tmp/artifact-map.json

Output: -pl !ras-adapter,!goal-adapter   (or empty string)
"""

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

POM_NS = {'m': 'http://maven.apache.org/POM/4.0.0'}


def load_artifact_map(path):
    """Load JSON artifact map: artifactId → {repo, level}."""
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def parse_level_num(level_str):
    """Extract numeric level from 'L3' → 3."""
    return int(re.sub(r'\D', '', level_str))


def get_modules(repo_dir):
    """Read <module> entries from a repo's root pom.xml."""
    pom = os.path.join(repo_dir, 'pom.xml')
    if not os.path.isfile(pom):
        return []
    try:
        tree = ET.parse(pom)
    except ET.ParseError:
        return []
    modules = []
    for mod in tree.findall('.//m:modules/m:module', POM_NS):
        if mod.text:
            modules.append(mod.text)
    if not modules:
        for mod in tree.findall('.//modules/module'):
            if mod.text:
                modules.append(mod.text)
    return modules


def get_dependencies(pom_path, group_id):
    """Extract dependency artifactIds matching the given groupId."""
    if not os.path.isfile(pom_path):
        return []
    try:
        tree = ET.parse(pom_path)
    except ET.ParseError:
        return []
    deps = []
    for dep in tree.findall('.//m:dependencies/m:dependency', POM_NS):
        gid = dep.find('m:groupId', POM_NS)
        aid = dep.find('m:artifactId', POM_NS)
        if gid is not None and aid is not None and gid.text == group_id and aid.text:
            deps.append(aid.text)
    for dep in tree.findall('.//dependencies/dependency'):
        gid = dep.find('groupId')
        aid = dep.find('artifactId')
        if gid is not None and aid is not None and gid.text == group_id and aid.text:
            if aid.text not in deps:
                deps.append(aid.text)
    return deps


def detect_violations(repo_dir, repo_name, modules, current_level,
                      current_repos, artifact_map, group_id, cache_path):
    """Find modules with deps on later-level or same-level-different-stack repos."""
    violations = []
    for mod in modules:
        mod_pom = os.path.join(repo_dir, mod, 'pom.xml')
        if not os.path.isfile(mod_pom):
            continue
        deps = get_dependencies(mod_pom, group_id)
        for dep_artifact in deps:
            info = artifact_map.get(dep_artifact)
            if not info:
                continue
            dep_repo = info['repo']
            dep_level = parse_level_num(info['level'])
            if dep_repo == repo_name:
                continue
            if cache_path:
                cache_artifact_path = os.path.join(
                    cache_path, group_id.replace('.', '/'), dep_artifact)
                if os.path.isdir(cache_artifact_path):
                    continue
            if dep_level > current_level:
                violations.append((mod, dep_artifact, dep_repo, info['level']))
                break
            if dep_level == current_level and dep_repo not in current_repos:
                violations.append((mod, dep_artifact, dep_repo, info['level']))
                break
    return violations


def main():
    parser = argparse.ArgumentParser(description='Detect cross-level dependency violations')
    parser.add_argument('--level', required=True, help='Current level (e.g. L3)')
    parser.add_argument('--repos', required=True, help='Space-separated repo directories')
    parser.add_argument('--artifact-group', default='', help='Artifact group path (e.g. org/myorg)')
    parser.add_argument('--artifact-map', default='', help='Path to artifact-map.json')
    parser.add_argument('--cache-path', default='', help='Build cache path')
    args = parser.parse_args()

    artifact_map = load_artifact_map(args.artifact_map)
    if not artifact_map:
        sys.exit(0)

    current_level = parse_level_num(args.level)
    group_id = args.artifact_group.replace('/', '.')
    cache_path = os.path.expanduser(args.cache_path) if args.cache_path else ''
    current_repos = set(args.repos.split())

    all_violations = []
    for repo in args.repos.split():
        if repo == '.':
            continue
        modules = get_modules(repo)
        violations = detect_violations(
            repo, repo, modules, current_level, current_repos,
            artifact_map, group_id, cache_path)
        all_violations.extend(violations)

    if all_violations:
        mod_names = sorted(set(v[0] for v in all_violations))
        exclusion = '-pl ' + ','.join(f'!{m}' for m in mod_names)
        for mod, dep, dep_repo, dep_level in all_violations:
            print(f'::notice::Cross-level dep: {mod} depends on {dep} '
                  f'(from {dep_repo} at {dep_level}) — auto-excluded',
                  file=sys.stderr)
        print(exclusion)


if __name__ == '__main__':
    main()
