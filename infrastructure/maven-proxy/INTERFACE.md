# Maven Proxy — Operational Contract

Cloudflare Worker + R2 bucket proxying Maven Central.

## Purpose

Shared org-wide Maven artifact cache. Eliminates cold-start download
latency and Maven Central rate-limiting across all repos.

## Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | /health | Returns 200 "ok" |
| GET | /* | Proxy Maven Central with R2 caching |

## Authentication

HTTP Basic auth. Password is validated as the proxy token.
Username is ignored (use any value).

## Cache rules (from docs/cache-policy.md)

- `*SNAPSHOT*` paths → passthrough (never cached)
- `*maven-metadata.xml` paths → passthrough (never cached)
- All other paths → cache permanently in R2

## Secrets

| Secret | Purpose |
|--------|---------|
| `PROXY_TOKEN` | Bearer token for auth |

## Deployment

```bash
cd infrastructure/maven-proxy/worker
wrangler r2 bucket create maven-cache
wrangler secret put PROXY_TOKEN
wrangler deploy
```
