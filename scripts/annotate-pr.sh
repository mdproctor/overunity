#!/usr/bin/env bash
# annotate-pr.sh — post enriched PR comment and Check Run for Overunity builds.
#
# Required env:
#   PR_NUMBER          — PR to annotate (empty = no-op)
#   STORAGE_PAYLOAD    — path to storage payload JSON
#   GITHUB_TOKEN       — for gh CLI and Checks API
#   GITHUB_REPOSITORY  — owner/repo
#   GITHUB_RUN_ID      — workflow run ID (comment marker)
#   GITHUB_SHA         — commit SHA
#
# Optional env:
#   OVERUNITY_STORAGE_BACKEND — if 'none' or empty, skip historical sections
#   OVERUNITY_STORAGE_URL     — storage backend URL (for queries)
#   OVERUNITY_STORAGE_TOKEN   — storage backend auth token
#   CI_DASHBOARD_URL          — include dashboard link if set
#   RENDER_ONLY               — if '1', print markdown to stdout and exit
#   CHECK_RUN_PAYLOAD_ONLY    — if '1', print check run JSON to stdout and exit

set -euo pipefail

if [ -z "${PR_NUMBER:-}" ]; then
  exit 0
fi

PAYLOAD_FILE="${STORAGE_PAYLOAD:-}"
if [ ! -f "$PAYLOAD_FILE" ]; then
  echo "::warning::annotate-pr: storage payload not found at $PAYLOAD_FILE"
  exit 0
fi

MARKER="<!-- overunity-build:${GITHUB_RUN_ID} -->"

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STORAGE_BACKEND="${OVERUNITY_STORAGE_BACKEND:-none}"
HAS_STORAGE="false"
LAST_GREEN_JSON=""
FLAKY_TESTS_JSON=""
if [ "$STORAGE_BACKEND" != "none" ] && [ -n "$STORAGE_BACKEND" ]; then
  STORAGE_SH="$SCRIPTS_DIR/backends/storage/$STORAGE_BACKEND/backend.sh"
  if [ -f "$STORAGE_SH" ]; then
    source "$STORAGE_SH"
    SINCE=$(date -u -d '30 days ago' +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -v-30d +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo "2026-01-01T00:00:00Z")
    LAST_GREEN_JSON=$(storage_query_builds "$SINCE" 50 2>/dev/null | python3 -c "
import json, sys
builds = json.loads(sys.stdin.read())
for b in builds:
    if b.get('conclusion') == 'success' and b.get('branch', '') in ('main', 'master'):
        print(json.dumps(b))
        break
else:
    print('')
" 2>/dev/null) || true
    FLAKY_TESTS_JSON=$(storage_query_flaky_tests 30 2>/dev/null) || FLAKY_TESTS_JSON="[]"
    if [ -n "$LAST_GREEN_JSON" ]; then
      HAS_STORAGE="true"
    fi
  fi
fi

format_duration() {
  local secs=$1
  local mins=$((secs / 60))
  local rem=$((secs % 60))
  if [ "$mins" -gt 0 ]; then
    echo "${mins}m ${rem}s"
  else
    echo "${rem}s"
  fi
}

render_comment() {
  local conclusion total_tests total_failed total_flaky total_heals health_score duration_s
  conclusion=$(python3 -c "import json; print(json.load(open('$PAYLOAD_FILE'))['conclusion'])")
  total_tests=$(python3 -c "import json; print(json.load(open('$PAYLOAD_FILE'))['total_tests'])")
  total_failed=$(python3 -c "import json; print(json.load(open('$PAYLOAD_FILE'))['total_failed'])")
  total_flaky=$(python3 -c "import json; print(json.load(open('$PAYLOAD_FILE'))['total_flaky'])")
  total_heals=$(python3 -c "import json; print(json.load(open('$PAYLOAD_FILE'))['total_heals'])")
  health_score=$(python3 -c "import json; print(json.load(open('$PAYLOAD_FILE'))['health_score'])")
  duration_s=$(python3 -c "import json; print(json.load(open('$PAYLOAD_FILE'))['duration_s'])")

  local passed=$((total_tests - total_failed))
  local duration_fmt
  duration_fmt=$(format_duration "$duration_s")

  local status_icon status_text
  if [ "$conclusion" = "success" ]; then
    status_icon="✅"
    status_text="Passed"
  elif [ "$conclusion" = "cancelled" ]; then
    status_icon="⚠️"
    status_text="Cancelled"
  else
    status_icon="❌"
    status_text="Failed"
  fi

  local health_delta="" duration_delta=""
  if [ "$HAS_STORAGE" = "true" ]; then
    health_delta=$(python3 -c "
import json
last = json.loads('$LAST_GREEN_JSON')
cur_score = $health_score
last_score = last.get('health_score', 0)
diff = cur_score - last_score
if abs(diff) < 0.001:
    print('')
elif diff > 0:
    print(f' (↑{diff:.3f} vs main)')
else:
    print(f' (↓{abs(diff):.3f} vs main)')
" 2>/dev/null) || true
    duration_delta=$(python3 -c "
import json
last = json.loads('$LAST_GREEN_JSON')
cur_dur = $duration_s
last_dur = last.get('duration_s', 0)
diff = cur_dur - last_dur
if abs(diff) < 2:
    print('')
elif diff > 0:
    print(f' (↑{diff}s vs last green)')
else:
    print(f' (↓{abs(diff)}s vs last green)')
" 2>/dev/null) || true
  fi

  echo "$MARKER"
  echo "## Overunity Build — ${status_icon} ${status_text}"
  echo ""

  local test_line="**Tests:** ${passed} passed"
  if [ "$total_failed" -gt 0 ]; then
    test_line="${test_line}, ${total_failed} failed"
  fi
  if [ "$total_flaky" -gt 0 ]; then
    test_line="${test_line}, ${total_flaky} flaky"
  fi

  local heal_part=""
  if [ "$total_heals" -gt 0 ]; then
    local heal_word="issue"
    if [ "$total_heals" -gt 1 ]; then heal_word="issues"; fi
    heal_part=" | **Healed:** ${total_heals} infra ${heal_word}"
  fi

  echo "${test_line}${heal_part}"
  echo "**Health:** ${health_score}${health_delta} | **Duration:** ${duration_fmt}${duration_delta}"

  if [ -n "${CI_DASHBOARD_URL:-}" ]; then
    echo ""
    echo "[View dashboard →](${CI_DASHBOARD_URL})"
  fi

  if [ "$total_failed" -gt 0 ]; then
    echo ""
    echo "<details>"
    echo "<summary>❌ ${total_failed} test failures</summary>"
    echo ""
    echo "| Phase | Test | Flaky? |"
    echo "|-------|------|--------|"
    python3 -c "
import json
data = json.load(open('$PAYLOAD_FILE'))
for phase in data.get('phases', []):
    flaky_set = set(phase.get('flaky_tests', []))
    for test in phase.get('failed_tests', []):
        flaky = 'Yes' if test in flaky_set else 'No'
        print(f'| Level {phase[\"level\"]} — {phase[\"name\"]} | {test} | {flaky} |')
"
    echo ""
    echo "</details>"
  fi

  if [ "$total_heals" -gt 0 ]; then
    echo ""
    echo "<details>"
    local heal_word="issue"
    if [ "$total_heals" -gt 1 ]; then heal_word="issues"; fi
    echo "<summary>🔧 ${total_heals} infrastructure ${heal_word} self-healed</summary>"
    echo ""
    echo "| Phase | Error Class | Outcome |"
    echo "|-------|-------------|---------|"
    python3 -c "
import json
data = json.load(open('$PAYLOAD_FILE'))
for h in data.get('heal_events', []):
    outcome = '✅ Healed' if h.get('remedy_succeeded') else '❌ Failed'
    print(f'| {h[\"phase\"]} | {h[\"error_class\"]} | {outcome} |')
"
    echo ""
    echo "</details>"
  fi

  if [ "$total_flaky" -gt 0 ] && [ "$HAS_STORAGE" = "true" ]; then
    local flaky_section
    flaky_section=$(python3 -c "
import json, sys
flaky = json.loads('''$FLAKY_TESTS_JSON''')
data = json.load(open('$PAYLOAD_FILE'))
current_flaky = set()
for phase in data.get('phases', []):
    current_flaky.update(phase.get('flaky_tests', []))
relevant = [f for f in flaky if f.get('test_name', '') in current_flaky]
if not relevant:
    sys.exit(0)
print('<details>')
word = 'test' if len(relevant) == 1 else 'tests'
print(f'<summary>🔁 {len(relevant)} flaky {word} (historical)</summary>')
print()
print('| Test | Flake rate (30d) | Last 5 runs |')
print('|------|------------------|-------------|')
for f in relevant:
    rate = f.get('flake_rate', 0)
    pct = f'{rate * 100:.0f}%' if rate else '—'
    history = f.get('recent_results', [])[:5]
    runs = ''.join('✅' if r == 'passed' else '❌' for r in history) if history else '—'
    print(f'| {f[\"test_name\"]} | {pct} | {runs} |')
print()
print('</details>')
" 2>/dev/null) || true
    if [ -n "$flaky_section" ]; then
      echo ""
      echo "$flaky_section"
    fi
  fi

  if [ "$HAS_STORAGE" = "true" ]; then
    local timing_section
    timing_section=$(python3 -c "
import json, sys

def fmt(s):
    m, r = divmod(int(s), 60)
    return f'{m}m {r}s' if m > 0 else f'{r}s'

def delta(cur, prev):
    d = cur - prev
    if abs(d) < 2: return '—'
    arrow = '↑' if d > 0 else '↓'
    return f'{arrow}{fmt(abs(d))}'

last = json.loads('$LAST_GREEN_JSON')
data = json.load(open('$PAYLOAD_FILE'))
rows = []
for label, key in [('Total', 'duration_s'), ('Build', 'build_time'), ('Test', 'test_time')]:
    cur_val = data.get(key)
    last_val = last.get(key)
    if cur_val is None:
        continue
    if last_val is None:
        rows.append(f'| {label} | {fmt(cur_val)} | — | — |')
    else:
        rows.append(f'| {label} | {fmt(cur_val)} | {fmt(last_val)} | {delta(cur_val, last_val)} |')
if not rows:
    sys.exit(0)
print('<details>')
print('<summary>⏱️ Timing breakdown</summary>')
print()
print('| Metric | This build | Last green | Delta |')
print('|--------|-----------|------------|-------|')
for r in rows:
    print(r)
print()
print('</details>')
" 2>/dev/null) || true
    if [ -n "$timing_section" ]; then
      echo ""
      echo "$timing_section"
    fi
  fi
}

build_check_run_payload() {
  local summary_text="${1:-}"
  SUMMARY_TEXT="$summary_text" python3 -c "
import json, sys, os

data = json.load(open('$PAYLOAD_FILE'))
conclusion = data['conclusion']
total_tests = data['total_tests']
total_failed = data['total_failed']
total_flaky = data['total_flaky']
total_heals = data['total_heals']

title_parts = f'{total_tests} tests'
if total_failed > 0:
    title_parts += f', {total_failed} failed'
if total_flaky > 0:
    title_parts += f', {total_flaky} flaky'
if total_heals > 0:
    title_parts += f', {total_heals} infra healed'

summary = os.environ.get('SUMMARY_TEXT', '')

annotations = []
for phase in data.get('phases', []):
    for test in phase.get('failed_tests', []):
        annotations.append({
            'path': phase['name'],
            'start_line': 1,
            'end_line': 1,
            'annotation_level': 'failure',
            'message': f'Test failed: {test}',
            'title': f'Test Failure — Level {phase[\"level\"]} ({phase[\"name\"]})'
        })

result = {
    'name': 'Overunity Build',
    'head_sha': os.environ.get('GITHUB_SHA', ''),
    'status': 'completed',
    'conclusion': conclusion,
    'output': {
        'title': title_parts,
        'summary': summary,
        'annotations': annotations
    }
}
print(json.dumps(result))
"
}

COMMENT_BODY=$(render_comment)

if [ "${RENDER_ONLY:-}" = "1" ]; then
  echo "$COMMENT_BODY"
  exit 0
fi

if [ "${CHECK_RUN_PAYLOAD_ONLY:-}" = "1" ]; then
  SUMMARY=$(echo "$COMMENT_BODY" | grep -v "^<!-- overunity-build:")
  build_check_run_payload "$SUMMARY"
  exit 0
fi

set +e

EXISTING_COMMENT_ID=$(gh api "repos/${GITHUB_REPOSITORY}/issues/${PR_NUMBER}/comments" \
  --jq ".[] | select(.body | contains(\"$MARKER\")) | .id" 2>/dev/null | head -1)

if [ -n "$EXISTING_COMMENT_ID" ]; then
  gh api "repos/${GITHUB_REPOSITORY}/issues/comments/${EXISTING_COMMENT_ID}" \
    -X PATCH -f body="$COMMENT_BODY" > /dev/null 2>&1 \
    || echo "::warning::annotate-pr: failed to update PR comment"
else
  gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "$COMMENT_BODY" > /dev/null 2>&1 \
    || echo "::warning::annotate-pr: failed to create PR comment"
fi

SUMMARY=$(echo "$COMMENT_BODY" | grep -v "^<!-- overunity-build:")
CHECK_RUN_JSON=$(build_check_run_payload "$SUMMARY")
EXISTING_CHECK=$(gh api "repos/${GITHUB_REPOSITORY}/commits/${GITHUB_SHA}/check-runs" \
  --jq '.check_runs[] | select(.name == "Overunity Build") | .id' 2>/dev/null | head -1)

if [ -n "$EXISTING_CHECK" ]; then
  echo "$CHECK_RUN_JSON" | gh api "repos/${GITHUB_REPOSITORY}/check-runs/${EXISTING_CHECK}" \
    -X PATCH --input - > /dev/null 2>&1 \
    || echo "::warning::annotate-pr: failed to update check run"
else
  echo "$CHECK_RUN_JSON" | gh api "repos/${GITHUB_REPOSITORY}/check-runs" \
    -X POST --input - > /dev/null 2>&1 \
    || echo "::warning::annotate-pr: failed to create check run"
fi
