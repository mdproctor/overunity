#!/usr/bin/env python3
"""Assemble phase-batch payload for base module install step.

Usage: python3 batch-base-phases.py STATUS STARTED ENDED MODULE [MODULE ...]
"""
import json
import sys
from datetime import datetime, timezone

status, started, ended = sys.argv[1], sys.argv[2], sys.argv[3]
modules = sys.argv[4:]
dur = None
if started and ended:
    s = datetime.fromisoformat(started.replace("Z", "+00:00"))
    e = datetime.fromisoformat(ended.replace("Z", "+00:00"))
    dur = int((e - s).total_seconds())
batch = []
for m in modules:
    entry = {"name": m, "status": status}
    if started:
        entry["started"] = started
    if ended:
        entry["ended"] = ended
    if dur is not None:
        entry["duration_s"] = dur
    batch.append(entry)
print(json.dumps(batch))
