#!/usr/bin/env python3
"""
detect-cross-level-deps.py — auto-detect modules with dependencies on later-level repos.

Scans each module's pom.xml for dependencies whose source repo builds at a later
level in the pipeline topology. Outputs -pl exclusions for those modules so they
are automatically skipped without manual extra-args.

Usage:
  python3 scripts/detect-cross-level-deps.py \
    --pipeline pipeline.yaml \
    --level L3 \
    --repos "engine" \
    --artifact-group "io/casehub" \
    [--artifact-map artifact-repo-map.csv]

Output: -pl !ras-adapter,!goal-adapter   (or empty string if no violations)
"""

import argparse
import csv
import os
import re
import sys
import xml.etree.ElementTree as ET

POM_NS = {'m': 'http://maven.apache.org/POM/4.0.0'}


def load_pipeline(path):
    try:
        import yaml
    except ImportError:
        return None
    if not os.path.isfile(path):
        return None
    with open(path) as f:
        return yaml.safe_load(f)


def build_repo_level_map(pipeline):
    """Map each repo name to its level number."""
    repo_levels = {}
    for level in pipeline.get('levels', []):
        level_id = level['id']
        level_num = int(re.sub(r'\D', '', level_id))
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                for repo in stack['repos']:
                    repo_levels[repo] = level_num
            else:
                for repo in stack:
                    repo_levels[repo] = level_num
    return repo_levels


def load_artifact_map(path):
    """Load artifact-repo-map.csv: artifactId → repo name."""
    mapping = {}
    if not path or not os.path.isfile(path):
        return mapping
    with open(path) as f:
        for row in csv.reader(f):
            if len(row) >= 2:
                mapping[row[0].strip()] = row[1].strip()
    return mapping


def infer_repo_from_artifact(artifact_id, artifact_prefix, artifact_map):
    """Guess which repo an artifactId belongs to."""
    if artifact_id in artifact_map:
        return artifact_map[artifact_id]

    name = artifact_id
    if name.startswith(artifact_prefix + '-'):
        name = name[len(artifact_prefix) + 1:]

    # casehub-engine-api → engine
    # casehub-qhorus-runtime-core → qhorus
    # Take the first segment after stripping the prefix
    parts = name.split('-')
    if parts:
        return parts[0]
    return name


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
    # Also check without namespace
    for dep in tree.findall('.//dependencies/dependency'):
        gid = dep.find('groupId')
        aid = dep.find('artifactId')
        if gid is not None and aid is not None and gid.text == group_id and aid.text:
            if aid.text not in deps:
                deps.append(aid.text)
    return deps


def detect_violations(repo_dir, repo_name, modules, current_level, repo_levels,
                      artifact_prefix, artifact_map, group_id, cache_path):
    """Find modules with deps on repos at later levels.

    Only excludes when the dependency artifact is NOT in the local cache.
    If the artifact exists in the cache (from a prior build or GitHub Packages),
    the module can compile and should not be excluded.
    """
    violations = []
    for mod in modules:
        mod_pom = os.path.join(repo_dir, mod, 'pom.xml')
        if not os.path.isfile(mod_pom):
            continue
        deps = get_dependencies(mod_pom, group_id)
        for dep_artifact in deps:
            dep_repo = infer_repo_from_artifact(dep_artifact, artifact_prefix, artifact_map)
            dep_level = repo_levels.get(dep_repo)
            if dep_level is not None and dep_level > current_level:
                # Check if the artifact exists in the local cache
                if cache_path:
                    artifact_dir = os.path.join(cache_path, dep_artifact.replace('-', '/', 1) if '/' not in dep_artifact else dep_artifact)
                    # Simple check: look for the artifact directory in cache
                    cache_artifact_path = os.path.join(
                        cache_path, group_id.replace('.', '/'), dep_artifact)
                    if os.path.isdir(cache_artifact_path):
                        continue  # available in cache, skip
                violations.append((mod, dep_artifact, dep_repo, dep_level))
                break
    return violations


def main():
    parser = argparse.ArgumentParser(description='Detect cross-level dependency violations')
    parser.add_argument('--pipeline', default='pipeline.yaml', help='Path to pipeline.yaml')
    parser.add_argument('--level', required=True, help='Current level (e.g. L3)')
    parser.add_argument('--repos', required=True, help='Space-separated repo directories')
    parser.add_argument('--artifact-group', default='io/casehub', help='Artifact group path (slashes)')
    parser.add_argument('--artifact-map', default='', help='Path to artifact-repo-map.csv')
    parser.add_argument('--cache-path', default='', help='Build cache path (e.g. ~/.m2/repository)')
    args = parser.parse_args()

    pipeline = load_pipeline(args.pipeline)
    if not pipeline:
        sys.exit(0)

    repo_levels = build_repo_level_map(pipeline)
    current_level = int(re.sub(r'\D', '', args.level))
    group_id = args.artifact_group.replace('/', '.')
    artifact_prefix = args.artifact_group.split('/')[-1] if '/' in args.artifact_group else args.artifact_group
    artifact_map = load_artifact_map(args.artifact_map)
    cache_path = os.path.expanduser(args.cache_path) if args.cache_path else ''

    all_violations = []
    for repo in args.repos.split():
        if repo == '.':
            continue
        modules = get_modules(repo)
        violations = detect_violations(
            repo, repo, modules, current_level, repo_levels,
            artifact_prefix, artifact_map, group_id, cache_path)
        all_violations.extend(violations)

    if all_violations:
        mod_names = sorted(set(v[0] for v in all_violations))
        exclusion = '-pl ' + ','.join(f'!{m}' for m in mod_names)
        for mod, dep, dep_repo, dep_level in all_violations:
            print(f'::notice::Cross-level dep: {mod} depends on {dep} (from {dep_repo} at L{dep_level}) — auto-excluded',
                  file=sys.stderr)
        print(exclusion)


if __name__ == '__main__':
    main()
