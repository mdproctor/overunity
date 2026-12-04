---
layout: post
title: "A thirty-dollar-a-year fix for the second-worst CI problem"
date: 2026-12-04
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [ci, maven, cloudflare, r2, caching, infrastructure]
---

# A thirty-dollar-a-year fix for the second-worst CI problem

Maven Central rate-limits GitHub Actions runners. HTTP 429, mid-build, no warning. The surefire-junit-platform plugin is the usual victim — it's a runtime dependency that `dependency:go-offline` doesn't resolve, so it hits Central at test time. When eight runners resolve simultaneously, some of them lose.

This has been the #2 recurring CI failure across the casehub ecosystem. The warm dependency cache mitigates but can't prevent it: cache misses still reach Central, and there's no way to pre-resolve plugin runtime dependencies that Maven discovers lazily.

The fix is a Cloudflare Worker sitting in front of Maven Central, backed by R2 storage. The resolution chain becomes: local disk → R2 mirror → Maven Central. After the first build across any consumer, every third-party release artifact lives in R2. Central is only hit for first-ever fetches.

![Maven resolution order with the R2 mirror](images/2026-12-04-maven-mirror-resolution-order.svg)

## Mirror, not repository

The existing `maven-proxy` infrastructure configured a `<repository>` in settings.xml. That catches dependency resolution but misses plugin resolution — Maven's core plugin loader bypasses repository declarations and goes straight to Central. A `<mirror>` with `<mirrorOf>central</mirrorOf>` intercepts everything, including the surefire plugin fetch that was causing the 429s in the first place.

We kept both mechanisms. The mirror defaults on with a hardcoded URL — zero consumer config. The repository proxy stays as an opt-in for org-specific needs (private artifacts, GitHub Packages). Two config keys that sound similar, but the mirror is the one that matters for 429 elimination.

## SNAPSHOTs pass through

The tempting approach was to 404 anything containing "SNAPSHOT" and let Maven fall back. Can't do that — third-party SNAPSHOTs exist on Central. The mirror passes SNAPSHOT requests through to Central without storing them in R2. Releases are cached permanently (they're immutable artifacts), `maven-metadata.xml` gets a 5-minute TTL for version discovery, and SNAPSHOTs always fetch fresh.

This also solves the warm cache contamination problem (#1 recurring CI issue). The warm cache currently pulls project SNAPSHOTs via `dependency:go-offline`, which contaminates the cache with stale local artifacts. Once the mirror is live, `dependency:go-offline` becomes unnecessary — the mirror handles misses, and the warm cache is purely a local-disk speed optimisation.

## Shared infrastructure, free tier

The Worker is hosted by the overunity project — `maven-cache.overunity.workers.dev`. Consumers get it automatically. No Cloudflare account needed, no deployment, no secrets. Open reads because Maven Central is already public. Cloudflare's built-in rate limiting handles abuse.

R2 free tier gives 10GB storage and 10M reads per month. The casehub ecosystem's third-party dependency footprint is well under a gigabyte. This will cost nothing for a long time, and when it does, it'll be single-digit dollars per month.

## What's next

The Worker is built and the wiring is in reactor.yml, but the Worker itself isn't deployed yet — that's a `wrangler deploy` away. Once it's live and stable, the warm-cache job simplifies significantly: strip out `dependency:go-offline`, the surefire retry loop, and the SNAPSHOT strip step. The warm cache becomes what it should have been all along — a pure local-disk speed layer, not an unreliable defence against rate limiting.
