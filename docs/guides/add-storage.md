# Add build history and analytics

Storage unlocks: build history, DORA metrics (lead time, change failure
rate, deployment frequency), flaky test tracking, healing effectiveness
trends, and the CI health score.

Backend: **Turso** serverless SQLite — free tier covers typical CI usage.

## Setup

The setup wizard handles everything automatically:

```bash
bash scripts/setup.sh
# Select "turso" when asked about storage
```

This creates the database, deploys the storage Worker, and sets the
required GitHub secret (`TURSO_TOKEN`).

## Manual setup

If you prefer the manual path, deploy the Turso Worker from
`scripts/backends/turso/worker/` using `wrangler deploy`, then add to
`overunity.yaml`:

```yaml
storage:
  backend: turso
  url: https://your-storage-worker.workers.dev
  token-secret: TURSO_TOKEN

health:
  window: 7    # days for health score calculation
```

Set `TURSO_TOKEN` as a GitHub Actions secret — it must match the
`WRITE_TOKEN` secret on the Cloudflare Worker.

## Verifying

After your first build following setup:

```bash
bash scripts/verify-storage.sh https://your-storage-worker.workers.dev
```

This checks /health, /storage/builds, /storage/dora-metrics, and
/storage/heal-stats.

## Full reference

See [../reference/backends.md](../reference/backends.md) for complete
Turso and storage configuration options.
