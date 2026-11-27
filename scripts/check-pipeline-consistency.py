#!/usr/bin/env python3
"""
check-pipeline-consistency.py — validate that pipeline.yaml and the
workflow definition agree on repos, levels, and resume options.

Exit 0 if consistent, exit 1 with specific diffs if not.

Usage:
  python3 scripts/check-pipeline-consistency.py
  python3 scripts/check-pipeline-consistency.py --pipeline path/to/pipeline.yaml
  python3 scripts/check-pipeline-consistency.py --workflow path/to/reactor.yml
"""

import os
import re
import sys
import argparse
import configparser
from pathlib import Path


def parse_csv_repos(csv_path):
    repos = set()
    with open(csv_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            name = line.split(',')[0].strip()
            if name:
                repos.add(name)
    return repos


def parse_pipeline_yaml(pipeline_path):
    try:
        import yaml
    except ImportError:
        print('ERROR: PyYAML not installed. Run: pip install pyyaml', file=sys.stderr)
        sys.exit(1)

    with open(pipeline_path) as f:
        pipeline = yaml.safe_load(f)

    repos = set()
    levels = []
    resume_levels = set()

    for level in pipeline.get('levels', []):
        level_id = level['id']
        level_repos = set()

        if level.get('repos'):
            level_repos.update(level['repos'])
        for stack in level.get('stacks', []):
            level_repos.update(stack)

        # Slice labels (like "Platform A") aren't repo names — skip them
        # when repos: is set, the stacks contain display names not dirs
        if level.get('repos') and level.get('slices'):
            level_repos = set(level['repos'])

        repos.update(level_repos)
        levels.append({
            'id': level_id,
            'repos': level_repos,
            'stacks': level.get('stacks', []),
            'slices': level.get('slices'),
            'resume': level.get('resume', False),
            'raw_repos': level.get('repos'),
        })

        if level.get('resume'):
            resume_levels.add(level_id)

    return repos, levels, resume_levels


def parse_gitmodules(repo_root):
    gitmodules_path = os.path.join(repo_root, '.gitmodules')
    if not os.path.isfile(gitmodules_path):
        return set()

    config = configparser.ConfigParser()
    config.read(gitmodules_path)

    submodules = set()
    for section in config.sections():
        if section.startswith('submodule '):
            path = config.get(section, 'path', fallback=None)
            if path:
                submodules.add(path)
    return submodules


def parse_workflow_resume_levels(workflow_path):
    resume_levels = set()
    with open(workflow_path) as f:
        content = f.read()

    # Find resume_from options in workflow_dispatch inputs
    in_resume = False
    in_options = False
    for line in content.split('\n'):
        stripped = line.strip()
        if 'resume_from:' in stripped:
            in_resume = True
            continue
        if in_resume and 'options:' in stripped:
            in_options = True
            continue
        if in_options:
            if stripped.startswith('- '):
                val = stripped[2:].strip().strip("'\"")
                if val:
                    resume_levels.add(val)
            elif not stripped.startswith('-') and not stripped.startswith('#'):
                break
        if in_resume and not in_options and 'type:' in stripped:
            continue
        if in_resume and not in_options and stripped and not stripped.startswith('#') and 'description:' not in stripped and 'default:' not in stripped and 'type:' not in stripped and 'options:' not in stripped:
            in_resume = False

    return resume_levels


def parse_workflow_matrices(workflow_path):
    """Extract matrix definitions per level from reactor.yml."""
    matrices = {}
    with open(workflow_path) as f:
        content = f.read()

    # Find level job names and their matrix includes
    # Pattern: level job has name like "L1: ${{ matrix.name }}" or "L7: drafthouse"
    current_level = None
    current_repos = []
    in_matrix = False
    in_include = False

    for line in content.split('\n'):
        # Match job name pattern to identify level
        name_match = re.match(r'\s+name:\s*"(L\d+):.*"', line)
        if name_match:
            if current_level and current_repos:
                matrices[current_level] = set(current_repos)
            current_level = name_match.group(1)
            current_repos = []
            in_matrix = False
            in_include = False
            continue

        # Match matrix repos
        if current_level:
            repos_match = re.match(r'\s+repos:\s*["\']?(.+?)["\']?\s*$', line)
            if repos_match and not line.strip().startswith('#'):
                current_repos.extend(repos_match.group(1).split())

            repo_match = re.match(r'\s+repo:\s*\[(.+)\]', line)
            if repo_match:
                for r in repo_match.group(1).split(','):
                    r = r.strip().strip("'\"")
                    if r:
                        current_repos.append(r)

            # Single-job levels: "for repo in scaffold fsitrading"
            for_match = re.search(r'for repo in (.+?);', line)
            if for_match and 'matrix' not in for_match.group(1) and 'REPOS' not in for_match.group(1):
                for r in for_match.group(1).strip().split():
                    if r not in ('${{', '}}') and not r.startswith('$'):
                        current_repos.append(r)

            # Hardcoded submodule init: "git submodule update --init --depth=1 parent platform drafthouse"
            init_match = re.search(r'git submodule update --init.*parent platform (.+)', line)
            if init_match and 'matrix' not in init_match.group(1):
                for r in init_match.group(1).strip().split():
                    if r not in current_repos and not r.startswith('$'):
                        current_repos.append(r)

    if current_level and current_repos:
        matrices[current_level] = set(current_repos)

    return matrices


def main():
    parser = argparse.ArgumentParser(description='Check pipeline consistency')
    parser.add_argument('--pipeline', type=str, default=None,
                        help='Path to pipeline.yaml')
    parser.add_argument('--workflow', type=str, default=None,
                        help='Path to reactor.yml')
    parser.add_argument('--fix-hint', action='store_true',
                        help='Suggest fixes for inconsistencies')
    args = parser.parse_args()

    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(script_dir)

    pipeline_path = args.pipeline or os.path.join(repo_root, 'pipeline.yaml')
    if not os.path.exists(pipeline_path):
        pipeline_path = os.path.join(repo_root, 'docs', 'pipeline.yaml')
    workflow_path = args.workflow or os.path.join(repo_root, '.github', 'workflows', 'reactor.yml')

    errors = []
    warnings = []

    # 1. Parse all sources
    print('=== Pipeline consistency check ===\n')

    pipeline_repos, levels, resume_levels = parse_pipeline_yaml(pipeline_path)
    print(f'  pipeline.yaml: {len(pipeline_repos)} repos across {len(levels)} levels')

    workflow_resume = parse_workflow_resume_levels(workflow_path)
    workflow_matrices = parse_workflow_matrices(workflow_path)
    print(f'  reactor.yml: {len(workflow_matrices)} level matrices, resume levels: {sorted(workflow_resume)}')

    print()

    # 2. Cross-validate

    # Resume levels: pipeline.yaml vs reactor.yml
    if resume_levels != workflow_resume:
        only_pipeline = resume_levels - workflow_resume
        only_workflow = workflow_resume - resume_levels
        if only_pipeline:
            errors.append(f'Resume levels in pipeline.yaml but not reactor.yml: {sorted(only_pipeline)}')
        if only_workflow:
            errors.append(f'Resume levels in reactor.yml but not pipeline.yaml: {sorted(only_workflow)}')

    # Pipeline stacks vs workflow matrices (repo assignments)
    for level in levels:
        level_id = level['id']
        if level.get('slices'):
            continue  # sliced levels don't have matrix repos to compare

        # Collect all repos from pipeline stacks
        pipeline_level_repos = set()
        for stack in level['stacks']:
            pipeline_level_repos.update(stack)

        # Compare with workflow matrix
        if level_id in workflow_matrices:
            workflow_level_repos = workflow_matrices[level_id]
            if pipeline_level_repos != workflow_level_repos:
                only_pipeline = pipeline_level_repos - workflow_level_repos
                only_workflow = workflow_level_repos - pipeline_level_repos
                if only_pipeline:
                    errors.append(f'{level_id}: in pipeline.yaml stacks but not reactor.yml matrix: {sorted(only_pipeline)}')
                if only_workflow:
                    warnings.append(f'{level_id}: in reactor.yml matrix but not pipeline.yaml stacks: {sorted(only_workflow)}')
        else:
            if pipeline_level_repos:
                warnings.append(f'{level_id}: has repos in pipeline.yaml but no matrix found in reactor.yml')

    # 3. Report
    print()
    if warnings:
        print(f'WARNINGS ({len(warnings)}):')
        for w in warnings:
            print(f'  ⚠ {w}')
        print()

    if errors:
        print(f'ERRORS ({len(errors)}):')
        for e in errors:
            print(f'  ✗ {e}')
        print(f'\n=== FAILED: {len(errors)} inconsistencies ===')
        return 1
    else:
        print('=== PASSED: all sources consistent ===')
        return 0


if __name__ == '__main__':
    sys.exit(main())
