# Wire prime-cache.sh into reactor.yml warm-cache job

**Issue:** #89
**Scale:** XS | **Complexity:** Low

## Summary

Connect the existing `prime-cache.sh` script to the warm-cache job in
`reactor.yml`, passing the artifact list from a new `mirror-prime`
config key in `overunity.yaml`. The primer runs after cache restore
and before dependency download, warming the CDN edge cache so that
parallel build jobs hit cached artifacts instead of triggering 429s.

## Changes

### 1. read-config.py — parse `mirror-prime`

Add `OVERUNITY_MIRROR_PRIME` to the config dict, following the
`mirror-seed` pattern:

```python
'OVERUNITY_MIRROR_PRIME': ' '.join(build.get('mirror-prime', [])),
```

The value is a space-separated list of Maven artifact paths, identical
in format to `mirror-seed`.

### 2. reactor.yml — expose output and add step

**Output:** Add `mirror-prime` to the `read-config` job outputs:

```yaml
mirror-prime: ${{ steps.config.outputs.OVERUNITY_MIRROR_PRIME }}
```

**Step:** Add a "Prime Maven mirror cache" step in the warm-cache job,
positioned after "Restore dependency cache" and before "Verify and
complete dependencies":

```yaml
- name: Prime Maven mirror cache
  if: needs.read-config.outputs.maven-mirror != '' && (needs.read-config.outputs.build-provider == 'maven' || needs.read-config.outputs.build-provider == 'gradle')
  continue-on-error: true
  run: |
    bash .overunity/scripts/backends/cache/r2-mirror/prime-cache.sh "$MAVEN_MIRROR_URL" $MIRROR_PRIME_PATHS
  env:
    MAVEN_MIRROR_URL: ${{ needs.read-config.outputs.maven-mirror }}
    MIRROR_PRIME_PATHS: ${{ needs.read-config.outputs.mirror-prime }}
```

Key properties:
- **`continue-on-error: true`** — primer failures are non-fatal (builds
  fall back to direct Maven Central)
- **Guard condition:** only runs when a mirror URL is configured and the
  provider is Maven or Gradle
- **No token required** — unlike seed (which writes), prime only reads

### 3. Configuration docs

Add `mirror-prime` to `docs/configuration.md` under the `build:` section,
alongside `mirror-seed`.

### 4. Tests

Add test coverage in `test-ci-scripts.py` for:
- `read-config.py` parsing `mirror-prime` as a space-separated list
- `read-config.py` defaulting to empty when `mirror-prime` is absent

## What does NOT change

- `prime-cache.sh` itself — no modifications needed
- The default artifact list in `prime-cache.sh` — used when no config
  paths are provided (but reactor.yml always passes the config value,
  so defaults only apply to standalone usage)
- Build-level jobs — they are unaware of priming

## References

- `scripts/backends/cache/r2-mirror/prime-cache.sh` — the script being wired
- `scripts/backends/cache/r2-mirror/seed-maven-mirror.sh` — analogous wiring pattern
- `scripts/read-config.py:88-90` — mirror-seed pattern to follow
- `reactor.yml:283-293` — cache restore step (primer goes after this)
- `reactor.yml:349-357` — seed step (analogous pattern)
- `docs/configuration.md` — config reference to update
