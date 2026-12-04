# R2 Maven Cache Mirror — Design

**Issue:** #83
**Branch:** issue-083-r2-maven-cache-mirror
**Date:** 2026-12-04

## Problem

Maven Central rate-limits GitHub Actions runners (HTTP 429). Plugin
runtime dependencies like `surefire-junit-platform:3.5.6` are not
resolved by `dependency:go-offline` — they hit Central at test time.
When multiple runners resolve simultaneously, 429s fail builds. This
is the #2 recurring CI failure across the casehub ecosystem.

The warm dependency cache mitigates but doesn't prevent: cache misses
still hit Central, and `dependency:go-offline` pulls project SNAPSHOTs
from GitHub Packages into the warm cache (contamination).

## Solution

A Cloudflare Worker + R2 caching mirror for Maven Central, hosted by
the overunity project as shared infrastructure.

### Resolution order with mirror

```
1. ~/.m2/repository              ← local disk (warm cache)
   ↓ miss
2. maven-cache.overunity.workers.dev  ← R2 mirror (shared, no auth)
   ↓ miss
3. repo.maven.apache.org         ← Maven Central (upstream)
```

After the first build across any consumer, every third-party release
artifact is in R2. Maven Central is only hit for first-ever fetches.

## Architecture

### Worker (`scripts/backends/cache/r2-mirror/worker/`)

~40 lines. Structurally identical to the publish R2 Worker but with
fetch-on-miss logic.

Request flow:

```
GET /<maven-path>
  │
  ├─ path contains "SNAPSHOT"?
  │    → fetch from repo.maven.apache.org, return without storing
  │
  ├─ R2 lookup by path key
  │    → hit: return from R2 (immutable, Cache-Control: immutable)
  │
  └─ miss:
       → fetch from repo.maven.apache.org
       → non-200 response? return as-is (don't cache errors)
       → 200: store in R2, return to client
```

**Content types:** Reuse the existing `contentType()` function from the
publish Worker — it already handles `.pom`, `.jar`, `.xml`, `.sha1`,
`.sha256`, `.md5`, `.asc`.

**Cache-Control headers:**
- Releases: `public, max-age=86400, immutable` (same as publish Worker)
- SNAPSHOTs: not cached in R2; response carries Central's headers
- `maven-metadata.xml`: `public, max-age=300` (5 min — version
  discovery needs freshness)

**Auth:** No auth for reads. Maven Central is public; the mirror just
caches it. Cloudflare's built-in rate limiting handles abuse.

**R2 bucket:** `maven-cache` (separate from `overunity-packages`).

### Backend interface (`scripts/backends/cache/INTERFACE.md`)

New backend type with minimal interface:

```bash
cache_check()   # Verify backend is reachable (curl mirror URL)
                # Returns 0 on success, 1 on failure
cache_url()     # Return the mirror URL for settings.xml generation
                # Returns empty string if disabled
```

Implementations:
- `r2-mirror/backend.sh` — returns deployed Worker URL, checks connectivity
- `none/backend.sh` — no-op, returns empty URL

### settings.xml generation

Rename `configure-maven-proxy.py` → `configure-maven-settings.py`.
The script writes two independent elements based on its inputs:

1. **Mirror element (new, default):**
   ```xml
   <mirrors>
     <mirror>
       <id>overunity-mirror</id>
       <mirrorOf>central</mirrorOf>
       <url>https://maven-cache.overunity.workers.dev/</url>
     </mirror>
   </mirrors>
   ```
   Written when mirror URL is non-empty. Uses `<mirrorOf>central</mirrorOf>`
   to intercept all Central traffic including plugin resolution.

2. **Repository + profile (existing, opt-in):**
   ```xml
   <profiles>
     <profile>
       <id>overunity-proxy</id>
       <repositories>
         <repository>
           <id>overunity-proxy</id>
           <url>{proxy-url}</url>
           <releases><enabled>true</enabled></releases>
           <snapshots><enabled>false</enabled></snapshots>
         </repository>
       </repositories>
     </profile>
   </profiles>
   <activeProfiles>
     <activeProfile>overunity-proxy</activeProfile>
   </activeProfiles>
   ```
   Written when proxy URL is non-empty. Existing behavior, unchanged.

**Script interface change:**

```
# Before:
python3 configure-maven-proxy.py <settings.xml> <proxy-url> <token>

# After:
python3 configure-maven-settings.py <settings.xml> \
  --mirror-url <url>       # optional, writes <mirror>
  --proxy-url <url>        # optional, writes repository+profile
  --proxy-token <token>    # required when proxy-url is set
```

### reactor.yml changes

The "Configure Maven proxy" step in `warm-cache` broadens:

- **Condition:** runs when build provider is `maven` or `gradle` (always,
  since mirror defaults on)
- **Name:** "Configure Maven settings"
- **Inputs:** `maven-mirror` output (defaults to shared URL) and
  existing `maven-proxy` output
- **Calls:** `configure-maven-settings.py` with both URLs

The same configuration must happen in each `build-level` job — every
runner needs settings.xml configured, not just warm-cache. This is a
new step in the build-level job template, before `build-level.sh` runs.
It calls the same `configure-maven-settings.py` script with the same
outputs from `read-config`.

### Configuration

In `overunity.yaml` under `build:`:

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `maven-mirror` | string | `https://maven-cache.overunity.workers.dev/` | Mirror URL for Central caching. Set to `""` to disable. |
| `maven-proxy` | string | `""` | Org proxy URL (repository, not mirror). Existing, unchanged. |

`read-config.py` gains `OVERUNITY_MAVEN_MIRROR` with the hardcoded
default URL. Zero consumer config needed.

## Deployment

One-time setup for the overunity project:

```bash
npx wrangler r2 bucket create maven-cache
cd scripts/backends/cache/r2-mirror/worker && npx wrangler deploy
```

No consumer-side deployment. Consumers get the mirror automatically on
their next CI run after updating their overunity reference.

## Post-deploy simplification

Once the mirror is live and stable, the warm-cache job simplifies:

- Remove `dependency:go-offline` pre-population (mirror handles misses)
- Remove surefire retry loop (429s eliminated)
- Remove SNAPSHOT strip step (mirror never caches SNAPSHOTs)
- Warm cache becomes pure local-disk speed optimization

These are follow-up changes, not part of this issue.

## Testing

- **Worker unit test:** mock R2 binding, verify cache-hit, cache-miss,
  SNAPSHOT pass-through, error non-caching
- **configure-maven-settings.py:** test mirror-only, proxy-only, both,
  neither; verify XML output
- **Integration:** add test cases to `test-ci-scripts.py` for
  `read-config.py` parsing of `maven-mirror` with and without override
- **End-to-end:** dry run of reactor.yml with maven-mirror configured;
  verify settings.xml contains mirror element

## Impact

Permanently eliminates:
1. Surefire 429 failures (the #2 recurring CI problem)
2. Warm cache SNAPSHOT contamination (the #1 recurring CI problem — via
   the post-deploy simplification path)
3. Intermittent CDN resolution failures for any Maven Central artifact

## Files changed

| File | Change |
|------|--------|
| `scripts/backends/cache/INTERFACE.md` | New — cache backend interface |
| `scripts/backends/cache/r2-mirror/backend.sh` | New — R2 mirror backend |
| `scripts/backends/cache/r2-mirror/worker/` | New — Cloudflare Worker |
| `scripts/backends/cache/none/backend.sh` | New — no-op cache backend |
| `scripts/configure-maven-proxy.py` | Rename → `configure-maven-settings.py`, add mirror support |
| `scripts/read-config.py` | Add `maven-mirror` with default URL |
| `.github/workflows/reactor.yml` | Broaden maven settings step, add to build-level jobs |
| `docs/configuration.md` | Document `maven-mirror` key |
| `tests/test-ci-scripts.py` | Add maven-mirror config parsing tests |

## References

- Issue #83 — Maven Central caching mirror
- `scripts/backends/publish/r2/worker/src/index.js` — existing R2 Worker pattern
- `scripts/configure-maven-proxy.py` — existing settings.xml generation
- `scripts/read-config.py:88` — existing maven-proxy config parsing
- `.github/workflows/reactor.yml:260-270` — existing maven proxy step
- `scripts/providers/maven/provider.sh:90-104` — warm cache functions
- `docs/configuration.md:145` — existing maven-proxy documentation
