# Add a live CI dashboard

A dashboard shows build progress in real time — per-repo status, phase
timing, test counts, and health score. Two backends are available;
choose based on your infrastructure preference.

## Option A — Cloudflare Worker (live updates during builds)

Updates as each pipeline phase completes (~1s latency). Requires a free
Cloudflare account.

The setup wizard handles deployment automatically:

```bash
bash scripts/setup.sh
# Select "cloudflare" when asked about dashboard
```

Or manually — deploy the Worker, then add to `overunity.yaml`:

```yaml
dashboard:
  backend: cloudflare
  url: https://your-ci-dashboard.workers.dev
  token-secret: CI_DASHBOARD_TOKEN
```

Add `CI_DASHBOARD_TOKEN` as a GitHub Actions secret (the write token
you set during Worker deployment).

## Option B — GitHub Pages (no external infrastructure)

Updates after each build completes. No sign-up required — just a
second GitHub repo to hold the dashboard data.

```yaml
dashboard:
  backend: github-pages
  repo: yourorg/ci-dashboard    # create this repo first
```

Enable Pages on that repo: Settings → Pages → Deploy from branch → `gh-pages`.

## Verifying

After your next build, the dashboard URL in your config should show
build progress. For Cloudflare, check `GET /health` returns 200.

## Full backend options

See [../reference/backends.md](../reference/backends.md) for complete
Cloudflare and GitHub Pages configuration, counter sparklines, and
event subscriptions.
