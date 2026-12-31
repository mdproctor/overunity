#!/usr/bin/env python3
"""
check-pipeline-consistency.py — validate that pipeline.yaml and the
workflow definition agree on repos, levels, and resume options.
Also validates pipeline structure for common UX pitfalls that cause
cryptic build failures.

Exit 0 if consistent, exit 1 with specific diffs or errors if not.

Usage:
  python3 scripts/check-pipeline-consistency.py
  python3 scripts/check-pipeline-consistency.py --pipeline path/to/pipeline.yaml
  python3 scripts/check-pipeline-consistency.py --config path/to/overunity.yaml
  python3 scripts/check-pipeline-consistency.py --fail-on-error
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
            if isinstance(stack, dict):
                level_repos.update(stack.get('repos', []))
            else:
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
            'provider': level.get('provider'),
            'depends_on': level.get('depends-on', []),
            'artifact_install': level.get('artifact-install', []),
            'build_cmd': level.get('build-cmd', {}),
            'mode': level.get('mode', ''),
            'os-matrix': level.get('os-matrix'),
            'java-matrix': level.get('java-matrix'),
            'run-when': level.get('run-when'),
            'matrix-when': level.get('matrix-when'),
            'extra_stacks': level.get('extra-stacks', []),
            'slice_excludes': level.get('slice-excludes', []),
        })

        if level.get('resume'):
            resume_levels.add(level_id)

    return repos, levels, resume_levels


def parse_overunity_yaml(config_path):
    try:
        import yaml
    except ImportError:
        return {}
    if not os.path.isfile(config_path):
        return {}
    with open(config_path) as f:
        return yaml.safe_load(f) or {}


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

    current_level = None
    current_repos = []

    for line in content.split('\n'):
        name_match = re.match(r'\s+name:\s*"(L\d+):.*"', line)
        if name_match:
            if current_level and current_repos:
                matrices[current_level] = set(current_repos)
            current_level = name_match.group(1)
            current_repos = []
            continue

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

            for_match = re.search(r'for repo in (.+?);', line)
            if for_match and 'matrix' not in for_match.group(1) and 'REPOS' not in for_match.group(1):
                for r in for_match.group(1).strip().split():
                    if r not in ('${{', '}}') and not r.startswith('$'):
                        current_repos.append(r)

            init_match = re.search(r'git submodule update --init.*parent platform (.+)', line)
            if init_match and 'matrix' not in init_match.group(1):
                for r in init_match.group(1).strip().split():
                    if r not in current_repos and not r.startswith('$'):
                        current_repos.append(r)

    if current_level and current_repos:
        matrices[current_level] = set(current_repos)

    return matrices


MAVEN_GRADLE = {'maven', 'gradle'}
NON_JVM = {'pnpm', 'npm', 'rust', 'dotnet', 'custom'}


def check_new_validations(levels, overunity_config, errors, warnings, infos, repo_root):
    """New UX-critical validations added to catch common pitfalls early."""
    global_provider = overunity_config.get('build', {}).get('provider', 'maven')
    artifact_group = overunity_config.get('build', {}).get('artifact-group', '')

    # Build a map of level_id -> level for dependency lookups
    level_map = {lv['id']: lv for lv in levels}

    for level in levels:
        level_id = level['id']
        effective_provider = level.get('provider') or global_provider
        has_repos = bool(level['repos'])

        # --- Check 1: L0 as user level ---
        if level_id == 'L0' and has_repos:
            errors.append(
                f"Level L0 is used as a user build level (has repos/stacks).\n"
                f"  In overunity, L0 is reserved for base modules built by the prepare job.\n"
                f"  User pipeline levels must start from L1.\n"
                f"  Fix: rename L0→L1, L1→L2, etc. in pipeline.yaml"
            )

        # --- Check 2: slices without artifact-group ---
        if level.get('slices') and effective_provider in MAVEN_GRADLE and not artifact_group:
            slice_count = level['slices']
            warnings.append(
                f"Level {level_id} has 'slices: {slice_count}' but overunity.yaml has no 'artifact-group'.\n"
                f"  Slice dependency analysis will treat all modules as independent.\n"
                f"  Fix: add to overunity.yaml:  build.artifact-group: org/myorg  (use / not .)"
            )

        # --- Check 3: cross-provider dependency without artifact-install ---
        if effective_provider in NON_JVM and level['depends_on']:
            for dep_id in level['depends_on']:
                dep = level_map.get(dep_id)
                if dep is None:
                    continue
                dep_provider = dep.get('provider') or global_provider
                if dep_provider in MAVEN_GRADLE and not level['artifact_install']:
                    warnings.append(
                        f"Level {level_id} (provider: {effective_provider}) depends on {dep_id} "
                        f"(provider: {dep_provider}) but has no 'artifact-install'.\n"
                        f"  Maven artifacts from {dep_id} land in ~/.m2/repository, but {effective_provider} "
                        f"packages that wrap Maven artifacts may not find them there.\n"
                        f"  Consider adding 'artifact-install' to {level_id} to copy artifacts to the right path.\n"
                        f"  Example:\n"
                        f"    artifact-install:\n"
                        f"      - filter: \"{artifact_group or 'org/myorg'}\"\n"
                        f"        target: \"my-pnpm-repo/path/to/local-m2\""
                    )

        # --- Check 4: pnpm repo without build-cmd and no standard entry point ---
        if effective_provider in ('pnpm', 'npm') and has_repos:
            build_cmd_overrides = level.get('build_cmd', {})
            for repo in level['repos']:
                if repo in build_cmd_overrides:
                    continue  # has explicit build-cmd, fine
                repo_dir = os.path.join(repo_root, repo)
                if not os.path.isdir(repo_dir):
                    continue  # not checked out locally, skip
                pkg_json = os.path.join(repo_dir, 'package.json')
                turbo_json = os.path.join(repo_dir, 'turbo.json')
                has_build_script = False
                if os.path.isfile(pkg_json):
                    try:
                        import json
                        pkg = json.load(open(pkg_json))
                        has_build_script = 'build' in pkg.get('scripts', {}) or 'build:prod' in pkg.get('scripts', {})
                    except Exception:
                        pass
                has_turbo = os.path.isfile(turbo_json)
                if not has_build_script and not has_turbo:
                    warnings.append(
                        f"Level {level_id} repo '{repo}' has no root 'build' or 'build:prod' script "
                        f"and no turbo.json.\n"
                        f"  pnpm provider will fall back to 'pnpm run --recursive build:prod'.\n"
                        f"  If this repo uses a custom build process, add a build-cmd override:\n"
                        f"    build-cmd:\n"
                        f"      {repo}: \"bash scripts/build-{repo}.sh\""
                    )

    # --- Check 5: missing artifact-group for maven provider globally ---
    if global_provider in MAVEN_GRADLE and not artifact_group:
        any_sliced = any(lv.get('slices') for lv in levels)
        if any_sliced:
            pass  # already flagged per-level above
        else:
            infos.append(
                f"overunity.yaml has no 'artifact-group' (provider: {global_provider}).\n"
                f"  Artifact collection uses prefix matching which may miss some artifacts.\n"
                f"  Recommended: add  build.artifact-group: org/myorg  to overunity.yaml"
            )

    # --- Check 6: slices: on L0 is invalid ---
    for level in levels:
        if level.get('slices') and level['id'] == 'L0':
            errors.append(
                f"Level L0 has 'slices: {level['slices']}' — slices on L0 is invalid.\n"
                f"  L0 is the global base level built by prepare. Use slices on L1 or later.\n"
                f"  Fix: remove 'slices' from L0, or use a different level ID."
            )

    # --- Check 7: resume: true with slices: is incompatible ---
    for level in levels:
        if level.get('slices') and level.get('resume'):
            errors.append(
                f"Level {level['id']} has both 'slices: {level['slices']}' and 'resume: true' — incompatible.\n"
                f"  When resume_from={level['id']}, prepare is skipped and the slice-plan artifact may be gone.\n"
                f"  Fix: remove 'resume: true' from {level['id']} or remove 'slices'."
            )

    # --- Check 8: at most one sliced level per pipeline (V1 constraint) ---
    sliced_level_ids = [lv['id'] for lv in levels if lv.get('slices')]
    if len(sliced_level_ids) > 1:
        errors.append(
            f"Multiple sliced levels: {', '.join(sliced_level_ids)} — only one is supported in V1.\n"
            f"  Prepare builds the intra-level base for the sliced level; multiple sliced levels\n"
            f"  would require sequencing multiple base builds and artifact naming disambiguation.\n"
            f"  Fix: remove 'slices' from all but one level."
        )

    # --- Check 9: build-cmd with mvn but no -T flag (sequential Maven = slow) ---
    for level in levels:
        for repo, cmd in (level.get('build_cmd', {}) or {}).items():
            if 'mvn' in cmd and '-T' not in cmd and 'help:evaluate' not in cmd:
                warnings.append(
                    f"Level {level['id']} build-cmd for '{repo}' runs mvn without -T (sequential build).\n"
                    f"  Sequential Maven on a large reactor is 2-4x slower than parallel.\n"
                    f"  Add -T 1C to use one thread per CPU core:\n"
                    f"    build-cmd:\n"
                    f"      {repo}: mvn ... -T 1C ... install\n"
                    f"  Safe when all required JARs from previous levels are in ~/.m2."
                )

    # --- Check 10: extra-warm-commands with mvn -f submodule without submodule init ---
    extra_warm = overunity_config.get('build', {}).get('extra-warm-commands', [])
    for cmd in extra_warm:
        # Check for mvn -f pointing at a path with a directory separator (submodule pattern)
        if 'mvn' in cmd and '-f ' in cmd:
            import re
            m = re.search(r'-f\s+(\S+/pom\.xml)', cmd)
            if m:
                pom_path = m.group(1)
                parts = pom_path.split('/')
                if len(parts) > 1:  # submodule path like incubator-kie/pom.xml
                    submodule = parts[0]
                    if 'submodule' not in cmd and 'git' not in cmd.split('&&')[0]:
                        warnings.append(
                            f"extra-warm-commands runs 'mvn -f {pom_path}' without initializing "
                            f"the '{submodule}' submodule first.\n"
                            f"  The warm-cache job may not have '{submodule}' checked out at this stage,\n"
                            f"  causing the mvn command to silently fail (eval '...' || true).\n"
                            f"  Fix: prefix with submodule init:\n"
                            f"    - \"git submodule update --init {submodule} 2>&1 | tail -1 && mvn ...\""
                        )

    # --- Check 11: base-modules paths without repo prefix in multi-repo setup ---
    base_modules = overunity_config.get('build', {}).get('base-modules', [])
    all_repos = set()
    for lv in levels:
        all_repos.update(lv.get('repos', []))
    if len(all_repos) > 1 and base_modules:
        for mod in base_modules:
            # If mod doesn't start with any known repo name, it's a bare path
            has_repo_prefix = any(mod.startswith(repo + '/') for repo in all_repos)
            if not has_repo_prefix and '/' in mod:
                # It's a subpath but without a repo prefix — likely from wrong directory
                first_segment = mod.split('/')[0]
                warnings.append(
                    f"base-modules entry '{mod}' doesn't start with a known repo name.\n"
                    f"  Known repos: {sorted(all_repos)}\n"
                    f"  provider_install_base runs from the main repo root; paths without a repo\n"
                    f"  prefix won't resolve when Maven source is in a submodule.\n"
                    f"  Fix: prefix with the repo containing this module, e.g.:\n"
                    f"    - <repo-name>/{mod}"
                )

    # --- Check 12: build-cmd + slices without slice-excludes or env var handling ---
    for level in levels:
        level_id = level['id']
        n_slices = level.get('slices') or 0
        build_cmd_overrides = level.get('build_cmd', {}) or {}
        if n_slices > 0 and build_cmd_overrides:
            has_excludes = bool(level.get('slice_excludes'))
            for repo, cmd in build_cmd_overrides.items():
                script_path = None
                if repo_root and 'bash ' in cmd:
                    script_file = cmd.split('bash ')[-1].strip().split()[0]
                    script_path = os.path.join(repo_root, repo, script_file)
                    if not os.path.isfile(script_path):
                        script_path = os.path.join(repo_root, script_file)
                if script_path and os.path.isfile(script_path):
                    try:
                        with open(script_path) as sf:
                            script_content = sf.read()
                        if 'OVERUNITY_SLICE_MODE' not in script_content and '--filter' not in script_content:
                            warnings.append(
                                f"Level {level_id} build-cmd for '{repo}' has slices: {n_slices} "
                                f"but the script doesn't reference OVERUNITY_SLICE_MODE or --filter.\n"
                                f"  Slice filtering may not be working — all slices may build everything.\n"
                                f"  Fix: in '{script_file}', check OVERUNITY_SLICE_MODE and use "
                                f"OVERUNITY_SLICE_FILTERS to narrow the build scope.\n"
                                f"  Or use slice-excludes: in pipeline.yaml for packages needing special handling."
                            )
                    except Exception:
                        pass

    # --- Check 13: slices > 26 exhausts single-letter labels (a–z) ---
    for level in levels:
        n = level.get('slices') or 0
        if n > 26:
            errors.append(
                f"Level {level['id']} has 'slices: {n}' — maximum supported is 26 (labels a–z).\n"
                f"  generate-slices.py uses SLICE_LABELS = 'abcdefghijklmnopqrstuvwxyz'; "
                f"index >= 26 raises IndexError.\n"
                f"  Fix: set slices to 26 or fewer."
            )

    # --- Check 14: os-matrix/java-matrix on non-test levels ---
    for level in levels:
        level_id = level['id']
        is_test = level.get('mode', '') == 'test'
        for field in ('os-matrix', 'java-matrix'):
            if level.get(field) is not None and not is_test:
                warnings.append(
                    f"Level {level_id}: '{field}' is ignored on non-test levels. "
                    f"Add 'mode: test' to enable matrix expansion."
                )
        for field in ('run-when', 'matrix-when'):
            val = level.get(field)
            if val is not None and not isinstance(val, list):
                warnings.append(
                    f"Level {level_id}: '{field}' must be a list of strings, "
                    f"got {type(val).__name__}."
                )


    # --- Check 15: pnpm/npm slices with build-cmd should consider slice-excludes ---
    for level in levels:
        level_id = level['id']
        n_slices = level.get('slices') or 0
        effective_provider = level.get('provider') or global_provider
        build_cmd_overrides = level.get('build_cmd', {}) or {}
        has_excludes = bool(level.get('slice_excludes'))
        if n_slices > 0 and effective_provider in ('pnpm', 'npm') and build_cmd_overrides and not has_excludes:
            infos.append(
                f"Level {level_id} uses pnpm slices with build-cmd but no slice-excludes.\n"
                f"  If any packages need manual pre-build (self-referential imports, isolated\n"
                f"  mode issues), add them to slice-excludes: in pipeline.yaml so overunity\n"
                f"  excludes them from the filtered build automatically."
            )

    # --- Check 16: augment/assemble stacks running full reactor unnecessarily ---
    for level in levels:
        level_id = level['id']
        for stack in level.get('extra_stacks', []):
            if not isinstance(stack, dict):
                continue
            stack_name = stack.get('name', '')
            stack_build_cmd = stack.get('build-cmd', {})
            stack_provider = stack.get('provider') or level.get('provider') or global_provider
            if stack_provider not in MAVEN_GRADLE:
                continue
            for repo, cmd in (stack_build_cmd or {}).items():
                if 'mvn' in cmd and '-pl' not in cmd:
                    maven_deps = [d for d in level.get('depends_on', [])
                                  if d in level_map and (level_map[d].get('provider') or global_provider) in MAVEN_GRADLE]
                    if maven_deps:
                        warnings.append(
                            f"Level {level_id} stack '{stack_name}' runs full Maven reactor "
                            f"but depends on {', '.join(maven_deps)} which already compiled everything.\n"
                            f"  Consider scoping with -pl to target only modules that need augmentation\n"
                            f"  or assembly (~10m savings for large projects)."
                        )

    # --- Check 17: non-Maven provider with artifact-install should reference valid paths ---
    for level in levels:
        level_id = level['id']
        effective_provider = level.get('provider') or global_provider
        if effective_provider in NON_JVM and level.get('artifact_install'):
            for target in level['artifact_install']:
                if isinstance(target, dict):
                    t_filter = target.get('filter', '')
                    t_target = target.get('target', '')
                    if t_filter and '/' not in t_filter:
                        warnings.append(
                            f"Level {level_id} artifact-install filter '{t_filter}' has no path separator.\n"
                            f"  Maven artifact-install filters use path form (e.g. 'org/mygroup'), not dot form.\n"
                            f"  Fix: change to path form matching the ~/.m2/repository directory structure."
                        )

    # --- Check 18: snapshot-artifact not configured for single-pipeline ---
    snapshot_configured = 'snapshot-artifact' in overunity_config.get('build', {})
    total_stacks = sum(1 + len(lv.get('extra_stacks', [])) for lv in levels if lv.get('repos'))
    is_single_pipeline = total_stacks <= 10
    if not snapshot_configured and is_single_pipeline:
        infos.append(
            f"Single-pipeline detected ({total_stacks} stacks). Consider adding\n"
            f"  build.snapshot-artifact: false to overunity.yaml to skip the ~5m\n"
            f"  duplicate upload in Finalize. The warm cache (actions/cache) already\n"
            f"  persists artifacts for future runs."
        )


def main():
    parser = argparse.ArgumentParser(description='Check pipeline consistency and validate structure')
    parser.add_argument('--pipeline', type=str, default=None,
                        help='Path to pipeline.yaml')
    parser.add_argument('--workflow', type=str, default=None,
                        help='Path to reactor.yml')
    parser.add_argument('--config', type=str, default=None,
                        help='Path to overunity.yaml')
    parser.add_argument('--fix-hint', action='store_true',
                        help='Suggest fixes for inconsistencies')
    parser.add_argument('--fail-on-error', action='store_true',
                        help='Exit 1 if there are ERROR-level findings (not just warnings)')
    args = parser.parse_args()

    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(script_dir)

    pipeline_path = args.pipeline or os.path.join(repo_root, 'pipeline.yaml')
    if not os.path.exists(pipeline_path):
        pipeline_path = os.path.join(repo_root, 'docs', 'pipeline.yaml')
    if not os.path.exists(pipeline_path):
        print(f'::notice::No pipeline.yaml found — skipping pipeline consistency check')
        return 0

    workflow_path = args.workflow or os.path.join(repo_root, '.github', 'workflows', 'reactor.yml')
    config_path = args.config or os.path.join(repo_root, 'overunity.yaml')

    errors = []
    warnings = []
    infos = []

    print('=== Pipeline consistency check ===\n')

    pipeline_repos, levels, resume_levels = parse_pipeline_yaml(pipeline_path)
    overunity_config = parse_overunity_yaml(config_path)
    print(f'  pipeline.yaml: {len(pipeline_repos)} repos across {len(levels)} levels')
    if overunity_config:
        provider = overunity_config.get('build', {}).get('provider', 'maven')
        ag = overunity_config.get('build', {}).get('artifact-group', '(not set)')
        print(f'  overunity.yaml: provider={provider} artifact-group={ag}')

    if os.path.isfile(workflow_path):
        workflow_resume = parse_workflow_resume_levels(workflow_path)
        workflow_matrices = parse_workflow_matrices(workflow_path)
        print(f'  reactor.yml: {len(workflow_matrices)} level matrices')
    else:
        workflow_resume = set()
        workflow_matrices = {}

    print()

    # New structural validations (UX-critical)
    check_new_validations(levels, overunity_config, errors, warnings, infos, repo_root)

    # Cross-validate resume levels
    if workflow_resume and resume_levels != workflow_resume:
        only_pipeline = resume_levels - workflow_resume
        only_workflow = workflow_resume - resume_levels
        if only_pipeline:
            errors.append(f'Resume levels in pipeline.yaml but not reactor.yml: {sorted(only_pipeline)}')
        if only_workflow:
            errors.append(f'Resume levels in reactor.yml but not pipeline.yaml: {sorted(only_workflow)}')

    # Pipeline stacks vs workflow matrices
    for level in levels:
        level_id = level['id']
        if level.get('slices'):
            continue

        pipeline_level_repos = set()
        for stack in level['stacks']:
            if isinstance(stack, dict):
                pipeline_level_repos.update(stack.get('repos', []))
            else:
                pipeline_level_repos.update(stack)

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

    # Report
    print()
    if infos:
        print(f'INFO ({len(infos)}):')
        for i in infos:
            for line in i.split('\n'):
                print(f'  ℹ {line}')
        print()

    if warnings:
        print(f'WARNINGS ({len(warnings)}):')
        for w in warnings:
            lines = w.split('\n')
            print(f'  ⚠ {lines[0]}')
            for line in lines[1:]:
                print(f'    {line}')
        print()

    if errors:
        print(f'ERRORS ({len(errors)}):')
        for e in errors:
            lines = e.split('\n')
            print(f'  ✗ {lines[0]}')
            for line in lines[1:]:
                print(f'    {line}')
        print(f'\n=== FAILED: {len(errors)} error(s) found ===')
        if args.fail_on_error:
            return 1
        return 0
    else:
        if warnings or infos:
            print('=== PASSED with warnings — review above ===')
        else:
            print('=== PASSED: pipeline is consistent ===')
        return 0


if __name__ == '__main__':
    sys.exit(main())
