# Scripts Reference

Overunity ships utility scripts alongside the reactor workflow.
Build-lifecycle scripts (`build-level.sh`, `run-with-progress.sh`,
`update-progress.sh`) are internal — called by reactor.yml, not by
consumers. The scripts below are consumer-facing tools.

## Topology & Cascade

### `generate-topology.py`

Derive a `pipeline.yaml` from actual Maven POM dependencies across a
multi-repo checkout. Walks every repo, parses inter-repo dependencies
(compile and runtime scope only), topologically sorts into levels.
Mutual dependencies (cycles) are collapsed into the same level via
Tarjan's SCC algorithm.

```bash
# Generate from a directory of sibling repos
python3 scripts/generate-topology.py \
  --repos-dir /path/to/repos \
  --group-id io.casehub

# With repo name mapping (directory → display name)
python3 scripts/generate-topology.py \
  --repos-dir /path/to/repos \
  --group-id io.casehub \
  --repo-map artifact-repo-map.csv

# JSON output with full edge data
python3 scripts/generate-topology.py \
  --repos-dir /path/to/repos \
  --group-id io.casehub \
  --format json

# Exclude repos
python3 scripts/generate-topology.py \
  --repos-dir /path/to/repos \
  --group-id io.casehub \
  --exclude parent,distributions
```

| Flag | Required | Description |
|------|----------|-------------|
| `--repos-dir` | yes | Directory containing repo subdirectories (each with `pom.xml`) |
| `--group-id` | yes | Maven groupId to track (e.g. `io.casehub`). Prefix-matched. |
| `--format` | no | `yaml` (default) or `json` |
| `--repo-map` | no | CSV mapping directory names to display names |
| `--exclude` | no | Comma-separated repos to skip |
| `--output` | no | Write to file (default: stdout) |

**Scope filtering:** Only `compile` and `runtime` scope dependencies
create edges. `test` and `provided` scope are excluded — they don't
create build-ordering constraints.

---

### `compute-cascade-graph.py`

Derive cascade targets for a specific repo from a pipeline topology.
Reads `pipeline.yaml` (hand-written or generated) and outputs the
direct dependents — repos in the immediately downstream levels.

Used internally by reactor.yml's Finalize step when
`propagation: dag` is configured.

```bash
# Dependents of a specific repo
python3 scripts/compute-cascade-graph.py \
  --pipeline docs/pipeline.yaml \
  --repo platform

# With org prefix (for dispatch targets)
python3 scripts/compute-cascade-graph.py \
  --pipeline docs/pipeline.yaml \
  --repo platform \
  --org casehubio
# → ["casehubio/worker", "casehubio/work", "casehubio/chat-app"]

# Full graph (all repos)
python3 scripts/compute-cascade-graph.py \
  --pipeline docs/pipeline.yaml
```

| Flag | Required | Description |
|------|----------|-------------|
| `--pipeline` | yes | Path to pipeline.yaml |
| `--repo` | no | Show dependents for one repo (default: full graph) |
| `--org` | no | Prefix dependents with `org/` for dispatch |

---

### `classify-cascade.sh`

Determine whether a successful build should trigger downstream
cascade. Called by the Finalize step; outputs `true` or `false`.

Rules (in priority order):
1. `[no-cascade]` in any commit message → `false`
2. `[cascade]` in any commit message → `true`
3. Any `pom.xml` / `build.gradle` / `Cargo.toml` / `package.json` changed → `true`
4. Only docs/tests/.github changed → `false`
5. Everything else → `false`

Environment variables: `CHANGED_FILES` (newline-separated paths),
`COMMIT_MESSAGES` (concatenated).

---

### `check-cascade-migration.py`

Lint a repo for crude cascade patterns (direct `gh api` dispatches,
`upstream-published` event types). Used to verify repos have migrated
to overunity's cascade mechanism.

```bash
python3 scripts/check-cascade-migration.py --repo-root /path/to/repo
```

Exits 0 if clean, 1 if crude patterns found.

---

## Configuration & Matrices

### `read-config.py`

Parse `overunity.yaml` and emit GitHub Actions outputs. Called by
the `read-config` job in reactor.yml.

```bash
python3 scripts/read-config.py >> "$GITHUB_OUTPUT"
python3 scripts/read-config.py --json             # print as JSON
python3 scripts/read-config.py --topology=snapshot  # named topology
```

### `compute-matrices.py`

Parse `pipeline.yaml` and generate GitHub Actions matrix JSON for
each level. Called by the `config` job in reactor.yml.

```bash
python3 scripts/compute-matrices.py >> "$GITHUB_OUTPUT"
python3 scripts/compute-matrices.py --preview      # print without output format
```

Outputs: `matrices`, `timeouts`, `test_matrices`, `depends_on`,
`per_level_dep`, `runner_dag`.

---

## Slicing

### `generate-slices.py`

Discover modules in a repo and auto-distribute them across parallel
slices. Used by `slices: N` in pipeline.yaml.

```bash
# Preview slice assignment
python3 scripts/generate-slices.py --dry-run \
  --pipeline docs/pipeline.yaml --config overunity.yaml

# Generate pipeline fragment for a level
python3 scripts/generate-slices.py --pipeline-fragment \
  --pipeline docs/pipeline.yaml --config overunity.yaml \
  --level L2 --repo my-repo --slices 4
```

---

## Validation

### `check-pipeline-consistency.py`

Validate pipeline.yaml topology: no duplicate repos, valid level
references in `depends-on`, no missing stacks.

```bash
python3 scripts/check-pipeline-consistency.py \
  --pipeline docs/pipeline.yaml --config overunity.yaml
```

### `check-cycles.py`

Detect dependency cycles in the pipeline topology.

```bash
python3 scripts/check-cycles.py --pipeline docs/pipeline.yaml
```
