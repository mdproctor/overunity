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
| `r2-mirror` | Google Maven Central mirror (default) + optional self-hosted Cloudflare Worker | Free | Google: none. Worker: `./r2-mirror/worker/` |
| `none` | No-op | — | None |

Default mirror is Google's official Maven Central pull-through cache
(`maven-central.storage.googleapis.com`). Zero setup, no rate limits.

Maven Central blocks Cloudflare Worker egress IPs (HTTP 403), so the
Worker cannot act as a transparent proxy. If you deploy the Worker, it
operates as a pre-seeded artifact store — populated from GitHub Actions
runners, never contacting Central directly. Configure via `build.maven-mirror`
in `overunity.yaml`.
