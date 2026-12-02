#!/usr/bin/env python3
"""
check-cascade-migration.py — verify no repo uses crude repository_dispatch cascade.

Scans .github/workflows/ for patterns indicating the old cascade:
  - gh api repos/.../dispatches
  - event_type=upstream-published

Exit 0 if clean, exit 1 if crude cascade patterns found.

Usage:
  python3 scripts/check-cascade-migration.py --repo-root /path/to/repo
"""

import argparse
import os
import re
import sys


PATTERNS = [
    re.compile(r'gh\s+api\s+repos/[^\s]+/dispatches'),
    re.compile(r'event_type[=:]\s*upstream-published'),
    re.compile(r'repository_dispatch.*upstream-published'),
]


def check_repo(repo_root):
    workflows_dir = os.path.join(repo_root, '.github', 'workflows')
    if not os.path.isdir(workflows_dir):
        return []

    findings = []
    for fname in os.listdir(workflows_dir):
        if not fname.endswith(('.yml', '.yaml')):
            continue
        fpath = os.path.join(workflows_dir, fname)
        with open(fpath) as f:
            content = f.read()

        for i, line in enumerate(content.splitlines(), 1):
            for pattern in PATTERNS:
                if pattern.search(line):
                    findings.append(f'{fname}:{i}: {line.strip()}')

    return findings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo-root', required=True, help='Repo root directory')
    args = parser.parse_args()

    findings = check_repo(args.repo_root)

    if findings:
        print(f'Crude cascade patterns found in {args.repo_root}:')
        for f in findings:
            print(f'  {f}')
        sys.exit(1)
    else:
        print(f'No crude cascade patterns found in {args.repo_root}')
        sys.exit(0)


if __name__ == '__main__':
    main()
