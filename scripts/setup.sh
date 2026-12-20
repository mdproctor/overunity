#!/usr/bin/env bash
# overunity setup wizard
# Run:  bash scripts/setup.sh
# Or:   npx overunity setup
#
# Guides an LLM (or human) through first-time overunity configuration.
# Opens a live browser dashboard — click any step for details.
# Re-run at any point to resume from where it left off.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE="${OVERUNITY_STATE_FILE:-.overunity-setup-state.json}"
PORT="${OVERUNITY_SETUP_PORT:-7432}"
TURSO_WORKER="$SCRIPT_DIR/backends/turso/worker"
DASHBOARD_WORKER="$SCRIPT_DIR/backends/dashboard/cloudflare/worker"

# ── Python state manager (written to /tmp) ───────────────────────────────────
cat > /tmp/overunity_state.py << 'PYEOF'
import json, sys, os

def load(p):
    return json.load(open(p)) if os.path.exists(p) else {"steps":{}, "vals":{}, "details":{}}

def save(p, d):
    with open(p, 'w') as f:
        json.dump(d, f, indent=2)

cmd, path = sys.argv[1], sys.argv[2]
data = load(path)

if cmd == 'done':
    print('yes' if data['steps'].get(sys.argv[3]) == 'done' else 'no')
elif cmd == 'status':
    print(data['steps'].get(sys.argv[3], 'pending'))
elif cmd == 'mark':
    data['steps'][sys.argv[3]] = 'done'; save(path, data)
elif cmd == 'active':
    data['steps'][sys.argv[3]] = 'active'; save(path, data)
elif cmd == 'failed':
    data['steps'][sys.argv[3]] = 'failed'; save(path, data)
elif cmd == 'get':
    print(data['vals'].get(sys.argv[3], ''))
elif cmd == 'set':
    data['vals'][sys.argv[3]] = sys.argv[4]; save(path, data)
elif cmd == 'detail':
    if 'details' not in data: data['details'] = {}
    data['details'][sys.argv[3]] = sys.argv[4]; save(path, data)
elif cmd == 'yaml':
    data['yaml_draft'] = sys.argv[3]; save(path, data)
elif cmd == 'ci_yaml':
    data['ci_yaml'] = sys.argv[3]; save(path, data)
elif cmd == 'plan':
    # argv[3] = comma-sep step ids, argv[4..] = labels (one per step)
    ids = sys.argv[3].split(',')
    data['step_order'] = ids
    data['step_labels'] = dict(zip(ids, sys.argv[4:]))
    # mark new steps as pending (don't overwrite done/active)
    for sid in ids:
        if sid not in data['steps']:
            data['steps'][sid] = 'pending'
    save(path, data)
PYEOF

cat > /tmp/overunity_patch.py << 'PYEOF'
import sys
path, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
with open(path) as f: content = f.read()
if old in content:
    with open(path, 'w') as f: f.write(content.replace(old, new, 1))
PYEOF

# ── State helpers ────────────────────────────────────────────────────────────
is_done()     { [[ "$(python3 /tmp/overunity_state.py done   "$STATE" "$1")" == yes ]]; }
get_status()  { python3 /tmp/overunity_state.py status "$STATE" "$1"; }
mark_done()   { python3 /tmp/overunity_state.py mark   "$STATE" "$1"; push_update; }
mark_active() { python3 /tmp/overunity_state.py active "$STATE" "$1"; push_update; }
mark_failed() { python3 /tmp/overunity_state.py failed "$STATE" "$1"; push_update; }
get_val()     { python3 /tmp/overunity_state.py get    "$STATE" "$1"; }
set_val()     { python3 /tmp/overunity_state.py set    "$STATE" "$1" "$2"; }
set_detail()  { python3 /tmp/overunity_state.py detail "$STATE" "$1" "$2"; push_update; }
set_yaml()    { python3 /tmp/overunity_state.py yaml   "$STATE" "$1"; push_update; }
set_ci_yaml() { python3 /tmp/overunity_state.py ci_yaml "$STATE" "$1"; push_update; }
write_plan()  { python3 /tmp/overunity_state.py plan   "$STATE" "$@"; push_update; }

# ── Server ───────────────────────────────────────────────────────────────────
SERVER_PID=""

start_server() {
    python3 "$SCRIPT_DIR/setup-server.py" "$STATE" "$PORT" &
    SERVER_PID=$!
    sleep 0.6
    if kill -0 "$SERVER_PID" 2>/dev/null; then
        if command -v open &>/dev/null; then
            open "http://localhost:$PORT" 2>/dev/null || true
        elif command -v xdg-open &>/dev/null; then
            xdg-open "http://localhost:$PORT" 2>/dev/null || true
        fi
        ok "Dashboard open at http://localhost:$PORT"
    else
        warn "Could not start dashboard server — continuing without browser UI"
        SERVER_PID=""
    fi
}

stop_server() {
    [[ -n "$SERVER_PID" ]] && kill "$SERVER_PID" 2>/dev/null || true
}

push_update() {
    [[ -n "$SERVER_PID" ]] || return 0
    curl -s -X POST "http://localhost:$PORT/push" >/dev/null 2>&1 || true
}

trap stop_server EXIT

# ── UI ───────────────────────────────────────────────────────────────────────
hdr()  { printf '\n\033[1;34m── %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m  %s\n'  "$*"; }
inf()  { printf '  \033[90m·\033[0m  %s\n'  "$*"; }
die()  { printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }
warn() { printf '  \033[33m!\033[0m  %s\n'  "$*"; }

prompt() {
    # prompt VARNAME "Label" "default (blank=required)"
    local var="$1" label="$2" default="${3:-}"
    local stored; stored="$(get_val "$var")"
    if [[ -n "$stored" ]]; then printf '  %s: %s\n' "$label" "$stored"; return; fi
    [[ -n "$default" ]] && printf '  %s [%s]: ' "$label" "$default" || printf '  %s: ' "$label"
    local val; read -r val
    val="${val:-$default}"
    [[ -n "$val" ]] || die "$label is required"
    set_val "$var" "$val"
}

choose() {
    # choose VARNAME "Label" opt1 opt2 ... (first = default)
    local var="$1" label="$2"; shift 2
    local opts=("$@")
    local stored; stored="$(get_val "$var")"
    if [[ -n "$stored" ]]; then printf '  %s: %s\n' "$label" "$stored"; return; fi
    printf '  %s\n' "$label"
    local i=1
    for o in "${opts[@]}"; do printf '    %d) %s\n' "$i" "$o"; ((i++)); done
    printf '  Choice [1]: '; local val; read -r val; val="${val:-1}"
    local idx=$(( val - 1 ))
    [[ "$idx" -ge 0 && "$idx" -lt "${#opts[@]}" ]] || die "Invalid choice"
    set_val "$var" "${opts[$idx]}"
    printf '  → %s\n' "${opts[$idx]}"
}

# ── Build the step plan based on selected backends ───────────────────────────
init_plan() {
    local dashboard; dashboard="$(get_val dashboard)"
    local storage;   storage="$(get_val storage)"

    local ids="config,prereqs"
    local labels="Configuration,Prerequisites"

    if [[ "$dashboard" == cloudflare ]]; then
        ids="$ids,cf_login,create_kv_r2,deploy_dashboard"
        labels="$labels,Cloudflare login,Create KV + R2 bucket,Deploy dashboard worker"
    elif [[ "$dashboard" == github-pages ]]; then
        ids="$ids,ghpages_dashboard"
        labels="$labels,Configure GitHub Pages dashboard"
    fi

    if [[ "$storage" == turso ]]; then
        ids="$ids,turso_login,create_db,deploy_turso"
        labels="$labels,Turso login,Create Turso database,Deploy storage worker"
    fi

    if [[ "$dashboard" == github-pages || "$storage" == turso ]]; then
        ids="$ids,gh_login"
        labels="$labels,GitHub login"
    fi

    ids="$ids,write_files"
    labels="$labels,Write files"

    write_plan "$ids" $labels
}

# ── Write live yaml draft (called after config and after each deploy) ─────────
update_yaml() {
    local provider; provider="$(get_val provider)"
    local org;      org="$(get_val org)"
    local pipeline; pipeline="$(get_val pipeline)"
    local dashboard; dashboard="$(get_val dashboard)"
    local storage;   storage="$(get_val storage)"

    local y=""
    [[ -n "$org" ]] && y="${y}org: ${org}"$'\n'
    y="${y}build:"$'\n'
    y="${y}  provider: ${provider}"$'\n'
    local jv; jv="$(get_val java_version)"
    local nv; nv="$(get_val node_version)"
    [[ -n "$jv" ]] && y="${y}  java-version: '${jv}'"$'\n'
    [[ -n "$nv" ]] && y="${y}  node-version: '${nv}'"$'\n'
    [[ "$pipeline" == yes ]] && y="${y}"$'\npipeline: pipeline.yaml\n'

    if [[ "$dashboard" == cloudflare ]]; then
        local du; du="$(get_val dashboard_url)"
        y="${y}"$'\ndashboard:\n'
        y="${y}  backend: cloudflare"$'\n'
        y="${y}  url: ${du:-(deploying...)}"$'\n'
        y="${y}  token-secret: CI_DASHBOARD_TOKEN"$'\n'
    elif [[ "$dashboard" == github-pages ]]; then
        local gr; gr="$(get_val github_repo)"
        y="${y}"$'\ndashboard:\n'
        y="${y}  backend: github-pages"$'\n'
        y="${y}  repo: ${gr}"$'\n'
    fi

    if [[ "$storage" == turso ]]; then
        local tu; tu="$(get_val turso_worker_url)"
        y="${y}"$'\nstorage:\n'
        y="${y}  backend: turso"$'\n'
        y="${y}  url: ${tu:-(deploying...)}"$'\n'
        y="${y}  token-secret: TURSO_TOKEN"$'\n'
        y="${y}"$'\nhealth:\n'
        y="${y}  window: 7"$'\n'
    fi

    set_yaml "$y"
}

# ── Phase 1: Config questions ────────────────────────────────────────────────
collect_config() {
    is_done config && {
        ok "Config: $(get_val provider) · dashboard: $(get_val dashboard) · storage: $(get_val storage)"
        return
    }
    hdr "Configuration"

    printf '\n  Build provider:\n'
    printf '    1) maven   — Java/Kotlin with Maven\n'
    printf '    2) npm     — JavaScript/TypeScript\n'
    printf '    3) gradle  — Java/Kotlin with Gradle\n'
    printf '    4) rust    — Rust with Cargo\n'
    printf '    5) dotnet  — C#/F# with NuGet\n'
    printf '    6) custom  — your own build commands\n'
    printf '  Choice [1]: '
    local pv; read -r pv; pv="${pv:-1}"
    case "$pv" in
      1|maven)   set_val provider maven ;;
      2|npm)     set_val provider npm   ;;
      3|gradle)  set_val provider gradle ;;
      4|rust)    set_val provider rust  ;;
      5|dotnet)  set_val provider dotnet ;;
      6|custom)  set_val provider custom ;;
      *) set_val provider "$pv" ;;
    esac
    ok "Provider: $(get_val provider)"

    printf '\n  GitHub org name (blank for single-repo): '
    local org; read -r org; set_val org "$org"

    local prov; prov="$(get_val provider)"
    case "$prov" in
      maven|gradle) prompt java_version "Java version" "22" ;;
      npm)          prompt node_version "Node version" "22" ;;
    esac

    printf '\n  Multi-repo pipeline? (requires pipeline.yaml) [yes/no, default no]: '
    local pl; read -r pl; pl="${pl:-no}"
    set_val pipeline "$pl"

    printf '\n  Dashboard (live CI progress):\n'
    printf '    1) none         — no dashboard\n'
    printf '    2) cloudflare   — Cloudflare Worker, zero-cost on free tier\n'
    printf '    3) github-pages — static JSON on gh-pages branch\n'
    printf '  Choice [1]: '
    local dc; read -r dc; dc="${dc:-1}"
    case "$dc" in
      1|none)         set_val dashboard none ;;
      2|cloudflare)   set_val dashboard cloudflare ;;
      3|github-pages) set_val dashboard github-pages ;;
      *) set_val dashboard none ;;
    esac
    ok "Dashboard: $(get_val dashboard)"

    printf '\n  Storage (build history, flaky tests, DORA metrics):\n'
    printf '    1) none   — no storage\n'
    printf '    2) turso  — Turso serverless SQLite, zero-cost on free tier\n'
    printf '  Choice [1]: '
    local sc; read -r sc; sc="${sc:-1}"
    case "$sc" in
      1|none)  set_val storage none ;;
      2|turso) set_val storage turso ;;
      *) set_val storage none ;;
    esac
    ok "Storage: $(get_val storage)"

    mark_done config
    set_detail config "$(printf 'Provider: %s\nOrg: %s\nDashboard: %s\nStorage: %s\nPipeline: %s' \
        "$(get_val provider)" "$(get_val org)" "$(get_val dashboard)" "$(get_val storage)" "$(get_val pipeline)")"
}

# ── Ask for GitHub repo (needed if any backend uses gh/secrets) ──────────────
collect_github_config() {
    local dashboard; dashboard="$(get_val dashboard)"
    local storage;   storage="$(get_val storage)"
    [[ "$dashboard" == cloudflare || "$dashboard" == github-pages || "$storage" == turso ]] || return 0
    prompt github_repo "GitHub repo (org/repo, e.g. acme/myrepo)" ""
    prompt workflow_name "Workflow name" "reactor.yml"
}

# ── Prereqs ──────────────────────────────────────────────────────────────────
step_prereqs() {
    is_done prereqs && { ok "Prerequisites: OK"; return; }
    mark_active prereqs
    hdr "Prerequisites"
    local out="" missing=0

    for cmd in wrangler turso; do
        if command -v "$cmd" &>/dev/null; then
            out="${out}✓ $cmd found\n"
            ok "$cmd"
        else
            out="${out}✗ $cmd not found\n"
            warn "$cmd not found"
            missing=1
        fi
    done

    if command -v gh &>/dev/null; then
        out="${out}✓ gh found\n"; ok "gh (will set GitHub secrets automatically)"
        set_val gh_available yes
    else
        out="${out}· gh not found — will print secrets for manual entry\n"
        inf "gh not found — will print secrets for manual entry"
        set_val gh_available no
    fi

    set_detail prereqs "$(printf '%b' "$out")"
    [[ "$missing" -eq 0 ]] || { mark_failed prereqs; die "Install missing tools and re-run"; }
    mark_done prereqs
}

# ── Cloudflare login ─────────────────────────────────────────────────────────
step_cf_login() {
    is_done cf_login && { ok "Cloudflare: authenticated"; return; }
    mark_active cf_login
    hdr "Cloudflare login"
    local out
    if wrangler whoami &>/dev/null 2>&1; then
        out="$(wrangler whoami 2>&1)"
        ok "Already authenticated"
    else
        inf "Opening browser — approve the OAuth request..."
        wrangler login
        out="$(wrangler whoami 2>&1)"
        ok "Authenticated"
    fi
    set_detail cf_login "$out"
    mark_done cf_login
}

# ── Turso login ──────────────────────────────────────────────────────────────
step_turso_login() {
    is_done turso_login && { ok "Turso: authenticated"; return; }
    mark_active turso_login
    hdr "Turso login"
    local out
    if turso auth status &>/dev/null 2>&1; then
        out="$(turso auth status 2>&1)"
        ok "Already authenticated"
    else
        inf "Opening browser — approve the OAuth request..."
        turso auth login
        out="$(turso auth status 2>&1)"
        ok "Authenticated"
    fi
    set_detail turso_login "$out"
    mark_done turso_login
}

# ── GitHub login ─────────────────────────────────────────────────────────────
step_gh_login() {
    [[ "$(get_val gh_available)" == yes ]] || return 0
    is_done gh_login && { ok "GitHub: authenticated"; return; }
    mark_active gh_login
    hdr "GitHub login"
    if gh auth status &>/dev/null 2>&1; then
        ok "Already authenticated"
    else
        inf "Follow the prompts to authenticate..."
        gh auth login
        ok "Authenticated"
    fi
    local out; out="$(gh auth status 2>&1)"
    set_detail gh_login "$out"
    mark_done gh_login
}

# ── Cloudflare dashboard: KV + R2 + deploy ──────────────────────────────────
step_cloudflare_dashboard() {
    is_done create_kv_r2 || {
        mark_active create_kv_r2
        hdr "Create KV namespace + R2 bucket"
        local out=""

        # KV namespace (idempotent)
        local kv_id
        kv_id="$(wrangler kv namespace list --json 2>/dev/null | python3 -c "
import sys, json
try:
    ns = json.load(sys.stdin)
    hits = [x for x in ns if x.get('title','') == 'overunity-ci-dashboard-KV']
    print(hits[0]['id'] if hits else '')
except Exception: print('')
" 2>/dev/null || true)"

        if [[ -z "$kv_id" ]]; then
            local kv_out
            kv_out="$(wrangler kv namespace create "KV" --config "$DASHBOARD_WORKER/wrangler.toml" --json 2>/dev/null)"
            kv_id="$(printf '%s' "$kv_out" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")"
            out="${out}Created KV namespace: $kv_id\n"
        else
            out="${out}KV namespace already exists: $kv_id\n"
        fi
        set_val kv_id "$kv_id"
        ok "KV namespace: $kv_id"

        python3 /tmp/overunity_patch.py "$DASHBOARD_WORKER/wrangler.toml" "REPLACE_WITH_YOUR_KV_NAMESPACE_ID" "$kv_id"
        out="${out}Patched dashboard wrangler.toml with KV ID\n"

        # R2 bucket (idempotent)
        local bucket_exists
        bucket_exists="$(wrangler r2 bucket list --json 2>/dev/null | python3 -c "
import sys, json
try:
    bs = json.load(sys.stdin)
    print('yes' if 'overunity-dashboard-history' in [b['name'] for b in bs] else 'no')
except Exception: print('no')
" 2>/dev/null || true)"

        if [[ "$bucket_exists" != yes ]]; then
            wrangler r2 bucket create "overunity-dashboard-history" 2>&1 | { out="${out}$(cat)\n" || true; }
            ok "R2 bucket created"
        else
            ok "R2 bucket already exists"
            out="${out}R2 bucket already exists\n"
        fi

        set_detail create_kv_r2 "$(printf '%b' "$out")"
        mark_done create_kv_r2
    }

    is_done deploy_dashboard && { ok "Dashboard worker: deployed ($(get_val dashboard_url))"; return; }
    mark_active deploy_dashboard
    hdr "Deploy dashboard worker"
    local repo wf
    repo="$(get_val github_repo)"
    wf="$(get_val workflow_name)"

    local deploy_out
    deploy_out="$(wrangler deploy \
        --config "$DASHBOARD_WORKER/wrangler.toml" \
        --var "GITHUB_REPO:$repo" \
        --var "WORKFLOW_NAME:$wf" \
        --var "ORG_ID:default" 2>&1)"
    printf '%s\n' "$deploy_out"

    local du
    du="$(printf '%s' "$deploy_out" | grep -oE 'https://[a-z0-9._-]+\.workers\.dev' | head -1 || true)"
    [[ -n "$du" ]] && { set_val dashboard_url "$du"; ok "URL: $du"; } || warn "Could not detect worker URL"

    set_detail deploy_dashboard "$deploy_out"
    update_yaml
    mark_done deploy_dashboard
}

# ── GitHub Pages dashboard ───────────────────────────────────────────────────
step_ghpages_dashboard() {
    is_done ghpages_dashboard && { ok "GitHub Pages dashboard: configured"; return; }
    mark_active ghpages_dashboard
    hdr "GitHub Pages dashboard"
    local repo; repo="$(get_val github_repo)"
    local url="https://$(printf '%s' "$repo" | sed 's|/|.github.io/|')"
    set_val dashboard_url "$url"
    local out="Repo: $repo\nBranch: gh-pages\nDashboard URL: $url\n\nEnsure GitHub Pages is enabled:\n  Repo Settings → Pages → Deploy from branch: gh-pages"
    set_detail ghpages_dashboard "$(printf '%b' "$out")"
    warn "Enable GitHub Pages on $repo: Settings → Pages → Deploy from branch: gh-pages"
    update_yaml
    mark_done ghpages_dashboard
}

# ── Turso storage ────────────────────────────────────────────────────────────
step_turso_storage() {
    is_done create_db || {
        mark_active create_db
        hdr "Create Turso database"
        local db="overunity-storage" out=""

        if turso db show "$db" &>/dev/null 2>&1; then
            ok "Database '$db' already exists"
            out="Database '$db' already exists\n"
        else
            local create_out
            create_out="$(turso db create "$db" 2>&1)"
            printf '%s\n' "$create_out"
            out="$create_out\n"
            ok "Created '$db'"
        fi

        local db_url
        db_url="$(turso db show "$db" --url)"
        local tmp="${db_url#libsql://overunity-storage-}"
        local db_org="${tmp%.turso.io}"
        set_val db_url "$db_url"
        set_val db_org "$db_org"
        out="${out}URL: $db_url\nOrg: $db_org\n"
        ok "URL: $db_url"

        set_detail create_db "$(printf '%b' "$out")"
        mark_done create_db
    }

    is_done deploy_turso && { ok "Storage worker: deployed ($(get_val turso_worker_url))"; return; }
    mark_active deploy_turso
    hdr "Deploy storage worker"

    local db="overunity-storage"
    local db_url; db_url="$(get_val db_url)"
    local db_org; db_org="$(get_val db_org)"

    local deploy_out
    deploy_out="$(wrangler deploy \
        --config "$TURSO_WORKER/wrangler.toml" \
        --var "TURSO_URL:$db_url" \
        --var "TURSO_ORG:$db_org" \
        --var "TURSO_DB_NAME:$db" 2>&1)"
    printf '%s\n' "$deploy_out"

    local tu
    tu="$(printf '%s' "$deploy_out" | grep -oE 'https://[a-z0-9._-]+\.workers\.dev' | head -1 || true)"
    [[ -n "$tu" ]] && { set_val turso_worker_url "$tu"; ok "URL: $tu"; } || warn "Could not detect worker URL"

    local secrets_out=""

    local auth_tok
    auth_tok="$(turso db tokens create "$db" 2>&1)"
    printf '%s' "$auth_tok" | wrangler secret put TURSO_AUTH_TOKEN --config "$TURSO_WORKER/wrangler.toml" >/dev/null 2>&1
    ok "TURSO_AUTH_TOKEN set"
    secrets_out="${secrets_out}TURSO_AUTH_TOKEN: set\n"

    local plat_tok
    plat_tok="$(turso auth api-tokens mint overunity-platform 2>/dev/null || true)"
    if [[ -n "$plat_tok" ]]; then
        printf '%s' "$plat_tok" | wrangler secret put TURSO_PLATFORM_TOKEN --config "$TURSO_WORKER/wrangler.toml" >/dev/null 2>&1
        ok "TURSO_PLATFORM_TOKEN set"
        secrets_out="${secrets_out}TURSO_PLATFORM_TOKEN: set\n"
    fi

    local write_tok
    write_tok="$(openssl rand -hex 32)"
    printf '%s' "$write_tok" | wrangler secret put WRITE_TOKEN --config "$TURSO_WORKER/wrangler.toml" >/dev/null 2>&1
    ok "WRITE_TOKEN set on Cloudflare"
    secrets_out="${secrets_out}WRITE_TOKEN: set on Cloudflare\n"

    local repo; repo="$(get_val github_repo)"
    if [[ "$(get_val gh_available)" == yes ]]; then
        printf '%s' "$write_tok" | gh secret set TURSO_TOKEN --repo "$repo" >/dev/null 2>&1
        ok "TURSO_TOKEN set on GitHub ($repo)"
        secrets_out="${secrets_out}TURSO_TOKEN: set on GitHub ($repo)\n"
    else
        printf '\n  \033[33mManual action required:\033[0m\n'
        printf '  Settings → Secrets and variables → Actions → New repository secret\n\n'
        printf '    Name:  TURSO_TOKEN\n'
        printf '    Value: %s\n\n' "$write_tok"
        printf '  Press Enter once added...'
        read -r
        ok "TURSO_TOKEN recorded"
        secrets_out="${secrets_out}TURSO_TOKEN: set manually on GitHub\n"
    fi

    set_detail deploy_turso "$(printf '%b' "$deploy_out\n\nSecrets:\n$secrets_out")"
    update_yaml
    mark_done deploy_turso
}

# ── Write output files ───────────────────────────────────────────────────────
step_write_files() {
    is_done write_files && { ok "Files already written"; return; }
    mark_active write_files
    hdr "Writing files"
    local out=""

    # overunity.yaml
    local yaml; yaml="$(get_val yaml_draft 2>/dev/null || true)"
    # rebuild from state to get final values
    update_yaml
    yaml="$(python3 /tmp/overunity_state.py get "$STATE" yaml_draft 2>/dev/null || true)"
    # yaml_draft is in state vals — read it differently
    yaml="$(python3 -c "import json,os; d=json.load(open('$STATE')) if os.path.exists('$STATE') else {}; print(d.get('yaml_draft',''))")"

    if [[ -f overunity.yaml ]]; then
        warn "overunity.yaml already exists — writing overunity.yaml.new instead"
        printf '%s\n' "$yaml" > overunity.yaml.new
        out="${out}Wrote overunity.yaml.new (review and rename)\n"
        ok "Wrote overunity.yaml.new"
    else
        printf '%s\n' "$yaml" > overunity.yaml
        out="${out}Wrote overunity.yaml\n"
        ok "Wrote overunity.yaml"
    fi

    # .github/workflows/ci.yml
    local ci_file=".github/workflows/ci.yml"
    if [[ -f "$ci_file" ]]; then
        warn "$ci_file already exists — skipping"
        out="${out}$ci_file already exists — skipped\n"
    else
        mkdir -p .github/workflows
        local ci_yaml
        ci_yaml="$(cat << 'YAML'
name: CI
on:
  push:
    branches: [main]
  pull_request:
    branches: [main]
  workflow_dispatch:

jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    secrets: inherit
    with:
      config: overunity.yaml
YAML
)"
        printf '%s\n' "$ci_yaml" > "$ci_file"
        set_ci_yaml "$ci_yaml"
        out="${out}Wrote $ci_file\n"
        ok "Wrote $ci_file"
    fi

    local pipeline; pipeline="$(get_val pipeline)"
    if [[ "$pipeline" == yes ]]; then
        warn "Multi-repo selected — create pipeline.yaml describing your repo topology"
        inf "See: docs/pipeline-format.md"
        out="${out}\n⚠ pipeline.yaml needed — see docs/pipeline-format.md\n"
    fi

    set_detail write_files "$(printf '%b' "$out")"
    mark_done write_files
}

# ── Main ─────────────────────────────────────────────────────────────────────
printf '\n\033[1;37m  overunity setup\033[0m\n'
printf '  State: %s\n\n' "$STATE"

start_server

collect_config
collect_github_config
init_plan
update_yaml

step_prereqs
[[ "$(get_val dashboard)" == cloudflare   ]] && step_cf_login
[[ "$(get_val storage)"   == turso        ]] && step_turso_login
[[ "$(get_val dashboard)" == cloudflare   ]] && step_cloudflare_dashboard
[[ "$(get_val dashboard)" == github-pages ]] && step_ghpages_dashboard
[[ "$(get_val storage)"   == turso        ]] && step_turso_storage
[[ "$(get_val dashboard)" == github-pages || "$(get_val storage)" == turso ]] && step_gh_login
step_write_files

printf '\n\033[1;32m── Done!\033[0m\n\n'
printf 'Next steps:\n'
printf '  1. Commit overunity.yaml and .github/workflows/ci.yml\n'
printf '  2. Push — CI triggers automatically\n'
[[ "$(get_val storage)" == turso ]] && {
    local tu; tu="$(get_val turso_worker_url)"
    printf '  3. After first build: bash %s/verify-storage.sh %s\n' "$SCRIPT_DIR" "${tu:-(worker-url)}"
}
printf '\n'
printf '  Dashboard: http://localhost:%s (closing when you stop this script)\n\n' "$PORT"
printf 'Press Ctrl+C to exit.\n'
wait "$SERVER_PID" 2>/dev/null || true
