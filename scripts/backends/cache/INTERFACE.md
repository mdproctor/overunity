# Cache Backend Interface

Each backend is a folder under `backends/cache/` containing a `backend.sh`
that exports shell functions. The orchestration layer sources the backend:

```bash
source "scripts/backends/cache/${OVERUNITY_CACHE_BACKEND}/backend.sh"
```

## Required Functions

| Function | Args | Returns | Purpose |
|----------|------|---------|---------|
| `cache_check` | — | exit code | Verify backend is reachable |
| `cache_url` | — | stdout | Return the mirror URL for settings.xml generation |

## Adding a New Backend

1. Create `backends/cache/<name>/backend.sh`
2. Implement all functions from the table above
3. Users select it with `build.cache-backend: <name>` in `overunity.yaml`

## Existing Backends

| Backend | Method | Cost | Infrastructure |
|---------|--------|------|---------------|
| `r2-mirror` | Cloudflare R2 caching proxy | Free tier | Worker in `./r2-mirror/worker/` |
| `none` | No-op | — | None |
