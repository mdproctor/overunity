#!/usr/bin/env python3
"""Build the intra-workspace dependency graph for npm/pnpm packages.

Reads each package.json and finds workspace: dependencies (pnpm) or
packages that resolve to other workspace packages (npm/yarn).
Outputs lines in the format: package_dir<TAB>dep_dir1,dep_dir2,...
where paths are relative to the repo root.
"""
import sys, json, glob, os

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

repo = sys.argv[1] if len(sys.argv) > 1 else '.'
patterns = []

ws_file = os.path.join(repo, 'pnpm-workspace.yaml')
if HAS_YAML and os.path.isfile(ws_file):
    with open(ws_file) as f:
        ws = yaml.safe_load(f) or {}
    patterns = ws.get('packages', [])
else:
    pkg_file = os.path.join(repo, 'package.json')
    if os.path.isfile(pkg_file):
        with open(pkg_file) as f:
            pkg = json.load(f)
        workspaces = pkg.get('workspaces', [])
        patterns = workspaces.get('packages', workspaces) if isinstance(workspaces, dict) else workspaces

pkg_dirs = []
for pattern in patterns:
    for pkg_dir in sorted(glob.glob(os.path.join(repo, pattern))):
        if os.path.isfile(os.path.join(pkg_dir, 'package.json')):
            pkg_dirs.append(pkg_dir)

# name → relative dir
name_to_rel = {}
for pkg_dir in pkg_dirs:
    try:
        with open(os.path.join(pkg_dir, 'package.json')) as f:
            pkg = json.load(f)
        name = pkg.get('name', '')
        if name:
            name_to_rel[name] = os.path.relpath(pkg_dir, repo)
    except Exception:
        pass

workspace_names = set(name_to_rel)

# Build name → version map so we can detect workspace deps declared as bare
# version numbers (e.g. "0.0.0") instead of "workspace:*". This is common in
# monorepos where all packages share the same version — the version string is
# a valid proxy for a workspace dep when it matches the target's actual version.
name_to_version = {}
for pkg_dir in pkg_dirs:
    try:
        with open(os.path.join(pkg_dir, 'package.json')) as f:
            pkg = json.load(f)
        name = pkg.get('name', '')
        version = pkg.get('version', '')
        if name and version:
            name_to_version[name] = version
    except Exception:
        pass

for pkg_dir in pkg_dirs:
    try:
        with open(os.path.join(pkg_dir, 'package.json')) as f:
            pkg = json.load(f)
        pkg_rel = os.path.relpath(pkg_dir, repo)
        all_deps = {}
        all_deps.update(pkg.get('dependencies', {}))
        all_deps.update(pkg.get('devDependencies', {}))
        all_deps.update(pkg.get('peerDependencies', {}))
        ws_deps = []
        for name, ver in all_deps.items():
            if name not in workspace_names:
                continue
            # Three forms of workspace dep:
            # 1. "workspace:*" / "workspace:^1.0.0" — pnpm explicit protocol
            # 2. "*" — yarn workspaces shorthand
            # 3. Bare version matching the target's version (e.g. "0.0.0") —
            #    common in monorepos where all packages share the same version.
            #    Without this check, same-version deps are silently missed and
            #    the dependency graph is too sparse to detect base modules.
            is_ws_dep = isinstance(ver, str) and (
                ver.startswith('workspace:') or
                ver == '*' or
                (name in name_to_version and ver == name_to_version[name])
            )
            if is_ws_dep:
                ws_deps.append(name_to_rel[name])
        print(f'{pkg_rel}\t{",".join(ws_deps)}')
    except Exception:
        pass
