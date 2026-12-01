# Dispatch Coordinator — Operational Contract

Cloudflare Worker + Durable Object for topology-aware cross-repo dispatch.

## Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | /health | Returns 200 "ok" |
| POST | /webhook | Receive build.success events (HMAC-signed) |
| PUT | /graph | Upload dependency graph JSON |
| GET | /graph | Retrieve current dependency graph |
| GET | /status | Show pending events and dispatch state |

## Authentication

Webhook requests verified via HMAC-SHA256 signature in
`X-Webhook-Signature` header using shared secret.

## Dispatch flow

1. Receive build.success event with `cascade: true`
2. Buffer in 30s time window (Durable Object alarm)
3. Look up dependency graph for children of published repos
4. Deduplicate: each child dispatched once per window
5. Cycle detection: refuse dispatch at generation > 8
6. Dispatch via GitHub API workflow_dispatch

## Secrets

| Secret | Purpose |
|--------|---------|
| `WEBHOOK_SECRET` | HMAC verification of incoming webhooks |
| `GITHUB_TOKEN` | GitHub API token for workflow dispatch (needs `actions:write`) |

## Deployment

```bash
cd infrastructure/dispatch-coordinator/worker
wrangler secret put WEBHOOK_SECRET
wrangler secret put GITHUB_TOKEN
wrangler deploy
```

## Graph upload

```bash
python3 scripts/extract-dep-graph.py --root /path/to/repos --org-group io.casehub --json | \
  curl -X PUT https://dispatch.casehub.workers.dev/graph \
    -H "Content-Type: application/json" -d @-
```
