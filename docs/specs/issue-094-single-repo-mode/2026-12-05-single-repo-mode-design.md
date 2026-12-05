# Single-Repo Mode Design

**Issue:** #94 — Single-repo mode: build without pipeline.yaml or submodules
**Date:** 2026-12-05
**Branch:** issue-094-single-repo-mode

## Problem

Overunity requires a pipeline.yaml with levels, stacks, and repos as
submodule directories. Individual repos (like casehub-parent,
casehub-platform) cannot use overunity because they are single repos
with code at the root, no submodules, and no multi-level topology.

The getting-started docs already promise a two-file quick start:

```yaml
# overunity.yaml
build:
  provider: maven
  java-version: '22'
```

The backend must deliver on this promise.

## Current State

The system already has partial support for the missing-pipeline case:

- `compute-matrices.py` `load_pipeline()` returns a default single-level
  pipeline when no file exists
- `reactor.yml` config job generates a synthetic JSON pipeline when the
  file is missing
- `reactor.yml` warm-cache job has the same fallback
- `build-level.sh` skips submodule init when no `.gitmodules` exists
- Provider functions handle `./pom.xml` as a build file path
- Base modules default to empty (no-op)

However, three critical bugs prevent this from actually working.

## Bugs

### Bug 1: Synthetic pipeline uses L0 — no build job runs

The synthetic pipeline in all three sites uses `L0` as the level ID:

```python
{'levels': [{'id': 'L0', 'stacks': [['.']], 'timeout': 30}]}
```

But reactor.yml's build jobs are `level1`→`level7`, reading matrix keys
`l1`→`l7`. The `prepare` job handles L0 through `base-modules` config,
not through the pipeline matrix. The `l0` matrix key is never consumed.

**Result:** Single-repo mode generates a valid pipeline but zero build
jobs execute.

**Fix:** Change `L0` to `L1` in all three synthetic pipeline sites.

### Bug 2: Artifact download fails for single-repo

`level1` downloads `m2-*` artifacts from prior jobs with
`continue-on-error: false` for non-resume builds. In single-repo mode,
the `prepare` job produces no meaningful artifacts (empty base-modules,
no base build). The download step fails and the job stops.

**Fix:** Output a `single-repo` flag from the config job. Level jobs
use it to set `continue-on-error: true` on artifact downloads when in
single-repo mode.

### Bug 3: Artifact collection globs on hidden directories

`build-level.sh` prefix-matches `$ARTIFACT_PATH/${prefix}*/` where
prefix is derived from the repo name. With repo `.`, the glob
`$ARTIFACT_PATH/.*/` matches hidden directories (`.m2/`, `.cache/`).

**Fix:** When repo is `.`, skip prefix-matching entirely. Use only the
snapshot sweep, which captures all files newer than the build marker
within `$ARTIFACT_PATH`.

## Design

### A. Pipeline level fix

Change `L0` → `L1` in:

1. `compute-matrices.py` line 129: `load_pipeline()` fallback
2. `reactor.yml` line 481: config job synthetic pipeline
3. `reactor.yml` line 315: warm-cache synthetic pipeline

### B. Config job single-repo flag

Add an `id` and output to the synthetic pipeline step in the config job:

```yaml
- name: Generate default pipeline for single-repo mode
  id: single-repo-check
  run: |
    PIPELINE="${{ needs.read-config.outputs.pipeline-path }}"
    if [ ! -f "$PIPELINE" ]; then
      echo '{"levels": [{"id": "L1", "stacks": [["."]], "timeout": 30}]}' > "$PIPELINE"
      echo "::notice::No pipeline file found — using single-repo mode"
      echo "single_repo=true" >> "$GITHUB_OUTPUT"
    fi
```

Expose as job output: `single-repo: ${{ steps.single-repo-check.outputs.single_repo || 'false' }}`

Level jobs reference: `continue-on-error: ${{ needs.config.outputs.single-repo == 'true' || inputs.resume_from != '' }}`

### C. Artifact collection fix in build-level.sh

Replace the prefix-matching loop with a conditional:

```bash
for repo in $REPOS; do
  if [ "$repo" = "." ]; then
    continue  # skip prefix matching for root repo; snapshot sweep handles it
  fi
  for prefix in "${ARTIFACT_GROUP##*/}-${repo}" "${repo}"; do
    for dir in "$ARTIFACT_PATH"/${prefix}*/; do
      [ -d "$dir" ] || continue
      rel="${dir#$ARTIFACT_PATH/}"
      cp -r "$dir" "/tmp/m2-upload/$rel"
    done
  done
done
```

The existing snapshot sweep (lines 193-201) catches everything that was
built after the marker, which is correct for single-repo builds.

### D. Display names via --repo-name

Add `--repo-name` argument to `compute-matrices.py`:

```python
parser.add_argument('--repo-name', default='',
                    help='Display name for single-repo mode (replaces . in matrix name)')
```

In `build_matrix()`, when generating the matrix entry for a stack with
repo `.`, use `repo_name` as the entry `name` instead of `.`:

```python
display_parts = [name_overrides.get(r, r) for r in stack]
# Map '.' to repo-name for display
if args.repo_name:
    display_parts = [args.repo_name if r == '.' else r for r in display_parts]
name = ', '.join(display_parts)
```

Reactor.yml passes the repo name:

```
python3 .overunity/scripts/compute-matrices.py \
  --repo-name="${{ github.event.repository.name }}" \
  ...
```

This cascades through:
- GitHub Actions job name: `L1: casehub-parent` (not `L1: .`)
- build-level.sh `PHASE_NAME`: line 164 fires when `NAME != repo`
- Dashboard phases: show the repo name
- Log notices: show the repo name

### E. Test coverage

Add to `test-ci-scripts.py`:

1. **No pipeline file**: Call `compute-matrices.py` without `--pipeline`
   pointing to an existing file. Assert it produces an `l1` matrix (not
   `l0`) with one entry.

2. **Repo-name mapping**: Call with `--repo-name=my-project`. Assert the
   matrix entry `name` is `my-project`, not `.`.

3. **Minimal config**: Call `read-config.py` with a config containing
   only `build: { provider: maven }`. Assert it parses without error
   and produces valid outputs.

4. **Update existing single-repo fixture**: Change
   `single-repo-pipeline.yaml` to use `L1` (not `L1` with named repo)
   to reflect the actual single-repo contract.

## What's NOT in scope

- **Dashboard org-level view**: Managing a collection of independent
  single-repo builds with optional cascade links is a separate issue.
  #94 delivers the build backend; dashboard evolution depends on it.

- **New config surface area**: No `pipeline: none` sentinel, no
  `single_repo: true` config flag. The absence of `pipeline` key (and
  the absence of a pipeline.yaml file) IS the signal.

- **Cascade/dispatch between repos**: Independent repos triggering
  downstream builds (issue #81) is orthogonal.

## Edge Cases

| Scenario | Behavior |
|----------|----------|
| `pipeline.yaml` exists but empty | YAML parse returns `None`, treated as missing → synthetic pipeline |
| `pipeline.yaml` exists with only L0 | `l0` matrix produced, no job picks it up — existing behavior, not a single-repo concern |
| Empty `artifact-group` in single-repo | Snapshot sweep searches `$CACHE_PATH` (entire Maven cache) — may upload downloaded deps. Harmless since no next level consumes them |
| `build_mode=test` in single-repo | Level1 runs with `test_only=true`. Requires prior compile artifacts in cache (from GitHub Actions cache restore, not artifact download) |
| Resume from L1 in single-repo | Skips prepare, runs level1 — correct |
| PR annotations | Work unchanged — build results posted regardless of repo structure |
| Self-healing | Works unchanged — provider-agnostic, operates on build commands |

## References

- compute-matrices.py:127-129 — `load_pipeline()` fallback
- reactor.yml:477-483 — config job synthetic pipeline generation
- reactor.yml:314-316 — warm-cache synthetic pipeline generation
- reactor.yml:648-748 — level1 job structure
- build-level.sh:156-176 — build loop with repo path and display name
- build-level.sh:180-210 — artifact collection
- docs/getting-started.md:13-57 — single-repo quick start promise
- issue #94 — the tracking issue
