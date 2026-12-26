# Cache Policy

Overunity uses GitHub Actions cache for two purposes: dependency warmth and
build snapshots. This document describes what goes in each cache layer, the
retention rules, and the strip-before-save invariant that keeps them clean.

## Layers

| Cache | Key pattern | Contents | Owner |
|-------|-------------|----------|-------|
| Dependency cache | `deps-<os>-<project-key>-latest` | Maven `~/.m2`, npm, pip — third-party deps only | `warm-cache` job |
| Snapshot cache | `<project-key>-<os>-<sha>` and `latest` | Compiled project artifacts from the last green build | `finalize` job |
| Tool binary cache | `overunity-bin-cache-<os>-<overunity.yaml-hash>` | Binaries listed in `warm-binaries:` | `warm-cache` job |
| Playwright cache | `<extra-cache-key>-<os>` | Browser binaries for Playwright test jobs | `warm-cache` job |

## Strip-Before-Save Invariant

The dependency cache must not contain project artifacts. Project artifacts are
propagated between pipeline levels via GitHub Actions artifact upload/download,
not via the cache. Keeping them in the cache:

1. **Wastes space** — multi-MB JARs inflating the dependency layer
2. **Masks failures** — a stale artifact in cache can hide propagation errors
3. **Causes Maven rejections** — `_remote.repositories` files record download
   context; a file downloaded under one Maven settings context is rejected in
   another (e.g. warm-cache runs with network, level jobs run offline)

Maven SNAPSHOT artifacts (versioned `x.y-SNAPSHOT`) are stripped from the
dependency cache along with project artifacts, `_remote.repositories`,
`.lastUpdated` files, and stale `maven-metadata.xml` resolver state before
saving the dependency cache. This step runs before all other cache saves.

Level build jobs verify artifact integrity with `provider_validate_artifacts`
before the build starts — if the artifact count in cache doesn't match
expectations, the level fails fast rather than silently building against stale
state. This verify step is opt-in via `OVERUNITY_DEEP_VALIDATE`.

## Snapshot Cache

The snapshot cache stores compiled artifacts from the last successful build.
It is used to accelerate `resume_from` runs — a resumed build skips recompiling
levels whose output is already in the snapshot. Saved only when:

- Build result is `success` (not failure or cancelled)
- Build mode is not `test`
- Artifact count increased (new artifacts were produced)
- At least one pipeline level succeeded
