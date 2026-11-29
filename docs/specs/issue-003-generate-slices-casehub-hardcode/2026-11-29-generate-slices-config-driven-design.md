# Design: generate-slices.py — remove hardcoded casehub references

**Issue:** #3 — BLOCKER: generate-slices.py hardcoded to casehub
**Date:** 2026-11-29
**Branch:** issue-003-generate-slices-casehub-hardcode

## Problem

`generate-slices.py` hardcodes casehub-specific values in five places,
blocking any non-casehub project from using test slicing:

| Location | Hardcoded | Purpose |
|----------|-----------|---------|
| `get_casehub_deps()` L84 | `io.casehub` groupId | Filter intra-project deps |
| `generate_aggregator_pom()` L337 | `io.casehub` groupId | POM `<groupId>` |
| `process_level()` L419, L429 | `casehub-` artifact prefix | POM `<artifactId>` |
| `process_level()` L420, L430 | `CaseHub ::` display prefix | POM `<name>` |
| Function name | `get_casehub_deps` | Code-level naming |

## Design

### Config loading

Add `--config` flag (default: `overunity.yaml`) to `generate-slices.py`.
Parse two values:

- `build.artifact-group` (e.g. `io/myorg`) — convert slash to dot for
  Maven groupId (`io.myorg`)
- `org` (e.g. `myorg`) — used for artifact naming and display

**Required vs optional:** When generating real POMs, config must exist and
both values must be non-empty. In `--dry-run` mode, missing config falls
back to empty strings — dependency filtering is skipped (all deps treated
as external), and naming uses placeholder values. This keeps dry-run useful
for quick local testing without a config file.

### Function changes

**`get_casehub_deps(module_dir)` → `get_project_deps(module_dir, group_id)`**

Takes the groupId string to filter on. When `group_id` is empty, returns
an empty set (no intra-project deps detected, all modules treated as
independent).

**`build_dependency_graph(repo_dir, modules)` → `build_dependency_graph(repo_dir, modules, group_id)`**

Threads `group_id` through to `get_project_deps`.

**`generate_aggregator_pom(artifact_id, name, modules, repo_dir)` → `generate_aggregator_pom(artifact_id, name, modules, repo_dir, group_id)`**

Uses `group_id` parameter for `<groupId>` in the generated POM instead
of hardcoded `io.casehub`.

**`process_level(level, repo_root, output_dir, dry_run)` → `process_level(level, repo_root, output_dir, dry_run, group_id, org)`**

Passes `group_id` to `build_dependency_graph` and `generate_aggregator_pom`.
Uses `org` for artifact ID naming (`{org}-{repo}-aggregator-base`) and
display names (`{Org} :: {repo} :: Base`).

**`main()`**

Parses `--config`, loads the two values, threads them through to
`process_level`.

### Naming convention

| Current | New |
|---------|-----|
| `casehub-{repo}-aggregator-base` | `{org}-{repo}-aggregator-base` |
| `casehub-{repo}-aggregator-slice-{label}` | `{org}-{repo}-aggregator-slice-{label}` |
| `CaseHub :: {repo} :: Base` | `{Org} :: {repo} :: Base` |
| `CaseHub :: {repo} :: Slice A` | `{Org} :: {repo} :: Slice A` |

Where `{Org}` is `org.title()` for display names.

### Test updates

- Update existing tests in `test-ci-scripts.py` that reference hardcoded
  casehub values
- Add test: non-casehub artifact-group produces correct groupId,
  artifactId, and display name in generated POMs
- Add test: dry-run without config file succeeds (graceful fallback)

## Scope

This is a mechanical replacement scoped to `scripts/generate-slices.py`
and its tests. No changes to `read-config.py`, `overunity.yaml` schema,
or any other script.

## References

- `scripts/generate-slices.py` — the file being modified
- `scripts/read-config.py` — config parser (artifact-group format reference)
- `docs/configuration.md` — config schema documentation
- Issue #3 — BLOCKER: generate-slices.py hardcoded to casehub
