#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TURSO_WORKER="$SCRIPT_DIR/backends/turso/worker"
DASHBOARD_WORKER="$SCRIPT_DIR/backends/dashboard/cloudflare/worker"
STATE="${OVERUNITY_STATE_FILE:-.overunity-setup-state.json}"

# ── Python helpers ──────────────────────────────────────────────────────────
cat > /tmp/overunity_state.py << 'PYEOF'
import json, sys, os

def load(p):
    return json.load(open(p)) if os.path.exists(p) else {"steps": {}, "vals": {}}

def save(p, d):
    with open(p, 'w') as f:
        json.dump(d, f, indent=2)

cmd, path = sys.argv[1], sys.argv[2]
data = load(path)

if cmd == 'done':
    print('yes' if data['steps'].get(sys.argv[3]) == 'done' else 'no')
elif cmd == 'mark':
    data['steps'][sys.argv[3]] = 'done'
    save(path, data)
elif cmd == 'get':
    print(data['vals'].get(sys.argv[3], ''))
elif cmd == 'set':
    data['vals'][sys.argv[3]] = sys.argv[4]
    save(path, data)
PYEOF

cat > /tmp/overunity_patch_toml.py << 'PYEOF'
import sys
path, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
with open(path) as f:
    content = f.read()
if old in content:
    with open(path, 'w') as f:
        f.write(content.replace(old, new, 1))
PYEOF

# ── State helpers ───────────────────────────────────────────────────────────
is_done()   { [[ "$(python3 /tmp/overunity_state.py done "$STATE" "$1")" == yes ]]; }
mark_done() { python3 /tmp/overunity_state.py mark "$STATE" "$1"; }
get_val()   { python3 /tmp/overunity_state.py get  "$STATE" "$1"; }
set_val()   { python3 /tmp/overunity_state.py set  "$STATE" "$1" "$2"; }

# ── UI ──────────────────────────────────────────────────────────────────────
hdr() { printf '\n\033[1;34m── %s\033[0m\n' "$*"; }
ok()  { printf '  \033[32m✓\033[0m  %s\n'  "$*"; }
inf() { printf '  \033[90m·\033[0m  %s\n'  "$*"; }
die() { printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }

# ── Collect config (once, up front) ─────────────────────────────────────────
collect_config() {
    local repo wf
    repo="$(get_val github_repo)"
    wf="$(get_val workflow_name)"
    [[ -n "$repo" && -n "$wf" ]] && { ok "Repo: $repo  workflow: $wf"; return; }

    hdr "Configuration"
    if [[ -z "$repo" ]]; then
        printf '  GitHub repo (org/repo, e.g. acme/myrepo): '
        read -r repo
        [[ -n "$repo" ]] || die "GitHub repo is required"
        set_val github_repo "$repo"
    fi
    if [[ -z "$wf" ]]; then
        printf '  Workflow name [reactor.yml]: '
        read -r wf
        wf="${wf:-reactor.yml}"
        set_val workflow_name "$wf"
    fi
    ok "Repo: $repo  workflow: $wf"
}

# ── Step 1: Prerequisites ───────────────────────────────────────────────────
step_prereqs() {
    is_done prereqs && { ok "Prerequisites: OK"; return; }
    hdr "Step 1/8 — Prerequisites"
    command -v wrangler &>/dev/null || die "wrangler not found — run: npm install -g wrangler"
    command -v turso    &>/dev/null || die "turso not found — see https://docs.turso.tech/cli/installation"
    ok "wrangler"
    ok "turso"
    if command -v gh &>/dev/null; then
        ok "gh (GitHub CLI — will set TURSO_TOKEN automatically)"
        set_val gh_available yes
    else
        inf "gh not found — will print GitHub secret for manual entry"
        set_val gh_available no
    fi
    mark_done prereqs
}

# ── Step 2: Cloudflare login ─────────────────────────────────────────────────
step_cf_login() {
    is_done cf_login && { ok "Cloudflare: logged in"; return; }
    hdr "Step 2/8 — Cloudflare login"
    if wrangler whoami &>/dev/null 2>&1; then
        ok "Already authenticated"
    else
        wrangler login
        ok "Logged in"
    fi
    mark_done cf_login
}

# ── Step 3: Turso login ──────────────────────────────────────────────────────
step_turso_login() {
    is_done turso_login && { ok "Turso: logged in"; return; }
    hdr "Step 3/8 — Turso login"
    if turso auth status &>/dev/null 2>&1; then
        ok "Already authenticated"
    else
        turso auth login
        ok "Logged in"
    fi
    mark_done turso_login
}

# ── Step 4: GitHub login (optional) ─────────────────────────────────────────
step_gh_login() {
    [[ "$(get_val gh_available)" == yes ]] || return 0
    is_done gh_login && { ok "GitHub: logged in"; return; }
    hdr "Step 4/8 — GitHub login"
    if gh auth status &>/dev/null 2>&1; then
        ok "Already authenticated"
    else
        gh auth login
        ok "Logged in"
    fi
    mark_done gh_login
}

# ── Step 5: Turso database ───────────────────────────────────────────────────
step_create_db() {
    if is_done create_db; then
        ok "Turso database: $(get_val db_url)"
        return
    fi
    hdr "Step 5/8 — Turso database"
    local db="overunity-storage"

    if turso db show "$db" &>/dev/null 2>&1; then
        ok "Database '$db' already exists"
    else
        inf "Creating database..."
        turso db create "$db"
        ok "Created '$db'"
    fi

    local url
    url="$(turso db show "$db" --url)"

    # Org: strip db name prefix and .turso.io suffix from libsql URL
    # libsql://overunity-storage-ORGNAME.turso.io → ORGNAME
    local tmp="${url#libsql://overunity-storage-}"
    local org="${tmp%.turso.io}"

    set_val db_name "$db"
    set_val db_url  "$url"
    set_val db_org  "$org"
    ok "URL: $url"
    ok "Org: $org"
    mark_done create_db
}

# ── Step 6: Deploy Turso worker + all secrets ────────────────────────────────
step_deploy_turso() {
    is_done deploy_turso && { ok "Turso worker: deployed"; return; }
    hdr "Step 6/8 — Turso storage worker"
    local db_name db_url db_org
    db_name="$(get_val db_name)"
    db_url="$(get_val db_url)"
    db_org="$(get_val db_org)"

    inf "Deploying worker..."
    local deploy_out
    deploy_out="$(wrangler deploy \
        --config "$TURSO_WORKER/wrangler.toml" \
        --var "TURSO_URL:$db_url" \
        --var "TURSO_ORG:$db_org" \
        --var "TURSO_DB_NAME:$db_name" 2>&1)"
    printf '%s\n' "$deploy_out"

    local worker_url
    worker_url="$(printf '%s' "$deploy_out" | grep -oE 'https://[a-z0-9._-]+\.workers\.dev' | head -1 || true)"
    [[ -n "$worker_url" ]] && set_val turso_worker_url "$worker_url"
    ok "Worker deployed"

    inf "Setting TURSO_AUTH_TOKEN..."
    local auth_tok
    auth_tok="$(turso db tokens create "$db_name")"
    printf '%s' "$auth_tok" | wrangler secret put TURSO_AUTH_TOKEN \
        --config "$TURSO_WORKER/wrangler.toml"

    inf "Setting TURSO_PLATFORM_TOKEN (for database unarchive)..."
    local plat_tok
    plat_tok="$(turso auth api-tokens mint overunity-platform 2>/dev/null || true)"
    if [[ -n "$plat_tok" ]]; then
        printf '%s' "$plat_tok" | wrangler secret put TURSO_PLATFORM_TOKEN \
            --config "$TURSO_WORKER/wrangler.toml"
        ok "TURSO_PLATFORM_TOKEN set"
    else
        inf "Platform token unavailable — TURSO_PLATFORM_TOKEN skipped (unarchive disabled)"
    fi

    inf "Generating WRITE_TOKEN..."
    local write_tok
    write_tok="$(openssl rand -hex 32)"
    printf '%s' "$write_tok" | wrangler secret put WRITE_TOKEN \
        --config "$TURSO_WORKER/wrangler.toml"
    ok "WRITE_TOKEN set on Cloudflare"

    # GitHub secret must stay in sync with WRITE_TOKEN — set together or not at all
    local repo
    repo="$(get_val github_repo)"
    if [[ "$(get_val gh_available)" == yes ]]; then
        inf "Setting TURSO_TOKEN on $repo..."
        printf '%s' "$write_tok" | gh secret set TURSO_TOKEN --repo "$repo"
        ok "TURSO_TOKEN set on GitHub"
    else
        printf '\n  \033[33mManual action required:\033[0m\n'
        printf '  Add this secret: Settings → Secrets and variables → Actions\n\n'
        printf '    Name:  TURSO_TOKEN\n'
        printf '    Value: %s\n\n' "$write_tok"
        printf '  Press Enter once added...'
        read -r
        ok "GitHub secret recorded"
    fi

    mark_done deploy_turso
}

# ── Step 7: Dashboard KV namespace + R2 bucket ──────────────────────────────
step_kv_r2() {
    is_done kv_r2 && { ok "Dashboard KV + R2: configured"; return; }
    hdr "Step 7/8 — Dashboard KV namespace + R2 bucket"

    # Check for existing KV namespace (title: overunity-ci-dashboard-KV)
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
        kv_out="$(wrangler kv namespace create "KV" \
            --config "$DASHBOARD_WORKER/wrangler.toml" --json 2>/dev/null)"
        kv_id="$(printf '%s' "$kv_out" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")"
    fi
    ok "KV namespace: $kv_id"
    set_val kv_id "$kv_id"

    inf "Patching dashboard wrangler.toml..."
    python3 /tmp/overunity_patch_toml.py \
        "$DASHBOARD_WORKER/wrangler.toml" \
        "REPLACE_WITH_YOUR_KV_NAMESPACE_ID" \
        "$kv_id"
    ok "wrangler.toml updated with KV namespace ID"

    # R2 bucket (idempotent)
    local bucket_exists
    bucket_exists="$(wrangler r2 bucket list --json 2>/dev/null | python3 -c "
import sys, json
try:
    bs = json.load(sys.stdin)
    names = [b['name'] for b in bs]
    print('yes' if 'overunity-dashboard-history' in names else 'no')
except Exception:
    print('no')
" 2>/dev/null || true)"

    if [[ "$bucket_exists" == yes ]]; then
        ok "R2 bucket already exists"
    else
        inf "Creating R2 bucket..."
        wrangler r2 bucket create "overunity-dashboard-history"
        ok "R2 bucket created"
    fi

    mark_done kv_r2
}

# ── Step 8: Dashboard worker ─────────────────────────────────────────────────
step_deploy_dashboard() {
    is_done deploy_dashboard && { ok "Dashboard worker: deployed"; return; }
    hdr "Step 8/8 — Dashboard worker"
    local repo wf
    repo="$(get_val github_repo)"
    wf="$(get_val workflow_name)"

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
    [[ -n "$dashboard_url" ]] && set_val dashboard_url "$dashboard_url"
    ok "Dashboard worker deployed"

    mark_done deploy_dashboard
}

# ── Verify ───────────────────────────────────────────────────────────────────
step_verify() {
    hdr "Verifying"
    local turso_url dashboard_url status
    turso_url="$(get_val turso_worker_url)"
    dashboard_url="$(get_val dashboard_url)"

    if [[ -n "$turso_url" ]]; then
        status="$(curl -s -o /dev/null -w '%{http_code}' "$turso_url/health" 2>/dev/null || true)"
        if [[ "$status" == "200" ]]; then
            ok "Turso worker healthy — $turso_url"
        else
            inf "Turso worker returned $status (may still be propagating)"
        fi
    fi

    if [[ -n "$dashboard_url" ]]; then
        status="$(curl -s -o /dev/null -w '%{http_code}' "$dashboard_url/health" 2>/dev/null || true)"
        if [[ "$status" == "200" ]]; then
            ok "Dashboard worker healthy — $dashboard_url"
        else
            inf "Dashboard worker returned $status (may still be propagating)"
        fi
    fi
}

# ── Print overunity.yaml snippet ─────────────────────────────────────────────
print_yaml() {
    local turso_url
    turso_url="$(get_val turso_worker_url)"
    [[ -z "$turso_url" ]] && turso_url="<turso-worker-url>"

    printf '\n\033[1;32m── Setup complete!\033[0m\n\n'
    printf 'Add to your overunity.yaml:\n\n'
    printf '    storage:\n'
    printf '      backend: turso\n'
    printf '      url: %s\n' "$turso_url"
    printf '      token-secret: TURSO_TOKEN\n\n'
    printf 'After your first build:\n'
    printf '    bash %s/verify-storage.sh %s\n\n' "$SCRIPT_DIR" "$turso_url"
}

# ── Main ─────────────────────────────────────────────────────────────────────
printf '\n\033[1;37m  overunity setup\033[0m\n'
printf '  State: %s\n' "$STATE"
printf '  Re-run to resume from any point.\n'

collect_config
step_prereqs
step_cf_login
step_turso_login
step_gh_login
step_create_db
step_deploy_turso
step_kv_r2
step_deploy_dashboard
step_verify
print_yaml
