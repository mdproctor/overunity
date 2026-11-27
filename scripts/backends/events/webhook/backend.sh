#!/usr/bin/env bash
# Webhook events backend.
#
# Push-based: POSTs each event to configured subscriber URLs immediately.
# No query support — this is fire-and-forget. Subscribers receive events
# in real-time without polling.
#
# Configure subscribers in overunity.yaml:
#   events:
#     backend: webhook
#     subscribers:
#       - name: failure-alerter
#         url: https://my-agent.workers.dev/webhook
#         filter: "*.failure"
#       - name: build-monitor
#         url: https://slack-webhook-url
#         filter: "build.*"
#
# Required env:
#   OVERUNITY_EVENT_SUBSCRIBERS — JSON array of {name, url, filter} objects
#   (set by read-config from overunity.yaml)

_match_filter() {
  local event_key="$1"
  local filter="$2"
  python3 -c "
import re, sys
key, filt = sys.argv[1], sys.argv[2]
for pattern in filt.split(','):
    p = pattern.strip().replace('.', r'\.').replace('*', '.*')
    if re.match('^' + p + '$', key):
        sys.exit(0)
sys.exit(1)
" "$event_key" "$filter"
}

events_emit() {
  local event_type="$1"
  local json_data="$2"

  local subscribers="${OVERUNITY_EVENT_SUBSCRIBERS:-[]}"
  if [ "$subscribers" = "[]" ] || [ -z "$subscribers" ]; then
    return
  fi

  python3 -c "
import json, sys, urllib.request, re

event_type = '$event_type'
event_data = json.loads('$json_data') if '$json_data' else {}
event = {'type': event_type, 'ts': int(__import__('time').time() * 1000), **event_data}

subscribers = json.loads('''$subscribers''')

def match_filter(key, filt):
    for pattern in filt.split(','):
        p = pattern.strip().replace('.', r'\.').replace('*', '.*')
        if re.match('^' + p + '$', key):
            return True
    return False

event_key = event_type
if 'phase' in event:
    event_key += ':' + event['phase']

for sub in subscribers:
    filt = sub.get('filter', '*')
    if match_filter(event_key, filt) or match_filter(event_type, filt):
        try:
            req = urllib.request.Request(
                sub['url'],
                data=json.dumps(event).encode(),
                headers={'Content-Type': 'application/json', 'User-Agent': 'overunity-events'},
                method='POST'
            )
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            print(f'::warning::Webhook delivery to {sub[\"name\"]} failed: {e}', file=sys.stderr)
" 2>/dev/null || true
}

events_query() {
  # Webhook backend is push-only — no query support.
  # Use cloudflare-kv or github-artifacts for poll-based query.
  echo '[]'
}
