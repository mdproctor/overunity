# Generics Audit: Removing Casehub Leakage and Maven Hardcoding

**Issue:** #2
**Branch:** `issue-002-generics-audit`
**Date:** 2026-11-30

## Problem

Overunity's provider SPI is architecturally sound — 19 required + 2 optional
functions across 6 providers. But several orchestration scripts still contain
Maven-specific logic that should live in providers:

1. `generate-slices.py` — entirely Maven-specific (pom.xml parsing,
   aggregator POM generation). Non-Maven providers cannot use test slicing.
2. `verify-artifacts.sh` — Maven-specific pom.xml parsing and JAR checks
   inside a provider guard.
3. Core scripts (`validate-cache.sh`, `publish-packages.sh`) fall back to
   `~/.m2/repository` when `OVERUNITY_CACHE_PATH` is unset.
4. Cosmetic casehub references remain in comments, examples, and the
   dashboard title.

Prior work (#5, #66) already fixed reactor.yml fallbacks, build-level.sh
pom.xml fallback, package.json names, npm provider bug, and provider_heal
extraction. This issue completes the extraction.

## Design

### 1. New Provider SPI Functions (Optional)

Add 4 optional functions to the provider interface. These support test
slicing and artifact verification — features that are inherently
format-specific.

#### Slicing functions (3)

```bash
provider_discover_modules(repo_dir)
```
Returns one module directory name per line, relative to `repo_dir`.
Maven: parses `<module>` entries from root pom.xml.
npm: lists workspace entries from package.json.
Others: list directories with the provider's build file.

```bash
provider_module_graph(repo_dir, group_id)
```
Returns one `module_dir\tdep_dir1,dep_dir2,...` line per module on
stdout. Dependencies are expressed as module directory names (not
artifact names) — the provider handles the artifact-to-directory
mapping internally. This avoids N+1 subprocess calls and keeps the
orchestration layer fully provider-agnostic.
Maven: builds artifactId→directory mapping from all pom.xml files,
then resolves `<dependency>` entries matching `group_id`.
npm: parses workspace `dependencies`. Others: return module lines
with empty deps (all modules independent — slicing assigns freely).

```bash
provider_generate_slice_file(artifact_id, name, modules_file, repo_dir, group_id)
```
Reads module names from `modules_file` (one per line) and writes the
appropriate aggregator build file to stdout. Maven: generates an
aggregator pom.xml. Gradle: generates a settings.gradle. npm: generates
a workspace-filter package.json. The orchestration layer writes stdout
to the output path.

#### Verification function (1)

```bash
provider_verify_artifacts(repo, cache_path, artifact_group)
```
Verifies that artifacts from prior build levels are present and not
corrupt. Outputs one line per artifact checked:
- `VERIFIED <name>` — present and valid
- `MISSING <name>` — not found
- `CORRUPT <name>` — found but corrupt

Exit code: 0 = all verified, 1 = corrupt found, 2 = missing found.

Maven: parses pom.xml for cross-repo deps in the artifact group, checks
JAR magic numbers. npm: checks node_modules or dist dirs. Others: no-op
(return 0, no output).

### 2. Maven Provider Implementation

Extract existing logic from generate-slices.py and verify-artifacts.sh
into `providers/maven/provider.sh`:

- `provider_discover_modules`: the `parse_modules()` function (pom.xml
  `<module>` parsing)
- `provider_module_graph`: the `build_dependency_graph()` function —
  builds artifactId→directory mapping, resolves dependencies, returns
  directory-name-based graph
- `provider_generate_slice_file`: the `generate_aggregator_pom()` function
- `provider_verify_artifacts`: the inline Python from verify-artifacts.sh
  lines 55-76 plus the JAR magic-number check

These are shell functions wrapping small Python snippets — same pattern as
`provider_publish_metadata` in the Maven provider.

### 3. Other Provider Stubs

All other providers (`npm`, `gradle`, `rust`, `dotnet`, `custom`) get
stub implementations:

```bash
provider_discover_modules() { :; }
provider_module_graph() { :; }
provider_generate_slice_file() { :; }
provider_verify_artifacts() { return 0; }
```

The gradle provider can share Maven's pom.xml parsing for
`provider_discover_modules` and `provider_module_deps` since Gradle
projects may also have pom.xml, but its native approach would parse
settings.gradle. For now, stubs are correct — a real Gradle consumer
would implement these.

### 4. Orchestration Script Refactoring

#### generate-slices.py

- Remove all pom.xml parsing (`parse_modules`, `get_artifact_id`,
  `get_project_deps`, `generate_aggregator_pom`)
- Remove Maven XML namespace constant
- Call provider functions via subprocess:
  ```python
  modules = subprocess.run(
      ['bash', '-c', f'source "$PROVIDER_SH" && provider_discover_modules "{repo_dir}"'],
      capture_output=True, text=True
  ).stdout.strip().split('\n')
  ```
- Keep orchestration logic: pipeline parsing, dependency graph building,
  bin-packing, timing estimation
- `estimate_build_time` stays in generate-slices.py — it uses filesystem
  heuristics, not provider-specific parsing
- Guard: if `provider_discover_modules` returns empty, skip the level
  (same as current "no modules" guard)

#### verify-artifacts.sh

- Remove inline Python for pom.xml parsing and JAR checks
- Call `provider_verify_artifacts` for each repo
- Parse output lines (VERIFIED/MISSING/CORRUPT) and aggregate
- Keep the dashboard marker write (`/tmp/artifact-status.json`)
- Keep the resume-mode logic (missing = warning vs error)

### 5. Cache-Path Fallback Removal

In each of these files, replace `~/.m2/repository` fallback with
a hard error:

| File | Current | After |
|------|---------|-------|
| `validate-cache.sh:18` | `${OVERUNITY_CACHE_PATH:-${M2_REPO:-$HOME/.m2/repository}}` | `${OVERUNITY_CACHE_PATH:?ERROR: OVERUNITY_CACHE_PATH not set}` |
| `publish-packages.sh:23` | `${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}` | `${OVERUNITY_CACHE_PATH:?ERROR: OVERUNITY_CACHE_PATH not set}` |
| `verify-artifacts.sh:34` | `${OVERUNITY_CACHE_PATH:-$HOME/.m2/repository}` | `${OVERUNITY_CACHE_PATH:?ERROR: OVERUNITY_CACHE_PATH not set}` |

`run-with-progress.sh` doesn't have a cache-path variable — it reads
`$OVERUNITY_CACHE_PATH` directly when calling `provider_heal`. No change
needed there.

### 6. compute-matrices.py Default

Change `--build-file` default from `pom.xml` to empty string. The workflow
always passes `--build-file $(provider_build_file)`, so the default only
matters for standalone CLI usage. An empty default with a clear error
message is better than silently assuming Maven:

```python
parser.add_argument('--build-file', default='',
    help='Default build file name from provider (required)')
```

Guard: if `default_build_file` is empty, skip test-slice auto-generation
(which needs the build file to discover modules).

### 7. Cosmetic Fixes

| File | Line | Current | After |
|------|------|---------|-------|
| `index.html` | 6 | `<title>CaseHub CI Dashboard</title>` | `<title>Overunity CI Dashboard</title>` |
| `read-config.py` | 19 | `e.g. io/casehub` | `e.g. io/myorg` |
| `build-level.sh` | 21 | `--artifact-group "io/casehub"` | `--artifact-group "io/myorg"` |
| `heal_resume.py` | 19-20 | `io/casehub` examples | `io/myorg` examples |
| `run-with-progress.sh` | 87 | `.m2/repository` in comment | `cache directory` |

### 8. INTERFACE.md Update

Add the 4 new optional functions to the Optional Functions table.
Update the function count in docs (19 required + 6 optional = 25 total).

### 9. Test Updates

- Existing tests (97/97) must continue passing
- Add tests for the new provider functions:
  - `provider_discover_modules` returns expected modules from a mock
    repo structure
  - `provider_module_deps` returns expected dependencies
  - `provider_verify_artifacts` detects missing/corrupt artifacts
- Update test fixtures if they reference casehub names

## What's NOT Changing

- `generate-slices.py` algorithm (bin-packing, connected components,
  timing estimation) — this is provider-agnostic orchestration logic
- `heal_resume.py` logic — already config-driven, only comments change
- `read-config.py` cache-path defaults map — the per-provider defaults
  (`maven→~/.m2/repository`, `npm→node_modules`, etc.) are correct.
  Only the example text changes.
- `run-with-progress.sh` LOC counting — already calls
  `provider_build_file` for the build file name. The `pom.xml` fallback
  in the `|| echo` clause will be replaced with an empty string (count
  nothing if provider_build_file isn't available).
- Test anti-casehub assertions in test-ci-scripts.py (lines 1683, 1709)
  — these test for absence of casehub references, which is exactly right.

## References

- Issue #2 — full audit inventory
- `scripts/providers/INTERFACE.md` — current SPI contract
- `scripts/generate-slices.py` — current Maven-specific implementation
- `scripts/verify-artifacts.sh` — current Maven-specific verification
- Prior #66 (build_file contract) — established SPI extraction pattern
- Prior #5 (provider_heal) — established extraction from core to provider
