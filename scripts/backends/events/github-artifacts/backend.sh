#!/usr/bin/env bash
# GitHub Artifacts events backend.
#
# Zero-infrastructure alternative: writes events to a JSON file that gets
# uploaded as a GitHub Actions artifact. Watchers download and parse it.
# Higher latency (~30s) but no external services needed.
#
# Events are appended to /tmp/overunity-events.json during the build.
# The finalize job uploads it as an artifact named 'overunity-events'.

EVENTS_FILE="${OVERUNITY_EVENTS_FILE:-/tmp/overunity-events.json}"

events_emit() {
  local event_type="$1"
  local json_data="$2"

  python3 -c "
import json, time, os

events_file = '$EVENTS_FILE'
events = []
if os.path.exists(events_file):
    try:
        events = json.load(open(events_file))
    except: pass

event = json.loads('$json_data') if '$json_data' else {}
event['type'] = '$event_type'
event['ts'] = int(time.time() * 1000)
events.append(event)

if len(events) > 500:
    events = events[-500:]

json.dump(events, open(events_file, 'w'))
" 2>/dev/null || true
}

events_query() {
  local since_ms="$1"
  local filter="$2"

  if [ ! -f "$EVENTS_FILE" ]; then
    echo '[]'
    return
  fi

  python3 -c "
import json, re, sys

since = int('$since_ms')
filt = '$filter'

def match_filter(key, filt):
    for pattern in filt.split(','):
        p = pattern.strip().replace('.', r'\.').replace('*', '.*')
        if re.match('^' + p + r'$', key):
            return True
    return False

events = json.load(open('$EVENTS_FILE'))
result = []
for e in events:
    if e.get('ts', 0) <= since:
        continue
    key = e['type'] + (':' + e['phase'] if 'phase' in e else '')
    if match_filter(key, filt) or match_filter(e['type'], filt):
        result.append(e)
print(json.dumps(result))
" 2>/dev/null || echo '[]'
}
