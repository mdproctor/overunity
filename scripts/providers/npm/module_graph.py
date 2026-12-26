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
            # pnpm uses "workspace:" protocol; yarn/npm workspaces use "*" or version.
            # Check workspace protocol first (most reliable), then fall back to "*"
            # which yarn workspaces use for local packages.
            is_ws_dep = isinstance(ver, str) and (
                ver.startswith('workspace:') or ver == '*'
            )
            if is_ws_dep:
                ws_deps.append(name_to_rel[name])
        print(f'{pkg_rel}\t{",".join(ws_deps)}')
    except Exception:
        pass
