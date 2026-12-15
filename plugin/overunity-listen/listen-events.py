#!/usr/bin/env python3
"""
listen-events.py — async CI event listener for LLM sessions.

Blocks until a matching build event fires, then exits with the event as JSON.
Run with run_in_background: true — task notification fires when it exits.

Usage:
    python3 scripts/listen-events.py "build.success,build.failure"
    python3 scripts/listen-events.py "phase.failure:connectors"
    python3 scripts/listen-events.py "build.*" --poll=5 --timeout=3600

Options:
    --poll=N      Seconds between requests (default: 5, min: 2)
    --timeout=N   Max wait in seconds (default: 7200)
    --url=URL     Worker URL (default: $CI_DASHBOARD_URL)
    --topology=T  Topology id (default: derived from $CI_DASHBOARD_URL)
    --run-id=N    Only match events for a specific run (optional)
    --format=F    Output format: json (default) or text

Exit codes:
    0  Matching event found — matching events printed to stdout as JSON
    1  Timeout before any matching event
    2  Configuration error (no URL, bad filter)

Why async Python and not watch-events.sh:
    - 5s tight poll (bash script defaults to 30s to keep shell overhead low)
    - Proper async I/O: no busy-wait, no sleep blocking other work
    - Ready to switch to true SSE (server push) when Worker supports it —
      just replace _poll_once with an async SSE reader, same exit semantics
    - Type-safe filter matching, better error messages
"""

import asyncio
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Optional

# ── Args ─────────────────────────────────────────────────────────────────────

def _usage():
    print(__doc__, file=sys.stderr)
    sys.exit(2)

FILTER = sys.argv[1] if len(sys.argv) > 1 else None
if not FILTER or FILTER.startswith('--'):
    _usage()

POLL    = 5
TIMEOUT = 7200
FORMAT  = 'json'
RUN_ID  : Optional[int] = None
URL     = os.environ.get('CI_DASHBOARD_URL', '').rstrip('/')
TOPOLOGY: Optional[str] = None

for arg in sys.argv[2:]:
    if arg.startswith('--poll='):     POLL    = max(2, int(arg[7:]))
    elif arg.startswith('--timeout='): TIMEOUT = int(arg[10:])
    elif arg.startswith('--url='):     URL     = arg[6:].rstrip('/')
    elif arg.startswith('--topology='): TOPOLOGY = arg[11:]
    elif arg.startswith('--run-id='): RUN_ID  = int(arg[9:])
    elif arg.startswith('--format='): FORMAT  = arg[9:]

if not URL:
    print('error: CI_DASHBOARD_URL not set and --url not provided', file=sys.stderr)
    sys.exit(2)

# Derive topology from URL path: .../t/casehub-all → casehub-all
if not TOPOLOGY:
    m = re.search(r'/t/([^/]+)$', URL)
    if m:
        TOPOLOGY = m.group(1)
        URL = URL[:-(len(TOPOLOGY) + 3)]  # strip /t/TOPO from base URL

EVENTS_URL = f'{URL}/t/{TOPOLOGY}/events' if TOPOLOGY else f'{URL}/events'

# ── Filter matching ───────────────────────────────────────────────────────────

def _matches_filter(event: dict, filter_str: str) -> bool:
    """Glob-style filter matching. Comma = OR. Colon = phase targeting."""
    event_key = event.get('type', '')
    phase     = event.get('phase', '')
    if phase:
        event_key_with_phase = f'{event_key}:{phase}'
    else:
        event_key_with_phase = event_key

    for pattern in filter_str.split(','):
        p = pattern.strip()
        # Build regex: replace '.' with literal dot, '*' with '.*'
        regex = '^' + p.replace('.', r'\.').replace('*', '.*') + '$'
        if re.match(regex, event_key) or re.match(regex, event_key_with_phase):
            return True
    return False

def _matches_run(event: dict) -> bool:
    if RUN_ID is None:
        return True
    ev_run = event.get('run_id') or event.get('cicd.pipeline.run.id')
    if ev_run is None:
        return True
    return int(ev_run) == RUN_ID

# ── HTTP (stdlib only, no extra deps) ────────────────────────────────────────

async def _poll_once(since_ms: int) -> list[dict]:
    """
    Fetch events from the Worker. Returns matching events since since_ms.

    This is the poll implementation. When the Worker adds SSE support
    (GET /events/stream returning text/event-stream), replace this with
    an async SSE reader — the calling loop stays identical.
    """
    loop  = asyncio.get_event_loop()
    url   = f'{EVENTS_URL}?since={since_ms}&filter={urllib.parse.quote(FILTER)}'
    try:
        def _fetch():
            req = urllib.request.Request(url, headers={'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read())
        events = await loop.run_in_executor(None, _fetch)
        if not isinstance(events, list):
            return []
        return [e for e in events if _matches_filter(e, FILTER) and _matches_run(e)]
    except (urllib.error.URLError, json.JSONDecodeError, OSError):
        return []

# ── Main loop ─────────────────────────────────────────────────────────────────

async def main() -> int:
    since_ms = int(time.time() * 1000)
    deadline = time.time() + TIMEOUT

    topo_label = f' [{TOPOLOGY}]' if TOPOLOGY else ''
    run_label  = f' run={RUN_ID}' if RUN_ID else ''
    print(
        f'listening: filter={FILTER}{run_label}{topo_label} '
        f'poll={POLL}s timeout={TIMEOUT}s',
        file=sys.stderr,
    )

    while time.time() < deadline:
        events = await _poll_once(since_ms)
        if events:
            if FORMAT == 'json':
                print(json.dumps(events, indent=2))
            else:
                for ev in events:
                    t  = ev.get('type', '?')
                    ph = ev.get('phase', '')
                    ri = ev.get('run_id', '')
                    ts = ev.get('ts', '')
                    print(f'{t}{(":" + ph) if ph else ""} run={ri} ts={ts}')
            return 0  # found — LLM task-notification fires here

        # Update since_ms to avoid re-processing the same window
        since_ms = int(time.time() * 1000)
        await asyncio.sleep(POLL)

    print(f'timeout: no matching event in {TIMEOUT}s', file=sys.stderr)
    return 1

# urllib.parse needed for URL encoding
import urllib.parse

if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
