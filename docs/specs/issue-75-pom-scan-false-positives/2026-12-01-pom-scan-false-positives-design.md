# POM Scan False Positives — Design

**Issue:** mdproctor/overunity#75
**Branch:** issue-75-pom-scan-false-positives
**Date:** 2026-12-01

## Problem

`check-cycles.py --scan-poms` reports 333 undeclared dependencies when
scanning the full casehub checkout. Most are false positives from two
sources:

1. **Tool/IDE directory leakage:** Worktree checkouts, IDE caches, and
   build artifacts contain POM files that `rglob('pom.xml')` picks up.
   `SKIP_PARTS` catches some but misses common directories like `.idea`,
   `.vscode`, and `.gradle`.

2. **Naming collisions from missing groupId check:** `scan_artifacts`
   collects every `artifactId` regardless of `groupId`, then stores them
   in a flat `art_to_repo` dict. If two repos have modules with the same
   `artifactId` but different `groupId`s, the last one scanned wins.
   Meanwhile, `scan_deps` correctly filters by groupId — so the
   artifact/dependency sides use different identity semantics.

## Changes

### 1. Expand SKIP_PARTS

Add directories that should never contain scannable Maven modules:

```python
SKIP_PARTS = frozenset({
    # existing
    'target', '.git', '.claude', 'node_modules', '.mvn', 'src',
    '.casehub-packages', 'worktrees', '.worktrees', 'build', 'dist',
    '.overunity',
    # new
    '.idea', '.vscode', '.gradle', '.settings', 'out', '.project',
})
```

These are universally non-source directories across Java, TypeScript,
and polyglot projects. The scanner is generic — no casehub-specific
entries.

### 2. GroupId-qualified artifact collection

`scan_artifacts` currently ignores groupId:

```python
# before
def scan_artifacts(repo, group=MAVEN_GROUP) -> set[str]:
    ...
    aid = r.find(f'{NS}artifactId')
    if aid is not None and aid.text:
        arts.add(aid.text.strip())
```

Change it to resolve the effective groupId and filter:

```python
# after
def scan_artifacts(repo, group=MAVEN_GROUP) -> set[str]:
    ...
    aid = r.find(f'{NS}artifactId')
    if aid is None or not aid.text:
        continue

    # resolve effective groupId: own <groupId> or parent's
    gid_el = r.find(f'{NS}groupId')
    if gid_el is None or not gid_el.text:
        parent_el = r.find(f'{NS}parent')
        if parent_el is not None:
            gid_el = parent_el.find(f'{NS}groupId')
    if gid_el is None or not gid_el.text:
        # no resolvable groupId — skip with warning
        print(f'  ⚠ {pom}: no resolvable groupId — skipping',
              file=sys.stderr)
        continue
    if gid_el.text.strip() != group:
        continue  # different group — not our artifact

    arts.add(aid.text.strip())
```

**Edge case:** A module with no `<groupId>` and no `<parent>` element
is skipped. This is correct — such a POM is either invalid or a
standalone project not part of the scanned group.

### 3. Collision detection

Replace the silent-overwrite `art_to_repo` construction:

```python
# before
art_to_repo: dict[str, str] = {}
for name, path in repos.items():
    for a in scan_artifacts(path, args.group):
        art_to_repo[a] = name
```

With collision-detecting construction:

```python
# after
art_to_repo: dict[str, str] = {}
collisions: set[str] = set()
for name, path in repos.items():
    for a in scan_artifacts(path, args.group):
        if a in art_to_repo and art_to_repo[a] != name:
            print(f'  ⚠ artifact {a} claimed by both '
                  f'{art_to_repo[a]} and {name} — skipping',
                  file=sys.stderr)
            collisions.add(a)
        elif a not in collisions:
            art_to_repo[a] = name

# remove collided artifacts
for a in collisions:
    art_to_repo.pop(a, None)
```

Colliding artifacts are excluded from `art_to_repo` entirely. The
warning tells the operator which artifacts are ambiguous. Dependencies
through colliding artifacts won't be detected — the warning makes
this gap visible.

## Scope

**In scope:**
- `scripts/check-cycles.py` — all three changes above
- New test file `tests/test-check-cycles.py` — unit tests for
  `_is_module_pom`, `scan_artifacts` (groupId filtering), and
  collision detection

**Out of scope:**
- Changes to `scan_deps` — it already filters by groupId correctly
- Changes to cycle detection logic — not affected by this fix
- Changes to CSV-only mode — POM scan only
- Recursive module resolution (modules declaring sub-modules) — the
  existing top-level-directory check in `_is_module_pom` is sufficient

## Testing

Tests use temporary directory trees with minimal POM files. No
network, no real Maven repos.

1. **SKIP_PARTS filtering:** Create POMs under `.idea/`, `.vscode/`,
   `.gradle/` directories — verify `_is_module_pom` returns False
2. **GroupId filtering:** Create POMs with matching and non-matching
   groupIds (own and inherited) — verify `scan_artifacts` only
   returns matching artifacts
3. **GroupId inheritance:** Create a POM with no own `<groupId>` but
   a `<parent><groupId>` — verify correct resolution
4. **No groupId:** Create a POM with no `<groupId>` and no `<parent>`
   — verify it's skipped
5. **Collision detection:** Set up two repos both claiming the same
   artifactId with the same groupId — verify warning on stderr and
   artifact excluded from `art_to_repo`
6. **No collision for different groupIds:** Two repos with same
   artifactId but different groupIds — verify no collision (the
   non-matching one is filtered by D2 before D3 runs)
7. **End-to-end:** Run `--scan-poms` on a fixture tree with known
   false-positive scenarios — verify zero false positives

## References

- `scripts/check-cycles.py:26-30` — current SKIP_PARTS definition
- `scripts/check-cycles.py:95-108` — `scan_artifacts` (no groupId check)
- `scripts/check-cycles.py:111-141` — `scan_deps` (has groupId check)
- `scripts/check-cycles.py:278-281` — `art_to_repo` construction
- mdproctor/overunity#75 — issue description with false positive counts
