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
  echo "**Health:** ${health_score} | **Duration:** ${duration_fmt}"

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
