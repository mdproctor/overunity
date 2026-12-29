#!/usr/bin/env python3
"""
Read perf-baseline.yaml and output per-level accepted minutes.

Usage (single level):
  python3 read-perf-baseline.py --config perf-baseline.yaml --level L1
  → prints integer minutes (0 if absent/disabled)

Usage (all levels, JSON):
  python3 read-perf-baseline.py --config perf-baseline.yaml --all
  → prints JSON object {"L0": 20, "L1": 40, ...}
"""

import argparse
import json
import sys

try:
    import yaml
except ImportError:
    # pyyaml unavailable — output safe defaults
    if "--all" in sys.argv:
        print("{}")
    else:
        print("0")
    sys.exit(0)


def load_baseline(path: str) -> dict:
    try:
        with open(path) as f:
            data = yaml.safe_load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, Exception):
        return {}


def get_accepted_minutes(baseline: dict, level: str) -> int:
    entry = baseline.get(level)
    if entry is None:
        return 0
    if isinstance(entry, (int, float)):
        return int(entry)
    if isinstance(entry, dict):
        return int(entry.get("accepted", 0))
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default="perf-baseline.yaml")
    p.add_argument("--level", default=None)
    p.add_argument("--all", action="store_true", dest="all_levels")
    args = p.parse_args()

    baseline = load_baseline(args.config)

    if args.all_levels:
        result = {k: get_accepted_minutes(baseline, k) for k in baseline}
        print(json.dumps(result))
    elif args.level:
        print(get_accepted_minutes(baseline, args.level))
    else:
        p.error("either --level or --all required")


if __name__ == "__main__":
    main()
