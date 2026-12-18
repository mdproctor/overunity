#!/bin/bash
# CI progress updater — writes build phase status to the dashboard backend.
#
# Usage:
#   update-progress.sh phase-update <name> <status> [logfile] [started]  Write phase (parallel-safe)
#   update-progress.sh phase-batch <json>                                Batch phase updates
#   update-progress.sh finish <conclusion>                               Merge + archive to history
#
# The init step is inlined in the workflow (before checkout).

set -euo pipefail

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DASHBOARD_BACKEND="${OVERUNITY_DASHBOARD_BACKEND:-none}"

# Source the dashboard backend
BACKEND_SH="$SCRIPTS_DIR/backends/dashboard/$DASHBOARD_BACKEND/backend.sh"
if [ ! -f "$BACKEND_SH" ]; then
  if [ -n "${CI_DASHBOARD_URL:-}" ]; then
    BACKEND_SH="$SCRIPTS_DIR/backends/dashboard/cloudflare/backend.sh"
  else
    BACKEND_SH="$SCRIPTS_DIR/backends/dashboard/none/backend.sh"
  fi
fi
source "$BACKEND_SH"

# Source the events backend
EVENTS_BACKEND="${OVERUNITY_EVENTS_BACKEND:-none}"
EVENTS_SH="$SCRIPTS_DIR/backends/events/$EVENTS_BACKEND/backend.sh"
if [ ! -f "$EVENTS_SH" ]; then
  EVENTS_SH="$SCRIPTS_DIR/backends/events/none/backend.sh"
fi
source "$EVENTS_SH"

pipeline_phases() {
  local pipeline="${1:-${OVERUNITY_PIPELINE:-pipeline.yaml}}"
  python3 -c "
import yaml
p = yaml.safe_load(open('$pipeline'))
for lv in p['levels']:
    if 'base' in lv: print(lv['base'])
    nm = lv.get('names', {})
    for s in lv.get('stacks', []):
        if isinstance(s, dict): print(s.get('name', s['repos'][0]))
        elif isinstance(s, str): print(s)
        else:
            for r in s: print(nm.get(r, r))
    if 'convergence' in lv: print(lv['convergence'])
"
}

fetch_progress() {
  dashboard_read_progress
}

update_progress() {
  dashboard_write_progress "$1"
}

update_progress_init() {
  dashboard_write_init "$1" "${2:-}"
}

update_phase_file() {
  local safe_name="$1"
  local content="$2"
  dashboard_write_phase "phase-$safe_name" "$content"
}

# Source the build provider for provider-specific stats parsing
PROVIDER="${OVERUNITY_BUILD_PROVIDER:-}"
if [ -n "$PROVIDER" ] && [ -f "$SCRIPTS_DIR/providers/$PROVIDER/provider.sh" ]; then
  source "$SCRIPTS_DIR/providers/$PROVIDER/provider.sh"
fi

parse_build_stats() {
  local logfile="$1"
  local provider_stats='{}'

  # Provider-specific stats (test counts, module times, etc.)
  if type provider_parse_stats &>/dev/null; then
    provider_stats=$(provider_parse_stats "$logfile")
  fi

  # Universal stats (markers emitted by run-with-progress.sh for all providers)
  python3 -c "
import re, json

log = open('$logfile').read()
provider = json.loads('''$provider_stats''')
stats = dict(provider)

try: stats['timeouts'] = len(re.findall(r'TimeoutException|timed out', log, re.IGNORECASE))
except Exception as _e: print(f'::debug::stats parse: {_e}', file=__import__('sys').stderr)

try:
    loc_match = re.search(r'\[LOC\] java_src=(\d+) java_test=(\d+) yaml=(\d+) json=(\d+) ts=(\d+) xml=(\d+)', log)
    if loc_match:
        loc = {'java_src': int(loc_match.group(1)), 'java_test': int(loc_match.group(2)),
               'yaml': int(loc_match.group(3)), 'json': int(loc_match.group(4)),
               'ts': int(loc_match.group(5)), 'xml': int(loc_match.group(6))}
        loc['total'] = sum(loc.values())
        stats['loc'] = loc
except Exception as _e: print(f'::debug::stats parse: {_e}', file=__import__('sys').stderr)

try:
    corrupt_jars = len(re.findall(r'Corrupt JAR', log))
    corrupt_jandex = len(re.findall(r'Corrupt Jandex', log))
    retries = len(re.findall(r'retrying once|retry', log, re.IGNORECASE))
    if corrupt_jars or corrupt_jandex or retries:
        stats.setdefault('self_healing', {})
        stats['self_healing'].update({'corrupt_jars_deleted': corrupt_jars, 'corrupt_jandex_deleted': corrupt_jandex, 'retries': retries})
except Exception as _e: print(f'::debug::stats parse: {_e}', file=__import__('sys').stderr)

try:
    fc_match = re.search(r'\[FAILURE_CLASS\]\s+(\w+)', log)
    if fc_match:
        stats['failure_class'] = fc_match.group(1)
except Exception as _e: print(f'::debug::stats parse: {_e}', file=__import__('sys').stderr)

try:
    hr_match = re.search(r'\[HEAL_RESULT\]\s+(\w+)\s+classes=([\w,]+)', log)
    if hr_match:
        stats.setdefault('self_healing', {})
        stats['self_healing']['result'] = hr_match.group(1)
        stats['self_healing']['classes'] = hr_match.group(2).split(',')
except Exception as _e: print(f'::debug::stats parse: {_e}', file=__import__('sys').stderr)

try:
    tb_match = re.search(r'\[TIMING_BREAKDOWN\]\s+(.*)', log)
    if tb_match:
        timing = {}
        for pair in tb_match.group(1).split():
            k, v = pair.split('=', 1)
            timing[k] = int(v)
        stats['timing_breakdown'] = timing
except Exception as _e: print(f'::debug::stats parse: {_e}', file=__import__('sys').stderr)

try:
    heal_events = []
    for m in re.finditer(r'\[HEAL_EVENT\]\s+(\{.*\})', log):
        try:
            heal_events.append(json.loads(m.group(1)))
        except (json.JSONDecodeError, ValueError):
            pass
    attempt_match = re.search(r'\[HEAL_ATTEMPT\]\s+(\{.*\})', log)
    if attempt_match:
        try:
            attempt = json.loads(attempt_match.group(1))
            retry_outcome = attempt.get('retry_outcome', 'unknown')
            for evt in heal_events:
                evt['retry_outcome'] = retry_outcome
        except (json.JSONDecodeError, ValueError):
            pass
    if heal_events:
        stats['heal_events'] = heal_events
except Exception as _e: print(f'::debug::stats parse: {_e}', file=__import__('sys').stderr)

print(json.dumps(stats))
" || echo '{}'
}

case "${1:-}" in
  phase-update)
    NAME="${2:?phase name required}"
    STATUS="${3:?status required}"
    LOGFILE="${4:-}"
    STARTED_AT="${5:-}"
    IS_TEST="${OVERUNITY_TEST_ONLY:-false}"
    NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    RUN_ID="${GITHUB_RUN_ID:-0}"
    SAFE_NAME="${RUN_ID}-$(echo "$NAME" | tr ' :+/()' '------' | tr '[:upper:]' '[:lower:]')"

    STATS='{}'
    if [ -n "$LOGFILE" ] && [ -f "$LOGFILE" ]; then
      STATS=$(parse_build_stats "$LOGFILE")
    fi

    TMPDIR_PF=$(mktemp -d)
    if [ -n "$STARTED_AT" ]; then
      echo '{}' > "$TMPDIR_PF/existing.json"
    else
      dashboard_read_phase "phase-$SAFE_NAME" > "$TMPDIR_PF/existing.json" 2>/dev/null || echo '{}' > "$TMPDIR_PF/existing.json"
    fi
    echo "$STATS" > "$TMPDIR_PF/stats.json"

    if [ "$IS_TEST" = "true" ]; then
      PHASE_DATA=$(python3 -c "
import json
stats = json.load(open('$TMPDIR_PF/stats.json'))
data = {'name': '$NAME', 'test_status': '$STATUS', 'updated': '$NOW'}
if '$STATUS' in ('success', 'failure', 'skipped'):
    data['test_started'] = '$STARTED_AT' or '$NOW'
    data['test_ended'] = '$NOW'
    try:
        from datetime import datetime
        s = datetime.fromisoformat((data.get('test_started') or '$NOW').replace('Z','+00:00'))
        e = datetime.fromisoformat('$NOW'.replace('Z','+00:00'))
        data['test_duration_s'] = int((e - s).total_seconds())
    except: pass
    data.update(stats)
elif '$STATUS' == 'in_progress':
    data['test_started'] = '$STARTED_AT' or '$NOW'
print(json.dumps(data))
")
    else
    PHASE_DATA=$(python3 -c "
import json
existing = json.load(open('$TMPDIR_PF/existing.json'))
stats = json.load(open('$TMPDIR_PF/stats.json'))
data = {'name': '$NAME', 'status': '$STATUS', 'updated': '$NOW', '_written_at': '$NOW'}
started_override = '$STARTED_AT'
if '$STATUS' == 'in_progress':
    if started_override:
        data['started'] = started_override
    else:
        data['started'] = existing.get('started', '$NOW')
elif '$STATUS' in ('success', 'failure', 'skipped'):
    if started_override:
        data['started'] = started_override
    else:
        data['started'] = existing.get('started', '$NOW')
    data['ended'] = '$NOW'
    if data['started']:
        from datetime import datetime
        try:
            s = datetime.fromisoformat(data['started'].replace('Z','+00:00'))
            e = datetime.fromisoformat('$NOW'.replace('Z','+00:00'))
            data['duration_s'] = int((e - s).total_seconds())
        except Exception as _e: print(f'::debug::stats parse: {_e}', file=__import__('sys').stderr)
    data.update(stats)
    otel_map = {'code_failure': 'failure', 'test_failure': 'failure', 'infra_failure': 'error', 'infra_healed': 'error', 'stale_cache': 'error', 'timeout': 'timeout', 'unknown': 'failure', 'flaky_test': 'success'}
    fc = data.get('failure_class', '')
    if fc:
        data['cicd.pipeline.task.run.result'] = otel_map.get(fc, 'failure')
        data['overunity.failure.class'] = fc
    elif '$STATUS' == 'success':
        data['cicd.pipeline.task.run.result'] = 'success'
    elif '$STATUS' == 'failure':
        data['cicd.pipeline.task.run.result'] = 'failure'
    data['cicd.pipeline.task.name'] = '$NAME'
    tf = data.get('tests_flaky', 0)
    tr = data.get('tests_run', 0)
    tfl = data.get('tests_failed', 0)
    data['cicd.pipeline.task.type'] = 'test' if (fc == 'test_failure' or fc == 'flaky_test' or tf > 0 or (tr > 0 and tfl > 0)) else 'build'
print(json.dumps(data, indent=2))
")
    fi
    rm -rf "$TMPDIR_PF"
    if [ "${6:-}" = "--dry-run" ]; then
      echo "$PHASE_DATA"
    else
      update_phase_file "$SAFE_NAME" "$PHASE_DATA"

      # Emit event on state transition
      EVENT_TYPE=""
      case "$STATUS" in
        in_progress) EVENT_TYPE="phase.started" ;;
        success) EVENT_TYPE="phase.success" ;;
        failure) EVENT_TYPE="phase.failure" ;;
      esac
      if [ -n "$EVENT_TYPE" ]; then
        OTEL_EVENT=$(python3 -c "
import json, os
e = json.loads('''$PHASE_DATA''')
e['phase'] = e.get('name', '$NAME')
e['run_id'] = $RUN_ID
e['cicd.pipeline.name'] = os.environ.get('GITHUB_WORKFLOW', '')
e['cicd.pipeline.run.id'] = str($RUN_ID)
e['vcs.repository.url.full'] = os.environ.get('GITHUB_SERVER_URL', '') + '/' + os.environ.get('GITHUB_REPOSITORY', '')
e['vcs.ref.head.revision'] = os.environ.get('GITHUB_SHA', '')
e['vcs.ref.head.name'] = os.environ.get('GITHUB_REF_NAME', '')
print(json.dumps(e))
" 2>/dev/null) || OTEL_EVENT="{\"phase\":\"$NAME\",\"run_id\":$RUN_ID}"
        events_emit "$EVENT_TYPE" "$OTEL_EVENT" 2>/dev/null || true
      fi
    fi
    ;;

  phase-batch)
    BATCH_JSON="${2:?json array required}"

    dashboard_write_phases "$BATCH_JSON"
    dashboard_flush 2>/dev/null || true  # single push per job for github-pages backend

    RUN_ID="${GITHUB_RUN_ID:-0}"
    python3 -c "
import json, os, sys
otel_map = {'code_failure': 'failure', 'test_failure': 'failure', 'infra_failure': 'error', 'infra_healed': 'error', 'stale_cache': 'error', 'timeout': 'timeout', 'unknown': 'failure', 'flaky_test': 'success'}
for phase in json.loads(sys.argv[1]):
    status = phase.get('status', '')
    name = phase.get('name', '')
    event_type = ''
    if status == 'in_progress': event_type = 'phase.started'
    elif status == 'success': event_type = 'phase.success'
    elif status == 'failure': event_type = 'phase.failure'
    if event_type and name:
        e = {'phase': name, 'run_id': int(sys.argv[2])}
        e['cicd.pipeline.name'] = os.environ.get('GITHUB_WORKFLOW', '')
        e['cicd.pipeline.run.id'] = sys.argv[2]
        e['cicd.pipeline.task.name'] = name
        e['vcs.repository.url.full'] = os.environ.get('GITHUB_SERVER_URL', '') + '/' + os.environ.get('GITHUB_REPOSITORY', '')
        e['vcs.ref.head.revision'] = os.environ.get('GITHUB_SHA', '')
        e['vcs.ref.head.name'] = os.environ.get('GITHUB_REF_NAME', '')
        fc = phase.get('failure_class', '')
        if fc:
            e['cicd.pipeline.task.run.result'] = otel_map.get(fc, 'failure')
            e['overunity.failure.class'] = fc
        elif status == 'success':
            e['cicd.pipeline.task.run.result'] = 'success'
        elif status == 'failure':
            e['cicd.pipeline.task.run.result'] = 'failure'
        tf = phase.get('tests_flaky', 0)
        tr = phase.get('tests_run', 0)
        tfl = phase.get('tests_failed', 0)
        e['cicd.pipeline.task.type'] = 'test' if (fc == 'test_failure' or tf > 0 or (tr > 0 and tfl > 0)) else 'build'
        print(f'{event_type}|{json.dumps(e)}')
" "$BATCH_JSON" "$RUN_ID" | while IFS='|' read -r evt_type evt_data; do
      events_emit "$evt_type" "$evt_data" 2>/dev/null || true
    done
    ;;

  finish)
    CONCLUSION="${2:?conclusion required}"
    NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    TMPDIR=$(mktemp -d)

    fetch_progress > "$TMPDIR/progress.json"
    RUN_ID=$(python3 -c "import json; print(json.load(open('$TMPDIR/progress.json')).get('current',{}).get('run_id',''))" 2>/dev/null || echo "")

    python3 -c "
import json, os
from datetime import datetime, timedelta, timezone

data = json.load(open('$TMPDIR/progress.json'))
cur = data.get('current')

otel_conclusion_map = {'success': 'success', 'failure': 'failure', 'cancelled': 'cancellation'}
run_id = int(os.environ.get('GITHUB_RUN_ID', '0') or '0')
event = {
    'run_id': run_id,
    'repo': os.environ.get('GITHUB_REPOSITORY', ''),
    'sha': os.environ.get('GITHUB_SHA', ''),
    'cicd.pipeline.result': otel_conclusion_map.get('$CONCLUSION', '$CONCLUSION'),
    'cicd.pipeline.name': os.environ.get('GITHUB_WORKFLOW', ''),
    'cicd.pipeline.run.id': str(run_id),
    'cicd.pipeline.run.url.full': os.environ.get('GITHUB_SERVER_URL', '') + '/' + os.environ.get('GITHUB_REPOSITORY', '') + '/actions/runs/' + str(run_id),
    'vcs.repository.url.full': os.environ.get('GITHUB_SERVER_URL', '') + '/' + os.environ.get('GITHUB_REPOSITORY', ''),
    'vcs.ref.head.revision': os.environ.get('GITHUB_SHA', ''),
    'vcs.ref.head.name': os.environ.get('GITHUB_REF_NAME', ''),
}

if cur:
    started = cur.get('started', '$NOW')
    s = datetime.fromisoformat(started.replace('Z','+00:00'))
    e = datetime.fromisoformat('$NOW'.replace('Z','+00:00'))
    phases = cur.get('phases', [])
    workflow_conclusion = '$CONCLUSION'
    for p in phases:
        if workflow_conclusion == 'success' and p.get('status') != 'success':
            p['status'] = 'success'
            if not p.get('ended'):
                p['ended'] = '$NOW'
        elif p.get('status') == 'in_progress':
            if workflow_conclusion == 'cancelled':
                p['status'] = 'cancelled'
            else:
                p['status'] = 'failure'
            p['ended'] = '$NOW'

    # Trust the workflow conclusion — it checks actual GitHub Actions job results
    # Dashboard phase updates can fail (network, timing, KV race) without affecting the build
    conclusion = workflow_conclusion

    failure_classes = {}
    for p in phases:
        fc = p.get('failure_class', '')
        if fc:
            failure_classes[fc] = failure_classes.get(fc, 0) + 1
    total_heals = sum(1 for p in phases if p.get('failure_class') == 'infra_healed')

    self_healing = {}
    for p in phases:
        sh = p.get('self_healing', {})
        if sh:
            for k, v in sh.items():
                if k in ('corrupt_jars_deleted', 'corrupt_jandex_deleted', 'retries'):
                    self_healing[k] = self_healing.get(k, 0) + (v if isinstance(v, int) else 0)

    entry = {
        'run_id': cur.get('run_id'), 'run_url': cur.get('run_url'),
        'commit': cur.get('commit'), 'conclusion': conclusion,
        'started': started, 'ended': '$NOW',
        'duration_s': int((e - s).total_seconds()),
        'total_tests': sum(p.get('tests_run', 0) for p in phases),
        'total_modules': sum(p.get('modules', 0) for p in phases),
        'total_flaky': sum(p.get('tests_flaky', 0) for p in phases),
        'total_warnings': sum(p.get('compilation_warnings', 0) for p in phases),
        'total_timeouts': sum(p.get('timeouts', 0) for p in phases),
        'total_heals': total_heals,
        'phases': phases
    }
    if failure_classes:
        entry['failure_classes'] = failure_classes
    if self_healing:
        entry['self_healing'] = self_healing
    entry['cicd.pipeline.result'] = otel_conclusion_map.get(conclusion, conclusion)
    entry['cicd.pipeline.name'] = os.environ.get('GITHUB_WORKFLOW', '')
    entry['cicd.pipeline.run.id'] = str(cur.get('run_id', ''))
    run_url = cur.get('run_url', '')
    if run_url:
        entry['cicd.pipeline.run.url.full'] = run_url
    entry['vcs.repository.url.full'] = os.environ.get('GITHUB_SERVER_URL', '') + '/' + os.environ.get('GITHUB_REPOSITORY', '')
    entry['vcs.ref.head.revision'] = os.environ.get('GITHUB_SHA', '')
    entry['vcs.ref.head.name'] = os.environ.get('GITHUB_REF_NAME', '')
    history = data.get('history', [])
    history.insert(0, entry)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    data['history'] = [h for h in history if h.get('started', '') > cutoff][:30]
    data['current'] = None
    event['duration_s'] = entry.get('duration_s', 0)
    event['total_tests'] = entry.get('total_tests', 0)

cascade_env = os.environ.get('OVERUNITY_CASCADE', '')
if cascade_env:
    try:
        event['cascade'] = json.loads(cascade_env)
    except: pass

heal_degradation = []
storage_url = os.environ.get('OVERUNITY_STORAGE_URL', '')
if storage_url:
    import urllib.request
    heal_url = storage_url + '/storage/heal-stats?window_days=' + os.environ.get('OVERUNITY_HEALTH_WINDOW', '7') + '&threshold=' + os.environ.get('OVERUNITY_HEAL_WARN_THRESHOLD', '0.7') + '&consec=' + os.environ.get('OVERUNITY_HEAL_CONSEC_FAILURES', '3')
    try:
        req = urllib.request.urlopen(heal_url, timeout=10)
        heal_data = json.loads(req.read())
        for r in heal_data:
            if r.get('warning'):
                heal_degradation.append({
                    'type': 'heal.degradation',
                    'error_class': r['error_class'],
                    'repair_rate': r.get('repair_rate', 0),
                    'trigger': r['warning'].get('trigger', ''),
                    'suggestion': r['warning'].get('suggestion', ''),
                    'run_id': cur.get('run_id'),
                })
    except Exception:
        pass
if heal_degradation:
    data['_heal_degradation'] = heal_degradation
    with open('$TMPDIR/heal_degradation.json', 'w') as f:
        for hd in heal_degradation:
            hd_event = dict(hd)
            hd_event['ts'] = int(__import__('time').time() * 1000)
            hd_event['cicd.pipeline.name'] = os.environ.get('GITHUB_WORKFLOW', '')
            hd_event['cicd.pipeline.run.id'] = str(cur.get('run_id', ''))
            hd_event['vcs.repository.url.full'] = os.environ.get('GITHUB_SERVER_URL', '') + '/' + os.environ.get('GITHUB_REPOSITORY', '')
            hd_event['vcs.ref.head.revision'] = os.environ.get('GITHUB_SHA', '')
            hd_event['vcs.ref.head.name'] = os.environ.get('GITHUB_REF_NAME', '')
            f.write(json.dumps(hd_event) + '\n')

json.dump(data, open('$TMPDIR/result.json', 'w'))
json.dump(event, open('$TMPDIR/event.json', 'w'))
"
    # Force ownership on finalize — the build is done (current=null),
    # so stale run_id ownership must not block archival to history.
    update_progress_init "$(cat "$TMPDIR/result.json")" "$CONCLUSION"

    if [ -f "$TMPDIR/event.json" ]; then
      BUILD_EVENT_TYPE="build.failure"
      if [ "$CONCLUSION" = "success" ]; then BUILD_EVENT_TYPE="build.success"; fi
      if [ "$CONCLUSION" = "cancelled" ]; then BUILD_EVENT_TYPE="build.cancelled"; fi
      events_emit "$BUILD_EVENT_TYPE" "$(cat "$TMPDIR/event.json")" 2>/dev/null || true
    fi

    if [ -f "$TMPDIR/heal_degradation.json" ]; then
      while IFS= read -r event_json; do
        events_emit "heal.degradation" "$event_json" 2>/dev/null || true
      done < "$TMPDIR/heal_degradation.json"
    fi

    rm -rf "$TMPDIR"

    dashboard_flush 2>/dev/null || true  # single push at finalize for github-pages backend

    echo "::notice::Dashboard archived run as $CONCLUSION"
    ;;

  *)
    echo "Usage: $0 {phase-update <name> <status> [log] [started]|phase-batch <json>|finish <conclusion>}" >&2
    exit 1
    ;;
esac
