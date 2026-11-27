"""
heal_resume.py — classify build errors and find the optimal resume level.

Maps errors to their source repo via package naming conventions, then
finds that repo's level in pipeline.yaml. The auto-retry resumes from
the source level, not the failed level.

The package→repo mapping is derived from the artifact group and pipeline
repos, or supplied explicitly via OVERUNITY_PACKAGE_MAP env var.
"""

import os
import re


def build_package_map(artifact_group, pipeline):
    """Build package prefix → repo name mapping from config.

    For artifact group 'io/casehub' and repos ['engine', 'work', ...],
    generates: [('io.casehub.engine.', 'engine'), ('io.casehub.work.', 'work'), ...]
    """
    # Check env override first
    env_map = os.environ.get('OVERUNITY_PACKAGE_MAP', '')
    if env_map:
        result = []
        for entry in env_map.split(','):
            if ':' in entry:
                prefix, repo = entry.split(':', 1)
                result.append((prefix.strip(), repo.strip()))
        return result

    if not artifact_group:
        return []

    group_prefix = artifact_group.replace('/', '.') + '.'

    # Collect all repos from pipeline
    repos = set()
    for level in pipeline.get('levels', []):
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                repos.update(stack.get('repos', []))
            elif isinstance(stack, list):
                repos.update(stack)
            elif isinstance(stack, str):
                repos.add(stack)

    return [(f'{group_prefix}{repo}.', repo) for repo in sorted(repos)]


def classify_error(error_text):
    """Classify a build error into a category."""
    if 'ClassNotFoundException' in error_text:
        match = re.search(r'ClassNotFoundException:\s*(\S+)', error_text)
        return {
            'type': 'upstream_artifact',
            'class': match.group(1) if match else None,
        }
    if '429' in error_text or 'Too Many Requests' in error_text:
        return {'type': 'infrastructure'}
    if 'invalid CEN header' in error_text or 'corrupt' in error_text.lower():
        return {'type': 'infrastructure'}
    if 'cannot find symbol' in error_text or 'does not exist' in error_text:
        return {'type': 'code_error'}
    return {'type': 'unknown'}


def map_class_to_repo(class_name, package_map):
    """Map a fully-qualified class name to a repo name."""
    for prefix, repo in package_map:
        if class_name.startswith(prefix):
            return repo
    return None


def find_repo_level(repo_name, pipeline):
    """Find which level a repo belongs to in the pipeline."""
    for level in pipeline.get('levels', []):
        names_map = level.get('names', {})
        for stack in level.get('stacks', []):
            if isinstance(stack, dict):
                repos = stack.get('repos', [])
                if repo_name in repos:
                    return level['id']
            elif isinstance(stack, list):
                for entry in stack:
                    if entry == repo_name or names_map.get(entry) == repo_name:
                        return level['id']
            elif isinstance(stack, str):
                if stack == repo_name:
                    return level['id']
    return None


def find_heal_level(error_text, failed_level, pipeline, artifact_group=None, package_map=None):
    """Find the optimal resume level for a build error.

    Returns the level to resume from:
    - upstream_artifact: resume from the source repo's level
    - infrastructure: resume from the failed level (retry in place)
    - code_error: resume from the failed level
    - unknown: resume from the failed level
    """
    if package_map is None:
        artifact_group = artifact_group or os.environ.get('OVERUNITY_ARTIFACT_GROUP', '')
        package_map = build_package_map(artifact_group, pipeline)

    classified = classify_error(error_text)

    if classified['type'] == 'upstream_artifact' and classified.get('class'):
        repo = map_class_to_repo(classified['class'], package_map)
        if repo:
            source_level = find_repo_level(repo, pipeline)
            if source_level:
                return source_level

    return failed_level
