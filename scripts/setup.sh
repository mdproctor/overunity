#!/usr/bin/env bash
# overunity setup wizard
# Run:  bash scripts/setup.sh
# Or:   npx overunity setup
#
# Guides an LLM (or human) through first-time overunity configuration.
# Asks questions, deploys selected backends, writes overunity.yaml and
# .github/workflows/ci.yml. Re-run at any point to resume.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE="${OVERUNITY_STATE_FILE:-.overunity-setup-state.json}"
TURSO_WORKER="$SCRIPT_DIR/backends/turso/worker"
DASHBOARD_WORKER="$SCRIPT_DIR/backends/dashboard/cloudflare/worker"

# ── Python helpers (written to /tmp) ────────────────────────────────────────
cat > /tmp/overunity_state.py << 'PYEOF'
import json, sys, os

def load(p):
    return json.load(open(p)) if os.path.exists(p) else {"steps": {}, "vals": {}}

def save(p, d):
    with open(p, 'w') as f:
        json.dump(d, f, indent=2)

cmd, path = sys.argv[1], sys.argv[2]
data = load(path)

if cmd == 'done':    print('yes' if data['steps'].get(sys.argv[3]) == 'done' else 'no')
elif cmd == 'mark':  data['steps'][sys.argv[3]] = 'done'; save(path, data)
elif cmd == 'get':   print(data['vals'].get(sys.argv[3], ''))
elif cmd == 'set':   data['vals'][sys.argv[3]] = sys.argv[4]; save(path, data)
PYEOF

cat > /tmp/overunity_patch.py << 'PYEOF'
import sys
path, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
with open(path) as f:
    content = f.read()
if old in content:
    with open(path, 'w') as f:
        f.write(content.replace(old, new, 1))
PYEOF

is_done()   { [[ "$(python3 /tmp/overunity_state.py done "$STATE" "$1")" == yes ]]; }
mark_done() { python3 /tmp/overunity_state.py mark "$STATE" "$1"; }
get_val()   { python3 /tmp/overunity_state.py get  "$STATE" "$1"; }
set_val()   { python3 /tmp/overunity_state.py set  "$STATE" "$1" "$2"; }

# ── UI ──────────────────────────────────────────────────────────────────────
hdr()  { printf '\n\033[1;34m── %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m  %s\n'  "$*"; }
inf()  { printf '  \033[90m·\033[0m  %s\n'  "$*"; }
die()  { printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }
warn() { printf '  \033[33m!\033[0m  %s\n'  "$*"; }

prompt() {
    # prompt VARNAME "Display label" "default (blank = required)"
    local var="$1" label="$2" default="${3:-}"
    local stored val
    stored="$(get_val "$var")"
    if [[ -n "$stored" ]]; then
        printf '  %s: %s\n' "$label" "$stored"
        return
    fi
    if [[ -n "$default" ]]; then
        printf '  %s [%s]: ' "$label" "$default"
    else
        printf '  %s: ' "$label"
    fi
    read -r val
    val="${val:-$default}"
    [[ -n "$val" ]] || die "$label is required"
    set_val "$var" "$val"
}

choose() {
    # choose VARNAME "Display label" option1 option2 ... (first = default)
    local var="$1" label="$2"
    shift 2
    local options=("$@")
    local stored
    stored="$(get_val "$var")"
    if [[ -n "$stored" ]]; then
        printf '  %s: %s\n' "$label" "$stored"
        return
    fi
    printf '  %s [%s] (default: %s): ' "$label" "$(printf '%s/' "${options[@]}" | sed 's|/$||')" "${options[0]}"
    local val
    read -r val
    val="${val:-${options[0]}}"
    set_val "$var" "$val"
}

# ── Phase 1: Config questions (no side effects) ──────────────────────────────
collect_config() {
    is_done config && {
        ok "Build: $(get_val provider) · org: $(get_val org || printf '(single-repo)') · dashboard: $(get_val dashboard) · storage: $(get_val storage)"
        return
    }
    hdr "Configuration"

    # Build provider
    choose provider "Build provider" maven npm gradle rust dotnet custom

    # Org (optional for single-repo)
    printf '  GitHub org name (blank for single-repo): '
    local org_val
    read -r org_val
    set_val org "$org_val"

    # Toolchain version
    local prov
    prov="$(get_val provider)"
    case "$prov" in
        maven|gradle)
            prompt java_version "Java version" "22" ;;
        npm)
            prompt node_version "Node version" "22" ;;
    esac

    # Pipeline
    choose pipeline "Multi-repo pipeline" no yes

    # Dashboard
    choose dashboard "Dashboard" none cloudflare github-pages

    # Storage
    choose storage "Storage (build history + analytics)" none turso

    mark_done config

    printf '\n'
    ok "Provider: $(get_val provider)"
    local org; org="$(get_val org)"
    [[ -n "$org" ]] && ok "Org: $org" || ok "Single-repo (no org)"
    ok "Dashboard: $(get_val dashboard)"
    ok "Storage: $(get_val storage)"
}

# ── Phase 2: Authenticate selected backends ──────────────────────────────────
authenticate() {
    local dashboard storage
    dashboard="$(get_val dashboard)"
    storage="$(get_val storage)"

    # Cloudflare (dashboard: cloudflare)
    if [[ "$dashboard" == cloudflare ]]; then
        is_done cf_login && { ok "Cloudflare: authenticated"; } || {
            hdr "Cloudflare login"
            inf "A browser window will open — approve the OAuth request."
            if ! wrangler whoami &>/dev/null 2>&1; then
                wrangler login
            fi
            ok "Authenticated"
            mark_done cf_login
        }
    fi

    # Turso (storage: turso)
    if [[ "$storage" == turso ]]; then
        is_done turso_login && { ok "Turso: authenticated"; } || {
            hdr "Turso login"
            inf "A browser window will open — approve the OAuth request."
            if ! turso auth status &>/dev/null 2>&1; then
                turso auth login
            fi
            ok "Authenticated"
            mark_done turso_login
        }
    fi

    # GitHub CLI (always needed: set secrets, or github-pages backend)
    if [[ "$dashboard" == "github-pages" ]] || [[ "$storage" == turso ]]; then
        is_done gh_login && { ok "GitHub: authenticated"; } || {
            if command -v gh &>/dev/null; then
                hdr "GitHub login"
                if ! gh auth status &>/dev/null 2>&1; then
                    inf "A browser window will open — approve the OAuth request."
                    gh auth login
                fi
                ok "Authenticated"
                set_val gh_available yes
            else
                warn "gh CLI not found — will print secrets for manual entry"
                set_val gh_available no
            fi
            mark_done gh_login
        }
    fi
}

# ── Phase 3a: Cloudflare dashboard ──────────────────────────────────────────
setup_cloudflare_dashboard() {
    is_done cloudflare_dashboard && { ok "Cloudflare dashboard: deployed ($(get_val dashboard_url))"; return; }
    hdr "Cloudflare dashboard"

    local repo wf
    repo="$(get_val github_repo)"
    wf="$(get_val workflow_name)"

    # Create KV namespace
    local kv_id
    kv_id="$(wrangler kv namespace list --json 2>/dev/null | python3 -c "
import sys, json
try:
    ns = json.load(sys.stdin)
    hits = [x for x in ns if x.get('title', '') == 'overunity-ci-dashboard-KV']
    print(hits[0]['id'] if hits else '')
except Exception:
    print('')
" 2>/dev/null || true)"

    if [[ -z "$kv_id" ]]; then
        inf "Creating KV namespace..."
        local kv_out
        kv_out="$(wrangler kv namespace create "KV" --config "$DASHBOARD_WORKER/wrangler.toml" --json 2>/dev/null)"
        kv_id="$(printf '%s' "$kv_out" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")"
    fi
    ok "KV namespace: $kv_id"
    python3 /tmp/overunity_patch.py "$DASHBOARD_WORKER/wrangler.toml" "REPLACE_WITH_YOUR_KV_NAMESPACE_ID" "$kv_id"

    # Create R2 bucket
    local bucket_exists
    bucket_exists="$(wrangler r2 bucket list --json 2>/dev/null | python3 -c "
import sys, json
try:
    bs = json.load(sys.stdin)
    print('yes' if 'overunity-dashboard-history' in [b['name'] for b in bs] else 'no')
except Exception:
    print('no')
" 2>/dev/null || true)"
    if [[ "$bucket_exists" != yes ]]; then
        inf "Creating R2 bucket..."
        wrangler r2 bucket create "overunity-dashboard-history"
    fi
    ok "R2 bucket ready"

    # Deploy
    inf "Deploying dashboard worker..."
    local deploy_out
    deploy_out="$(wrangler deploy \
        --config "$DASHBOARD_WORKER/wrangler.toml" \
        --var "GITHUB_REPO:$repo" \
        --var "WORKFLOW_NAME:$wf" \
        --var "ORG_ID:default" 2>&1)"
    printf '%s\n' "$deploy_out"

    local dashboard_url
    dashboard_url="$(printf '%s' "$deploy_out" | grep -oE 'https://[a-z0-9._-]+\.workers\.dev' | head -1 || true)"
    [[ -n "$dashboard_url" ]] && set_val dashboard_url "$dashboard_url" || warn "Could not detect worker URL — check Cloudflare dashboard"
    ok "Dashboard worker deployed"

    mark_done cloudflare_dashboard
}

# ── Phase 3b: GitHub Pages dashboard ────────────────────────────────────────
setup_github_pages_dashboard() {
    is_done ghpages_dashboard && { ok "GitHub Pages dashboard: configured"; return; }
    hdr "GitHub Pages dashboard"
    local repo
    repo="$(get_val github_repo)"
    inf "Dashboard data will be written to the gh-pages branch of $repo"
    inf "Ensure GitHub Pages is enabled on that repo (Settings → Pages → Deploy from branch: gh-pages)"
    set_val dashboard_url "https://$(printf '%s' "$repo" | sed 's|/|.github.io/|')"
    ok "Dashboard URL: $(get_val dashboard_url)"
    mark_done ghpages_dashboard
}

# ── Phase 3c: Turso storage ──────────────────────────────────────────────────
setup_turso_storage() {
    is_done turso_storage && { ok "Turso storage: deployed ($(get_val turso_worker_url))"; return; }
    hdr "Turso storage"
    local db="overunity-storage"

    # Create database
    if turso db show "$db" &>/dev/null 2>&1; then
        ok "Database '$db' already exists"
    else
        inf "Creating database..."
        turso db create "$db"
        ok "Created '$db'"
    fi

    local db_url
    db_url="$(turso db show "$db" --url)"
    # Extract org from URL: libsql://overunity-storage-ORG.turso.io → ORG
    local tmp="${db_url#libsql://overunity-storage-}"
    local db_org="${tmp%.turso.io}"
    set_val db_url "$db_url"
    set_val db_org "$db_org"
    ok "Database URL: $db_url"

    # Deploy worker
    inf "Deploying storage worker..."
    local deploy_out
    deploy_out="$(wrangler deploy \
        --config "$TURSO_WORKER/wrangler.toml" \
        --var "TURSO_URL:$db_url" \
        --var "TURSO_ORG:$db_org" \
        --var "TURSO_DB_NAME:$db" 2>&1)"
    printf '%s\n' "$deploy_out"

    local worker_url
    worker_url="$(printf '%s' "$deploy_out" | grep -oE 'https://[a-z0-9._-]+\.workers\.dev' | head -1 || true)"
    [[ -n "$worker_url" ]] && set_val turso_worker_url "$worker_url"
    ok "Storage worker deployed"

    # Set Cloudflare secrets
    inf "Setting TURSO_AUTH_TOKEN..."
    local auth_tok
    auth_tok="$(turso db tokens create "$db")"
    printf '%s' "$auth_tok" | wrangler secret put TURSO_AUTH_TOKEN --config "$TURSO_WORKER/wrangler.toml"

    local plat_tok
    plat_tok="$(turso auth api-tokens mint overunity-platform 2>/dev/null || true)"
    if [[ -n "$plat_tok" ]]; then
        printf '%s' "$plat_tok" | wrangler secret put TURSO_PLATFORM_TOKEN --config "$TURSO_WORKER/wrangler.toml"
        ok "TURSO_PLATFORM_TOKEN set"
    fi

    inf "Generating WRITE_TOKEN..."
    local write_tok
    write_tok="$(openssl rand -hex 32)"
    printf '%s' "$write_tok" | wrangler secret put WRITE_TOKEN --config "$TURSO_WORKER/wrangler.toml"
    ok "WRITE_TOKEN set on Cloudflare"

    # Set GitHub secret — must stay in sync with WRITE_TOKEN
    local repo
    repo="$(get_val github_repo)"
    if [[ "$(get_val gh_available)" == yes ]]; then
        inf "Setting TURSO_TOKEN on GitHub repo $repo..."
        printf '%s' "$write_tok" | gh secret set TURSO_TOKEN --repo "$repo"
        ok "TURSO_TOKEN set on GitHub"
    else
        printf '\n  \033[33mManual action required:\033[0m\n'
        printf '  Settings → Secrets and variables → Actions → New repository secret\n\n'
        printf '    Name:  TURSO_TOKEN\n'
        printf '    Value: %s\n\n' "$write_tok"
        printf '  Press Enter once added...'
        read -r
        ok "TURSO_TOKEN recorded"
    fi

    mark_done turso_storage
}

# ── Phase 4: Write output files ──────────────────────────────────────────────
write_files() {
    is_done files_written && { ok "Files already written"; return; }
    hdr "Writing files"

    local provider org pipeline dashboard storage
    provider="$(get_val provider)"
    org="$(get_val org)"
    pipeline="$(get_val pipeline)"
    dashboard="$(get_val dashboard)"
    storage="$(get_val storage)"
    local github_repo wf
    github_repo="$(get_val github_repo)"
    wf="$(get_val workflow_name)"

    # ── overunity.yaml ──────────────────────────────────────────────────────
    local yaml=""

    [[ -n "$org" ]] && yaml="${yaml}org: ${org}"$'\n'

    yaml="${yaml}"$'build:\n'
    yaml="${yaml}  provider: ${provider}"$'\n'

    case "$provider" in
        maven|gradle)
            local jv; jv="$(get_val java_version)"
            [[ -n "$jv" ]] && yaml="${yaml}  java-version: '${jv}'"$'\n' ;;
        npm)
            local nv; nv="$(get_val node_version)"
            [[ -n "$nv" ]] && yaml="${yaml}  node-version: '${nv}'"$'\n' ;;
    esac

    if [[ "$pipeline" == yes ]]; then
        yaml="${yaml}"$'\npipeline: pipeline.yaml\n'
    fi

    if [[ "$dashboard" == cloudflare ]]; then
        local du; du="$(get_val dashboard_url)"
        yaml="${yaml}"$'\ndashboard:\n'
        yaml="${yaml}  backend: cloudflare"$'\n'
        [[ -n "$du" ]] && yaml="${yaml}  url: ${du}"$'\n'
        yaml="${yaml}  token-secret: CI_DASHBOARD_TOKEN"$'\n'
    elif [[ "$dashboard" == github-pages ]]; then
        yaml="${yaml}"$'\ndashboard:\n'
        yaml="${yaml}  backend: github-pages"$'\n'
        yaml="${yaml}  repo: ${github_repo}"$'\n'
    fi

    if [[ "$storage" == turso ]]; then
        local tu; tu="$(get_val turso_worker_url)"
        yaml="${yaml}"$'\nstorage:\n'
        yaml="${yaml}  backend: turso"$'\n'
        [[ -n "$tu" ]] && yaml="${yaml}  url: ${tu}"$'\n'
        yaml="${yaml}  token-secret: TURSO_TOKEN"$'\n'
        yaml="${yaml}"$'\nhealth:\n'
        yaml="${yaml}  window: 7"$'\n'
    fi

    if [[ -f overunity.yaml ]]; then
        warn "overunity.yaml already exists — writing to overunity.yaml.new"
        printf '%s' "$yaml" > overunity.yaml.new
        ok "Wrote overunity.yaml.new"
    else
        printf '%s' "$yaml" > overunity.yaml
        ok "Wrote overunity.yaml"
    fi

    # ── .github/workflows/ci.yml ────────────────────────────────────────────
    local ci_file=".github/workflows/ci.yml"
    if [[ -f "$ci_file" ]]; then
        warn "$ci_file already exists — skipping"
    else
        mkdir -p .github/workflows
        cat > "$ci_file" << YAML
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
        ok "Wrote $ci_file"
    fi

    if [[ "$pipeline" == yes ]]; then
        warn "Multi-repo selected — create pipeline.yaml describing your repo topology"
        inf "See: docs/pipeline-format.md"
    fi

    mark_done files_written
}

# ── Phase 5: Collect GitHub repo (needed for some backends) ─────────────────
collect_github_config() {
    local dashboard storage
    dashboard="$(get_val dashboard)"
    storage="$(get_val storage)"
    if [[ "$dashboard" == cloudflare || "$dashboard" == github-pages || "$storage" == turso ]]; then
        prompt github_repo "GitHub repo (org/repo)" ""
        prompt workflow_name "Workflow name" "reactor.yml"
    fi
}

# ── Main ─────────────────────────────────────────────────────────────────────
printf '\n\033[1;37m  overunity setup\033[0m\n'
printf '  State: %s   (re-run to resume)\n\n' "$STATE"

collect_config
collect_github_config
authenticate
[[ "$(get_val dashboard)" == cloudflare    ]] && setup_cloudflare_dashboard
[[ "$(get_val dashboard)" == github-pages  ]] && setup_github_pages_dashboard
[[ "$(get_val storage)"   == turso         ]] && setup_turso_storage
write_files

printf '\n\033[1;32m── Done!\033[0m\n\n'
printf 'Next steps:\n'
printf '  1. Commit overunity.yaml and .github/workflows/ci.yml\n'
printf '  2. Push — the CI workflow will trigger automatically\n'
[[ "$(get_val storage)" == turso ]] && printf '  3. After first build: bash %s/verify-storage.sh %s\n' "$SCRIPT_DIR" "$(get_val turso_worker_url)"
printf '\n'
