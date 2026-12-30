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
elif cmd == 'get_yaml':
    print(data.get('yaml_draft', ''))
elif cmd == 'plan':
    # argv[3] = comma-sep step ids, argv[4] = JSON array of labels
    import json as _json
    ids = sys.argv[3].split(',')
    labels = _json.loads(sys.argv[4]) if len(sys.argv) > 4 else []
    data['step_order'] = ids
    data['step_labels'] = dict(zip(ids, labels))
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
set_yaml()    { python3 /tmp/overunity_state.py yaml     "$STATE" "$1"; push_update; }
get_yaml()    { python3 /tmp/overunity_state.py get_yaml "$STATE"; }
set_ci_yaml() { python3 /tmp/overunity_state.py ci_yaml  "$STATE" "$1"; push_update; }
write_plan()  { python3 /tmp/overunity_state.py plan     "$STATE" "$1" "$2"; push_update; }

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
    local labels='["Configuration","Prerequisites"'

    if [[ "$dashboard" == cloudflare ]]; then
        ids="$ids,cf_login,create_kv_r2,deploy_dashboard"
        labels="$labels,\"Cloudflare login\",\"Create KV + R2 bucket\",\"Deploy dashboard worker\""
    elif [[ "$dashboard" == github-pages ]]; then
        ids="$ids,ghpages_dashboard"
        labels="$labels,\"Configure GitHub Pages dashboard\""
    fi

    if [[ "$storage" == turso ]]; then
        ids="$ids,turso_login,create_db,deploy_turso"
        labels="$labels,\"Turso login\",\"Create Turso database\",\"Deploy storage worker\""
    fi

    if [[ "$dashboard" == github-pages || "$storage" == turso ]]; then
        ids="$ids,gh_login"
        labels="$labels,\"GitHub login\""
    fi

    local pipeline_mode; pipeline_mode="$(get_val pipeline)"
    local prov; prov="$(get_val provider)"
    if [[ "$pipeline_mode" == yes ]]; then
        ids="$ids,orchestration_config,create_repo,add_submodules"
        labels="$labels,\"Orchestration repo\",\"Create repo\",\"Add submodules\""
        if [[ "$prov" == maven || "$prov" == gradle ]]; then
            ids="$ids,slice_analysis"
            labels="$labels,\"Slice analysis\""
        fi
    fi

    ids="$ids,write_files"
    labels="$labels,\"Write files\"]"

    write_plan "$ids" "$labels"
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
    local ag; ag="$(get_val artifact_group)"
    [[ -n "$jv" ]] && y="${y}  java-version: '${jv}'"$'\n'
    [[ -n "$nv" ]] && y="${y}  node-version: '${nv}'"$'\n'
    [[ -n "$ag" ]] && y="${y}  artifact-group: ${ag}"$'\n'
    [[ "$pipeline" == yes ]] && y="${y}"$'\npipeline: docs/pipeline.yaml\n'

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
      maven|gradle)
        prompt java_version "Java version" "22"
        prompt artifact_group "Maven artifact group (e.g. org/kie or io/myorg, blank to skip)" ""
        ;;
      npm) prompt node_version "Node version" "22" ;;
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

# ── Collect orchestration repo details (multi-repo only) ─────────────────────
collect_orchestration_config() {
    [[ "$(get_val pipeline)" == yes ]] || return 0
    is_done orchestration_config && {
        ok "Orchestration repo: $(get_val orch_repo) → $(get_val local_path)"
        return
    }
    hdr "Orchestration repo"
    inf "This is the kie-all style repo that owns the pipeline config and submodules."

    prompt orch_repo "Orchestration repo (org/name, e.g. kie-overunity/kie-all)" ""
    prompt local_path "Local path for repo" "$HOME/$(get_val orch_repo | cut -d/ -f2)"

    printf '\n  Target repos (one per line, blank line to finish):\n'
    local stored_repos; stored_repos="$(get_val target_repos)"
    if [[ -n "$stored_repos" ]]; then
        printf '  Repos: %s\n' "$stored_repos"
    else
        local repos="" line
        while true; do
            printf '    > '
            read -r line
            [[ -z "$line" ]] && break
            repos="${repos}${line}"$'\n'
        done
        repos="${repos%$'\n'}"
        [[ -n "$repos" ]] || die "At least one repo is required"
        set_val target_repos "$repos"
        ok "Repos: $(printf '%s' "$repos" | tr '\n' ' ')"
    fi

    local target_org; target_org="$(get_val org)"
    printf '\n  Repo URLs will use: github.com/%s/<repo>\n' "$target_org"
    printf '  Press Enter to confirm or type a different base org: '
    local alt_org; read -r alt_org
    [[ -n "$alt_org" ]] && set_val repo_base_org "$alt_org" || set_val repo_base_org "$target_org"

    mark_done orchestration_config
}

# ── Create orchestration repo on GitHub and init locally ─────────────────────
step_create_repo() {
    [[ "$(get_val pipeline)" == yes ]] || return 0
    is_done create_repo && { ok "Orchestration repo: created"; return; }
    mark_active create_repo
    hdr "Create orchestration repo"

    local orch_repo; orch_repo="$(get_val orch_repo)"
    local local_path; local_path="$(get_val local_path)"
    local out=""

    # Create on GitHub
    if gh repo view "$orch_repo" &>/dev/null 2>&1; then
        ok "GitHub repo $orch_repo already exists"
        out="Repo $orch_repo already exists on GitHub\n"
    elif [[ "$(get_val gh_available)" == yes ]]; then
        gh repo create "$orch_repo" --public --description "Multi-repo CI orchestration via overunity"
        ok "Created github.com/$orch_repo"
        out="Created github.com/$orch_repo\n"
    else
        warn "gh not available — create the repo manually:"
        printf '\n    https://github.com/new  →  name: %s\n\n' "$(printf '%s' "$orch_repo" | cut -d/ -f2)"
        printf '  Press Enter once created...'
        read -r
        ok "Repo creation confirmed"
        out="Repo created manually\n"
    fi

    # Init locally
    if [[ -d "$local_path/.git" ]]; then
        ok "Local repo already exists at $local_path"
        out="${out}Local repo already exists at $local_path\n"
    else
        mkdir -p "$local_path"
        git -C "$local_path" init -q
        git -C "$local_path" remote add origin "https://github.com/${orch_repo}.git"
        ok "Initialized local repo at $local_path"
        out="${out}Initialized $local_path\n"
    fi

    set_detail create_repo "$(printf '%b' "$out")"
    mark_done create_repo
}

# ── Detect build provider from repo root files ───────────────────────────────
detect_repo_provider() {
    local dir="$1"
    if [[ -f "$dir/pnpm-workspace.yaml" ]]; then echo "pnpm"
    elif [[ -f "$dir/Cargo.toml" ]]; then echo "rust"
    elif [[ -f "$dir/build.gradle" || -f "$dir/build.gradle.kts" ]]; then echo "gradle"
    elif [[ -f "$dir/pom.xml" ]]; then echo "maven"
    elif [[ -f "$dir/package.json" ]]; then echo "npm"
    else echo ""
    fi
}

# ── Add target repos as git submodules ───────────────────────────────────────
step_add_submodules() {
    [[ "$(get_val pipeline)" == yes ]] || return 0
    is_done add_submodules && { ok "Submodules: added"; return; }
    mark_active add_submodules
    hdr "Add submodules"

    local local_path; local_path="$(get_val local_path)"
    local base_org; base_org="$(get_val repo_base_org)"
    local target_repos; target_repos="$(get_val target_repos)"
    local out=""

    while IFS= read -r repo; do
        [[ -z "$repo" ]] && continue
        local url="https://github.com/${base_org}/${repo}.git"
        if [[ -d "$local_path/$repo/.git" ]] || git -C "$local_path" submodule status "$repo" &>/dev/null 2>&1; then
            ok "Submodule $repo already added"
            out="${out}Submodule $repo already exists\n"
        else
            git -C "$local_path" submodule add "$url" "$repo" 2>&1 | { out="${out}$(cat)\n" || true; }
            ok "Added submodule: $repo → $url"
            out="${out}Added submodule $repo\n"
        fi
        # Detect and store provider for this repo
        local detected; detected="$(detect_repo_provider "$local_path/$repo")"
        if [[ -n "$detected" ]]; then
            set_val "repo_provider_$repo" "$detected"
            inf "  Detected provider for $repo: $detected"
        fi
    done <<< "$target_repos"

    set_detail add_submodules "$(printf '%b' "$out")"
    mark_done add_submodules
}

# ── Prereqs ──────────────────────────────────────────────────────────────────
step_prereqs() {
    is_done prereqs && { ok "Prerequisites: OK"; return; }
    mark_active prereqs
    hdr "Prerequisites"
    local out="" missing=0
    local dashboard; dashboard="$(get_val dashboard)"
    local storage;   storage="$(get_val storage)"

    # wrangler only needed for Cloudflare dashboard or Turso storage worker deployment
    if [[ "$dashboard" == cloudflare || "$storage" == turso ]]; then
        if command -v wrangler &>/dev/null; then
            out="${out}✓ wrangler found\n"; ok "wrangler"
        else
            out="${out}✗ wrangler not found\n"; warn "wrangler not found (required for $dashboard/$storage)"
            missing=1
        fi
    fi

    # turso CLI only needed for Turso storage setup
    if [[ "$storage" == turso ]]; then
        if command -v turso &>/dev/null; then
            out="${out}✓ turso found\n"; ok "turso"
        else
            out="${out}✗ turso not found\n"; warn "turso CLI not found (required for Turso storage)"
            missing=1
        fi
    fi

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
    if gh api user --jq .login &>/dev/null 2>&1; then
        ok "Already authenticated as $(gh api user --jq .login 2>/dev/null)"
    else
        inf "Follow the prompts to authenticate..."
        gh auth login
        ok "Authenticated"
    fi
    local out; out="$(gh auth status 2>&1)" || out="authenticated via GITHUB_TOKEN"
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

# ── Slice analysis (maven/gradle multi-repo only) ────────────────────────────
step_slice_analysis() {
    [[ "$(get_val pipeline)" == yes ]] || return 0
    local prov; prov="$(get_val provider)"
    [[ "$prov" == maven || "$prov" == gradle ]] || return 0
    is_done slice_analysis && { ok "Slice analysis: done"; return; }
    mark_active slice_analysis
    hdr "Slice analysis"

    local local_path; local_path="$(get_val local_path)"

    python3 -c "import yaml" 2>/dev/null || {
        warn "PyYAML not available — skipping slice analysis (pip install pyyaml to enable)"
        mark_done slice_analysis; return
    }

    local analysis_out
    analysis_out="$(cd "$local_path" && OVERUNITY_BUILD_PROVIDER="$prov" python3 "$SCRIPT_DIR/generate-slices.py" --dry-run --pipeline docs/pipeline.yaml --config overunity.yaml 2>&1)" || {
        warn "Slice analysis failed — keeping default slices: 4"
        mark_done slice_analysis; return
    }

    printf '%s\n' "$analysis_out"

    # Extract current slice count from pipeline.yaml
    local current_slices=4
    current_slices="$(python3 -c "
import yaml
with open('$local_path/docs/pipeline.yaml') as f:
    p = yaml.safe_load(f)
for lv in p.get('levels', []):
    if lv.get('slices'):
        print(lv['slices'])
        break
" 2>/dev/null || echo 4)"

    printf '\n  Adjust slice count? [%s]: ' "$current_slices"
    local new_slices; read -r new_slices; new_slices="${new_slices:-$current_slices}"

    if [[ "$new_slices" != "$current_slices" ]] && [[ "$new_slices" =~ ^[0-9]+$ ]]; then
        python3 /tmp/overunity_patch.py "$local_path/docs/pipeline.yaml" \
            "slices: $current_slices" "slices: $new_slices"
        ok "Updated to slices: $new_slices"
        # Show revised analysis
        cd "$local_path" && OVERUNITY_BUILD_PROVIDER="$prov" python3 "$SCRIPT_DIR/generate-slices.py" \
            --dry-run --pipeline docs/pipeline.yaml --config overunity.yaml 2>&1 || true
    else
        ok "Using slices: $current_slices"
    fi

    set_detail slice_analysis "$(printf '%b' "$analysis_out")"
    mark_done slice_analysis
}

# ── Write output files ───────────────────────────────────────────────────────
step_write_files() {
    is_done write_files && { ok "Files already written"; return; }
    mark_active write_files
    hdr "Writing files"
    local out=""

    # Build content first
    update_yaml
    local yaml; yaml="$(get_yaml)"
    local ci_yaml
    ci_yaml="$(cat << 'YAML'
name: CI
on:
  push:
    branches: [main]
  pull_request:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: write
  packages: read
  actions: write

jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
    secrets:
      GH_PAT: ${{ secrets.GH_PAT }}
      DASHBOARD_TOKEN: ${{ secrets.DASHBOARD_TOKEN }}
YAML
)"

    local pipeline; pipeline="$(get_val pipeline)"

    if [[ "$pipeline" == yes ]]; then
        # Multi-repo: write everything to the orchestration repo path
        local write_dir; write_dir="$(get_val local_path)"

        # overunity.yaml
        local orch_yaml="$write_dir/overunity.yaml"
        if [[ -f "$orch_yaml" ]]; then
            warn "overunity.yaml already exists in $write_dir — skipping"
            out="${out}overunity.yaml already exists — skipped\n"
        else
            printf '%s\n' "$yaml" > "$orch_yaml"
            ok "Wrote overunity.yaml"
            out="${out}Wrote overunity.yaml\n"
        fi

        # .github/workflows/ci.yml
        local orch_ci="$write_dir/.github/workflows/ci.yml"
        if [[ -f "$orch_ci" ]]; then
            warn "ci.yml already exists — skipping"
            out="${out}ci.yml already exists — skipped\n"
        else
            mkdir -p "$write_dir/.github/workflows"
            printf '%s\n' "$ci_yaml" > "$orch_ci"
            set_ci_yaml "$ci_yaml"
            ok "Wrote .github/workflows/ci.yml"
            out="${out}Wrote .github/workflows/ci.yml\n"
        fi

        # docs/pipeline.yaml
        local pipeline_file="$write_dir/docs/pipeline.yaml"
        if [[ -f "$pipeline_file" ]]; then
            warn "docs/pipeline.yaml already exists — skipping"
            out="${out}docs/pipeline.yaml already exists — skipped\n"
        else
            mkdir -p "$write_dir/docs"
            local target_repos; target_repos="$(get_val target_repos)"
            local global_prov; global_prov="$(get_val provider)"
            local pl_yaml="levels:"$'\n'
            local level_repos=""
            local level_provider=""
            local first_repo=1
            while IFS= read -r repo; do
                [[ -z "$repo" ]] && continue
                local rp; rp="$(get_val "repo_provider_$repo")"
                [[ -z "$rp" ]] && rp="$global_prov"
                if [[ $first_repo -eq 1 ]]; then
                    level_provider="${rp:-$global_prov}"
                    first_repo=0
                fi
                level_repos="${level_repos}    - ${repo}"$'\n'
            done <<< "$target_repos"
            # User pipeline levels start from L1 (L0 is reserved for base modules in prepare job)
            pl_yaml="${pl_yaml}  - id: L1"$'\n'
            [[ -n "$level_provider" && "$level_provider" != "$global_prov" ]] && pl_yaml="${pl_yaml}    provider: ${level_provider}"$'\n'
            # maven/gradle: repos + slices (for slice analysis); others: stacks
            if [[ "$level_provider" == "maven" || "$level_provider" == "gradle" ]]; then
                pl_yaml="${pl_yaml}    repos:"$'\n'
                pl_yaml="${pl_yaml}${level_repos}"
                pl_yaml="${pl_yaml}    slices: 4"$'\n'
            else
                pl_yaml="${pl_yaml}    stacks:"$'\n'
                pl_yaml="${pl_yaml}      - [$(printf '%s' "$target_repos" | tr '\n' ' ' | sed 's/ $//' | tr ' ' ',')]"$'\n'
                # Cross-provider: prompt for artifact-install configuration
                local ai_group; ai_group="$(get_val artifact_group)"
                if [[ -n "$ai_group" ]] && \
                   [[ "$global_prov" == "maven" || "$global_prov" == "gradle" ]] && \
                   [[ "$level_provider" == "pnpm" || "$level_provider" == "npm" ]]; then
                    warn "Cross-provider dependency detected: ${global_prov} L1 → ${level_provider} L2"
                    local ai_answer
                    printf '  Does your %s workspace wrap Maven artifacts from %s? (y/n): ' "$level_provider" "$ai_group"
                    read -r ai_answer
                    if [[ "$(echo "$ai_answer" | tr '[:upper:]' '[:lower:]')" == "y" ]]; then
                        local ai_target
                        printf '  Target path relative to workspace root (e.g. packages/my-pkg/dist/1st-party-m2/repository): '
                        read -r ai_target
                        pl_yaml="${pl_yaml}    artifact-install:"$'\n'
                        pl_yaml="${pl_yaml}      - filter: \"${ai_group}\""$'\n'
                        pl_yaml="${pl_yaml}        target: \"${ai_target}\""$'\n'
                    else
                        pl_yaml="${pl_yaml}    # artifact-install: Configure if this level needs Maven artifacts from L0"$'\n'
                        pl_yaml="${pl_yaml}    # artifact-install:"$'\n'
                        pl_yaml="${pl_yaml}    #   - filter: \"${ai_group}\""$'\n'
                        pl_yaml="${pl_yaml}    #     target: \"my-pnpm-repo/path/to/local-m2\""$'\n'
                    fi
                fi
            fi
            printf '%s\n' "$pl_yaml" > "$pipeline_file"
            ok "Wrote docs/pipeline.yaml"
            out="${out}Wrote docs/pipeline.yaml\n"
        fi

        # Commit and push
        git -C "$write_dir" add -A
        if git -C "$write_dir" diff --cached --quiet; then
            ok "Nothing new to commit"
            out="${out}Nothing new to commit\n"
        else
            git -C "$write_dir" commit -q -m "chore: bootstrap orchestration repo via overunity setup"
            ok "Committed"
            out="${out}Committed\n"
        fi
        if git -C "$write_dir" push -u origin main -q 2>/dev/null; then
            ok "Pushed to github.com/$(get_val orch_repo)"
            out="${out}Pushed\n"
        else
            warn "Push failed — run: git -C $write_dir push -u origin main"
            out="${out}Push failed — manual push needed\n"
        fi
        inf "Repo live at: https://github.com/$(get_val orch_repo)"

    else
        # Single-repo: write to cwd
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

        local ci_file=".github/workflows/ci.yml"
        if [[ -f "$ci_file" ]]; then
            warn "$ci_file already exists — skipping"
            out="${out}$ci_file already exists — skipped\n"
        else
            mkdir -p .github/workflows
            printf '%s\n' "$ci_yaml" > "$ci_file"
            set_ci_yaml "$ci_yaml"
            out="${out}Wrote $ci_file\n"
            ok "Wrote $ci_file"
        fi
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
collect_orchestration_config
init_plan
update_yaml

step_prereqs
[[ "$(get_val dashboard)" == cloudflare   ]] && step_cf_login
[[ "$(get_val storage)"   == turso        ]] && step_turso_login
[[ "$(get_val dashboard)" == cloudflare   ]] && step_cloudflare_dashboard
[[ "$(get_val dashboard)" == github-pages ]] && step_ghpages_dashboard
[[ "$(get_val storage)"   == turso        ]] && step_turso_storage
[[ "$(get_val dashboard)" == github-pages || "$(get_val storage)" == turso ]] && step_gh_login
[[ "$(get_val pipeline)"  == yes          ]] && step_create_repo
[[ "$(get_val pipeline)"  == yes          ]] && step_add_submodules
prov_val="$(get_val provider)"
[[ "$(get_val pipeline)" == yes && ( "$prov_val" == maven || "$prov_val" == gradle ) ]] && step_slice_analysis
step_write_files

printf '\n\033[1;32m── Done!\033[0m\n\n'
printf 'Next steps:\n'
if [[ "$(get_val pipeline)" == yes ]]; then
    printf '  1. CI is live — push to %s to trigger a build\n' "$(get_val local_path)"
    printf '  2. View repo: https://github.com/%s\n' "$(get_val orch_repo)"
else
    printf '  1. Commit overunity.yaml and .github/workflows/ci.yml\n'
    printf '  2. Push — CI triggers automatically\n'
fi
[[ "$(get_val storage)" == turso ]] && \
    printf '  3. After first build: bash %s/verify-storage.sh %s\n' \
        "$SCRIPT_DIR" "$(get_val turso_worker_url)"
printf '\n'
printf '  Required secret — set this before triggering a build:\n'
printf '    GH_PAT  (scopes: repo, workflow, read:packages)\n'
local _repo=""
if [[ "$(get_val pipeline)" == yes ]]; then
    _repo="$(get_val orch_repo)"
elif [[ -n "$(get_val github_repo)" ]]; then
    _repo="$(get_val github_repo)"
fi
if [[ "$(get_val gh_available)" == yes && -n "$_repo" ]]; then
    printf '    $ gh secret set GH_PAT --repo %s\n' "$_repo"
else
    printf '    Repo Settings → Secrets → Actions → New secret → Name: GH_PAT\n'
fi
printf '    Without it: GitHub Packages Maven downloads fail (403),\n'
printf '    cross-org workflows may not authenticate, and dashboard\n'
printf '    pushes to gh-pages may fail.\n'
printf '\n'
printf '  Dashboard: http://localhost:%s (closing when you stop this script)\n\n' "$PORT"
printf 'Press Ctrl+C to exit.\n'
wait "$SERVER_PID" 2>/dev/null || true
