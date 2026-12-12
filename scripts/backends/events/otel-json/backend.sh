#!/usr/bin/env bash
# OTLP JSON events backend.
#
# Push-based: transforms each event into an OTLP-compatible JSON span
# and POSTs it to an OTLP HTTP endpoint (Grafana Tempo, Jaeger, etc.).
# No query support — the collector handles storage and querying.
#
# Configure in overunity.yaml:
#   events:
#     backend: otel-json
#     endpoint: https://tempo.example.com/v1/traces
#
# Required env:
#   OVERUNITY_OTEL_ENDPOINT — OTLP HTTP endpoint URL
#   (set by read-config from overunity.yaml events.endpoint)
#
# Optional env:
#   OVERUNITY_OTEL_AUTH — Authorization header value (e.g. "Basic ..." or "Bearer ...")
#   OVERUNITY_OTEL_SERVICE_NAME — service.name resource attribute (default: "overunity")

events_emit() {
  local event_type="$1"
  local json_data="$2"

  local endpoint="${OVERUNITY_OTEL_ENDPOINT:-}"
  if [ -z "$endpoint" ]; then
    return
  fi

  local auth_header="${OVERUNITY_OTEL_AUTH:-}"
  local service_name="${OVERUNITY_OTEL_SERVICE_NAME:-overunity}"

  python3 -c "
import json, sys, urllib.request, hashlib, os, time

event_type = sys.argv[1]
json_data = sys.argv[2]
endpoint = sys.argv[3]
auth_header = sys.argv[4]
service_name = sys.argv[5]

event = json.loads(json_data) if json_data else {}
ts_ms = event.get('ts', int(time.time() * 1000))
ts_nano = str(ts_ms * 1_000_000)

run_id = str(event.get('run_id', os.environ.get('GITHUB_RUN_ID', '0')))
trace_id = hashlib.md5(('overunity-' + run_id).encode()).hexdigest()
span_id = hashlib.md5((event_type + '-' + str(ts_ms) + '-' + event.get('phase', '')).encode()).hexdigest()[:16]

def attr(key, val):
    if isinstance(val, bool):
        return {'key': key, 'value': {'boolValue': val}}
    elif isinstance(val, int):
        return {'key': key, 'value': {'intValue': str(val)}}
    return {'key': key, 'value': {'stringValue': str(val)}}

resource_keys = {
    'cicd.pipeline.name', 'cicd.pipeline.run.id',
    'vcs.repository.url.full', 'vcs.ref.head.revision', 'vcs.ref.head.name'
}
resource_attrs = [attr('service.name', service_name)]
span_attrs = [attr('overunity.event.type', event_type)]

for k, v in event.items():
    if k in ('type', 'ts'):
        continue
    if k in resource_keys:
        resource_attrs.append(attr(k, v))
    else:
        span_attrs.append(attr(k, v))

result = event.get('cicd.pipeline.task.run.result', '')
if event_type.endswith('.failure'):
    status = {'code': 2, 'message': result or 'failure'}
elif event_type.endswith('.success'):
    status = {'code': 1}
else:
    status = {'code': 0}

span_name = event_type
phase = event.get('phase', event.get('cicd.pipeline.task.name', ''))
if phase:
    span_name = phase + ' ' + event_type.split('.')[-1]

otlp = {
    'resourceSpans': [{
        'resource': {'attributes': resource_attrs},
        'scopeSpans': [{
            'scope': {'name': 'overunity', 'version': '1.0.0'},
            'spans': [{
                'traceId': trace_id,
                'spanId': span_id,
                'name': span_name,
                'kind': 1,
                'startTimeUnixNano': ts_nano,
                'endTimeUnixNano': ts_nano,
                'attributes': span_attrs,
                'status': status,
            }]
        }]
    }]
}

payload = json.dumps(otlp).encode()
headers = {'Content-Type': 'application/json'}
if auth_header:
    headers['Authorization'] = auth_header

req = urllib.request.Request(endpoint, data=payload, headers=headers, method='POST')
try:
    resp = urllib.request.urlopen(req, timeout=5)
except Exception as e:
    print(f'::warning::OTLP export to {endpoint} failed: {e}', file=sys.stderr)
" "$event_type" "$json_data" "$endpoint" "$auth_header" "$service_name" 2>/dev/null || true
}

events_query() {
  # OTLP backend is push-only — query the collector directly.
  echo '[]'
}
