# Turso Storage Backend

Overunity can store historical build data in [Turso](https://turso.tech) (a libSQL-based edge database) and surface it in the dashboard as DORA metrics, flaky test tracking, CI health scores, and self-healing stats.

This guide walks through the full setup. When complete, the dashboard panels (DORA Metrics, Flaky Tests, CI Health, Self-Healing) appear automatically after each build.

---

## Prerequisites

- A Turso account (free tier works; ≈500 builds/month fits comfortably)
- Cloudflare account (for the Turso worker)
- `wrangler` CLI installed: `npm install -g wrangler`
- `turso` CLI installed: `brew install tursodatabase/tap/turso` (mac) or see [docs.turso.tech](https://docs.turso.tech/cli)

---

## Step 1 — Create a Turso database

```bash
turso auth login
turso db create overunity-storage
turso db show overunity-storage   # note the URL
turso db tokens create overunity-storage  # note the auth token
```

---

## Step 2 — Create the schema

```bash
turso db shell overunity-storage < scripts/backends/turso/worker/schema.sql
```

If `schema.sql` does not exist yet, run the shell and paste the DDL from the Turso worker source (`src/index.js` — look for the `CREATE TABLE` statements in the init handler).

---

## Step 3 — Deploy the Turso worker

The Turso worker (`scripts/backends/turso/worker/`) is a Cloudflare Worker that exposes the storage API. It acts as an authenticated write gateway and an unauthenticated read API for the dashboard.

```bash
cd scripts/backends/turso/worker

# Set secrets (do this once per deployment):
npx wrangler secret put TURSO_AUTH_TOKEN   # from Step 1
npx wrangler secret put WRITE_TOKEN        # choose any strong random string — keep it; you'll use it in Step 5

# Edit wrangler.toml with your Turso URL and DB name from Step 1:
#   TURSO_URL = "https://<db-name>-<org>.turso.io"
#   TURSO_ORG = "<your-turso-org>"
#   TURSO_DB_NAME = "overunity-storage"

npx wrangler deploy
# Note the deployed URL: https://overunity-turso.<your-subdomain>.workers.dev
```

---

## Step 4 — Bind the dashboard worker to the Turso worker

Cloudflare Workers on the same account cannot call each other via `fetch()` — they must use **Service Bindings** instead.

Edit `scripts/backends/dashboard/cloudflare/worker/wrangler.toml` and add:

```toml
[[services]]
binding = "TURSO"
service = "overunity-turso"   # name of your deployed Turso worker from Step 3
```

Then redeploy the dashboard worker:

```bash
cd scripts/backends/dashboard/cloudflare/worker
npx wrangler deploy
```

The binding wires the workers together. The dashboard worker now proxies `GET /storage/*` requests to the Turso worker internally — no HTTP round-trip, no cross-origin issues.

---

## Step 5 — Set the GitHub secret in your consumer repo

In your consumer repository (the one calling `uses: mdproctor/overunity/.github/workflows/reactor.yml@main`), add a repository secret:

| Secret name | Value |
|---|---|
| `TURSO_TOKEN` | The `WRITE_TOKEN` you chose in Step 3 |

GitHub UI: **Settings → Secrets and variables → Actions → New repository secret**

---

## Step 6 — Configure overunity.yaml

Add to your `overunity.yaml`:

```yaml
storage:
  backend: turso
  url: https://overunity-turso.<your-subdomain>.workers.dev
  token-secret: TURSO_TOKEN   # name of the GitHub secret from Step 5
```

---

## Step 7 — Verify

After the next full build runs:

```bash
# Check builds table
curl https://overunity-turso.<your-subdomain>.workers.dev/storage/builds

# Should return an array with at least one entry.
# If empty, see Troubleshooting below.
```

Once data is in Turso, the dashboard panels appear automatically on the next page load.

---

## Troubleshooting

**Panels still hidden after builds:**

1. Check the Cloudflare Worker logs for the Turso worker — look for 401 (wrong token) or 400 (schema mismatch)
2. Verify `TURSO_TOKEN` in GitHub matches `WRITE_TOKEN` in the Turso worker
3. Run the verify script: `bash scripts/verify-storage.sh`

**401 Unauthorized from flush:**

The `TURSO_TOKEN` GitHub secret does not match the `WRITE_TOKEN` Cloudflare secret. Regenerate one and update the other to match.

**404 from Turso database:**

The database was archived (Turso free tier archives after inactivity). The worker auto-unarchives — wait 30s and retry. Set `TURSO_PLATFORM_TOKEN` secret on the worker to enable auto-unarchive.

**Dashboard worker returns `{}` or `error code: 1042` for storage endpoints:**

The `[[services]]` binding is missing or the dashboard worker hasn't been redeployed after adding it. Cloudflare Workers cannot call each other via `fetch()` on the same account — the binding is required. Add the `[[services]]` block to `wrangler.toml` and run `wrangler deploy`.

---

## Verify script

`scripts/verify-storage.sh` — run this to check end-to-end connectivity:

```bash
bash scripts/verify-storage.sh \
  --turso-url https://overunity-turso.<your-subdomain>.workers.dev \
  --dashboard-url https://<your-dashboard-worker>.workers.dev \
  --topology casehub-all
```
