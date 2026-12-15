---
name: overunity-listen
description: >
  Wait for a CI build event from an overunity pipeline. Use when the user
  asks to monitor a build, wait for it to finish, or be notified when a
  specific phase fails. Fires a task notification when the event arrives —
  zero tokens consumed while waiting. Invoke as /overunity-listen.
---

# overunity-listen

Wait for a matching CI event from an overunity pipeline, then fire a
task notification. The script runs in the background — the session stays
free for other work while waiting.

## When to use

- User says "wait for the build", "tell me when CI is green", "watch for failures"
- After triggering a workflow run (`gh workflow run ...`) and wanting to know the outcome
- Any time you would otherwise write a polling loop with `curl` or `watch-events.sh`

**Never write a manual polling loop.** `while true; do curl /events; sleep 30; done`
consumes a session turn per iteration and fills context with output. This
skill runs the listener entirely in the background.

## How to invoke

```bash
# The script is installed alongside this skill:
SKILL_DIR="$(dirname "$(realpath "$0")")"  # or use the known install path
python3 ~/.claude/skills/overunity-listen/listen-events.py FILTER [OPTIONS]
```

Run it with `run_in_background: true`. Task notification fires on exit:
- Exit 0 → matching event found, JSON on stdout
- Exit 1 → timeout (default 2 hours)
- Exit 2 → config error (bad URL or filter)

`$CI_DASHBOARD_URL` must be set in the environment. For overunity consumers
this is set automatically in the workflow; for local sessions, export it or
pass `--url=`.

## Examples

```bash
# Wait for any build to finish (success or failure)
python3 ~/.claude/skills/overunity-listen/listen-events.py "build.success,build.failure"

# Wait for a specific run to finish
python3 ~/.claude/skills/overunity-listen/listen-events.py "build.*" --run-id=49454109454

# Watch for any phase failure during an active build
python3 ~/.claude/skills/overunity-listen/listen-events.py "*.failure" --poll=5

# Watch a specific repo for failures
python3 ~/.claude/skills/overunity-listen/listen-events.py "phase.failure:connectors"

# Short timeout — give up after 30 minutes
python3 ~/.claude/skills/overunity-listen/listen-events.py "build.*" --timeout=1800

# Text output instead of JSON
python3 ~/.claude/skills/overunity-listen/listen-events.py "build.*" --format=text
```

## Filter syntax

Glob-style, comma = OR, colon = phase targeting:

| Filter | Matches |
|--------|---------|
| `build.success,build.failure` | Any build completion |
| `build.*` | Any build event (started, success, failure, cancelled) |
| `*.failure` | Any failure (build or phase) |
| `phase.*` | All phase events |
| `phase.*:connectors` | Any event on the connectors phase |
| `phase.failure:agency` | Agency phase failing specifically |

## Options

| Option | Default | Description |
|--------|---------|-------------|
| `--poll=N` | 5 | Seconds between requests (min 2) |
| `--timeout=N` | 7200 | Give up after N seconds |
| `--run-id=N` | — | Only match events for this run |
| `--url=URL` | `$CI_DASHBOARD_URL` | Worker base URL |
| `--topology=T` | derived from URL | Topology id (e.g. `casehub-all`) |
| `--format=F` | json | Output format: `json` or `text` |

## Processing the result

When the task notification fires, the matched events are in stdout:

```json
[
  {
    "type": "build.success",
    "run_id": 49454109454,
    "ts": 1734224857000,
    "duration_s": 2858,
    "total_tests": 91234
  }
]
```

Read the `type` field to know what happened. For `build.failure`, check
the GitHub Actions run for details. For `phase.failure`, the `phase` field
names the failing repo.

## SSE upgrade path

The script polls every 5 seconds. When the overunity Worker adds a
streaming SSE endpoint, replace `_poll_once` with an async SSE reader —
the SKILL.md, calling convention, filter syntax, and task notification
semantics stay identical.
