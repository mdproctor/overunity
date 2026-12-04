# Decisions — #83 R2 Maven Cache Mirror

## D1: Mirror vs repository for Central traffic interception

**Choice:** Mirror (`<mirror>` element in settings.xml) as the default mechanism
**Alternatives:**
- Repository only — existing maven-proxy approach; doesn't catch plugin runtime resolution (surefire-junit-platform etc.)
- Replace repository with mirror — breaking change for consumers using maven-proxy for org proxies
**Rationale:** Mirror intercepts all Central traffic including plugin resolution, which is the #1 source of 429s. Keeping both preserves backward compatibility — mirror is default, repository proxy is opt-in for org-specific needs.
**Trade-offs:** Two mechanisms to understand, but users only see the mirror (zero config)
**Sources:** Issue #83, Maven settings.xml documentation, configure-maven-proxy.py
**Exploration:** quick
**Status:** captured

## D2: Shared vs per-consumer Worker deployment

**Choice:** Shared overunity-hosted mirror (maven-cache.overunity.workers.dev)
**Alternatives:**
- Per-consumer deployment — each consumer deploys their own Worker; requires config and Cloudflare account
- Convention-based URL — derive from project-key; still requires consumer deployment
**Rationale:** Zero consumer setup. Cloudflare free tier handles the traffic. Consumers can override via maven-mirror config key if they want their own.
**Trade-offs:** Overunity project maintains the Worker; shared service availability affects all consumers
**Sources:** Cloudflare R2 free tier (10GB storage, 10M reads/month), existing publish/r2 Worker pattern
**Exploration:** quick
**Status:** captured

## D3: Auth model for mirror reads

**Choice:** Open reads, no auth
**Alternatives:**
- Read token per consumer — more control but defeats zero-config goal
**Rationale:** Maven Central is already public. The mirror just caches public artifacts. Cloudflare's built-in rate limiting protects against abuse.
**Trade-offs:** No per-consumer usage tracking, but Cloudflare analytics cover aggregate usage
**Sources:** Cloudflare rate limiting, Maven Central public access model
**Exploration:** quick
**Status:** captured

## D4: SNAPSHOT handling

**Choice:** Pass-through to Central without caching
**Alternatives:**
- 404 on SNAPSHOTs (force fallback) — can't do this because third-party SNAPSHOTs exist on Central
- Short TTL cache (5 min) — risks serving stale SNAPSHOTs if upstream publishes mid-build
**Rationale:** SNAPSHOTs are mutable and must always reflect upstream. Pass-through ensures freshness. 429s on SNAPSHOT fetches are rare (infrequent, low volume).
**Trade-offs:** SNAPSHOT requests still hit Central, but this is acceptable given their low volume
**Sources:** Issue #83 (SNAPSHOT contamination is the #1 CI problem — but that's project SNAPSHOTs in the warm cache, not third-party)
**Exploration:** quick
**Status:** captured

## D5: Repository location

**Choice:** `scripts/backends/cache/r2-mirror/` — new backend type
**Alternatives:**
- `scripts/workers/maven-cache/` — new top-level directory; breaks pattern where Workers live under backends
- Sibling to turso shared worker — awkward nesting, different concern
**Rationale:** Follows the existing backend extension point pattern. Gets its own INTERFACE.md. Leaves room for other cache strategies.
**Trade-offs:** Only one real implementation (r2-mirror), but the pattern is consistent
**Sources:** Existing backends: dashboard/, publish/, events/, storage/
**Exploration:** quick
**Status:** captured

## D6: settings.xml generation approach

**Choice:** Extend existing configure-maven-proxy.py (rename to configure-maven-settings.py) to write both mirror and repository elements
**Alternatives:**
- Separate new step in reactor.yml — clearer separation but two steps modifying the same settings.xml
**Rationale:** One script, one step, one settings.xml write. The step already runs at the right lifecycle point (before dependency resolution).
**Trade-offs:** Script does more, but it's still simple (mirror element is ~10 lines of XML generation)
**Sources:** configure-maven-proxy.py (55 lines), reactor.yml warm-cache job
**Exploration:** quick
**Depends on:** D1 (mirror as default mechanism)
**Status:** captured

## D7: Configuration surface

**Choice:** New `maven-mirror` key in overunity.yaml with hardcoded default URL; `maven-proxy` unchanged
**Alternatives:**
- Single unified key — simpler but conflates two different mechanisms
- No config key, always on — less flexible for consumers who need to disable
**Rationale:** Default URL means zero config for the common case. Setting to empty string disables. Existing maven-proxy stays for backward compatibility.
**Trade-offs:** Two config keys that sound similar; docs must clarify the difference
**Sources:** read-config.py, docs/configuration.md
**Depends on:** D1 (keeping both mechanisms), D2 (shared mirror URL)
**Status:** captured
