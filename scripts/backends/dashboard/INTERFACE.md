# Dashboard Backend Interface

Each backend is a folder under `backends/dashboard/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

```bash
source "scripts/backends/dashboard/${OVERUNITY_DASHBOARD_BACKEND}/backend.sh"
```

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `dashboard_read_progress` | — | JSON to stdout | Fetch current build state + history |
| `dashboard_write_progress` | `json_body` | — | Update full progress JSON |
| `dashboard_read_phase` | `phase_key` | JSON to stdout | Fetch a single phase file |
| `dashboard_write_phase` | `phase_key json_body` | — | Update a single phase file (parallel-safe) |
| `dashboard_write_phases` | `json_array` | — | Batch-update multiple phases (single request) |
| `dashboard_write_init` | `json_body` | — | Write init payload (may set ownership) |

## Adding a New Backend

1. Create `backends/dashboard/<name>/backend.sh`
2. Implement all functions from the table above
3. Users select it with `dashboard.backend: <name>` in `overunity.yaml`
4. If the backend needs deployable infrastructure (a worker, a server),
   put it in the same folder — everything for the backend is co-located.

## Environment

Backends can read these env vars set by the orchestration layer:

- `CI_DASHBOARD_URL` — from `dashboard.url` in overunity.yaml.
  For multi-topology deployments, includes the topology prefix
  (e.g. `https://worker.dev/t/casehub-all`). HTTP backends get
  topology scoping transparently via this URL.
- `CI_DASHBOARD_TOKEN` — from the secret named in `dashboard.token-secret`
- `GITHUB_RUN_ID` — current GitHub Actions run ID
- `OVERUNITY_TOPOLOGY_ID` — topology identifier for multi-topology scoping.
  Non-HTTP backends (GitHub Pages) should use this for directory/key
  scoping. Empty when not in a multi-topology deployment.

## Existing Backends

| Backend | Storage | Real-time | Cost | Infrastructure |
|---------|---------|-----------|------|---------------|
| `cloudflare` | KV namespace | Yes (15s cache) | Free tier | Worker in `./cloudflare/worker/` |
| `github-pages` | JSON in git repo | No (polling) | Free | None |
| `none` | — | — | — | None |
