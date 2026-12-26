#!/usr/bin/env python3
"""Discover all pnpm/npm workspace packages in a repo directory.

Reads pnpm-workspace.yaml (pnpm) or package.json workspaces field (npm/yarn).
Outputs one package directory path per line, relative to the repo root.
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

for pattern in patterns:
    for pkg_dir in sorted(glob.glob(os.path.join(repo, pattern))):
        if os.path.isfile(os.path.join(pkg_dir, 'package.json')):
            print(os.path.relpath(pkg_dir, repo))
