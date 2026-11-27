# Publish Backend Interface

Each backend is a folder under `backends/publish/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

```bash
source "scripts/backends/publish/${OVERUNITY_PUBLISH_TARGET}/backend.sh"
```

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `publish_upload` | `key local_path` | — | Upload a single file to the target |
| `publish_finalize` | — | — | Post-upload hook (e.g. git push, index generation) |
| `publish_check` | — | exit code | Verify backend is configured and accessible |

## Adding a New Backend

1. Create `backends/publish/<name>/backend.sh`
2. Implement all functions from the table above
3. Users select it with `publish.target: <name>` in `overunity.yaml`
4. If the backend needs deployable infrastructure (a worker, a bucket),
   put it in the same folder.

## Environment

Backends can read these env vars set by the orchestration layer:

- `OVERUNITY_PUBLISH_URL` — from `publish.url` in overunity.yaml
- `OVERUNITY_PUBLISH_REPO` — from `publish.repo` in overunity.yaml
- `GH_TOKEN` / `GITHUB_TOKEN` — for authenticated operations

## Existing Backends

| Backend | Method | Cost | Infrastructure |
|---------|--------|------|---------------|
| `github-pages` | Orphan push to repo | Free | None — uses any GitHub repo |
| `r2` | PUT to Cloudflare R2 | Free tier | Worker in `./r2/worker/` |
| `none` | No-op | — | None |
