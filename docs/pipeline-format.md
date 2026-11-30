# Pipeline Format

The pipeline topology file (`pipeline.yaml`) is the single source of
truth for your build order. It defines which repos exist, their
dependency relationships, and how they parallelize.

## Basic Structure

```yaml
levels:
  - id: L0                    # Level identifier
    stacks:
      - [shared-lib]          # Single repo at this level

  - id: L1
    resume: true              # Valid resume point on failure
    timeout: 35               # Build timeout in minutes (default: 30)
    stacks:
      - [service-a, service-b]  # These two build sequentially on one runner
      - [service-c]             # This builds in parallel on another runner

  - id: L2
    stacks:
      - [app-x]
      - [app-y]
```

Each level runs after the previous level succeeds. Within a level,
each stack runs on its own GitHub Actions runner in parallel. Within a
stack, repos build sequentially.

## Level Properties

| Property | Type | Required | Default | Description |
|----------|------|----------|---------|-------------|
| `id` | string | yes | — | Level identifier (L0, L1, etc.) |
| `stacks` | list | yes | — | List of stacks (see below) |
| `resume` | boolean | no | false | Allow resuming from this level |
| `timeout` | integer | no | 30 | Build timeout in minutes |
| `extra-args` | map | no | — | Per-repo extra build args |
| `names` | map | no | — | Display name overrides |
| `build-file` | map | no | — | Build file path overrides |

## Stack Types

### Simple list — repos as directory names

```yaml
stacks:
  - [ledger, eidos]       # Sequential: ledger first, then eidos
  - [connectors]          # Parallel with the above
  - [worker, pages]       # Another parallel stack
```

### Object stack — with explicit config

```yaml
stacks:
  - repos: [work]
    test_slices: 2         # Auto-distributed test slicing
  - repos: [engine]
    test_slices: 3
```

Object stacks support `repos`, `name`, `extra-args`, and `test_slices`.

## Name Overrides

When a repo's display name differs from its directory name:

```yaml
- id: L1
  names:
    qhorus: qhorus-api     # Display "qhorus-api" on dashboard
  extra-args:
    qhorus: "-pl api -am"  # Only build the api module
  stacks:
    - [qhorus]
```

## Build File Overrides

When a repo's build file isn't at the standard path:

```yaml
- id: L5
  build-file:
    drafthouse: drafthouse/server/pom.xml
  stacks:
    - [drafthouse]
```

## Test Slices

For large repos where tests take too long on one runner, test slices
split testing across multiple parallel jobs. The repo compiles once
at the current level, then test slices run at the next level.

### Auto-distributed (recommended)

```yaml
stacks:
  - repos: [engine]
    test_slices: 3          # Auto-split into 3 balanced slices
```

Overunity discovers modules in the repo, estimates test time for each
(Quarkus integration tests are weighted heavier than unit tests), and
bin-packs them into the requested number of balanced slices.

### Auto-distributed with pinning

```yaml
stacks:
  - repos: [engine]
    test_slices:
      count: 3
      pin:
        - slice: 0
          modules: [heavy-integration-tests]
```

Pin specific modules to specific slices when the auto-balancer doesn't
know about special requirements.

### Manual slices (backward compatible)

```yaml
stacks:
  - repos: [work]
    test_slices:
      - name: work-tests-a
        modules: "api,core,client,test-support"
      - name: work-tests-b
        modules: "progress-api,progress-core,persistence"
```

Explicitly assign modules to named slices. The names appear on the
dashboard.

## How Matrices Work

`compute-matrices.py` reads `pipeline.yaml` and produces GitHub Actions
matrix JSON for each level. Each stack becomes a matrix entry with:

- `name` — display name (from names override or comma-joined repo list)
- `repos` — space-separated repo directories
- `extra_args` — extra build args (if any)
- `build_file_overrides` — build file path overrides (if any)
- `test_only` — true for test slice entries
- `skip_tests` — true for compile-only entries (when test slices active)

The workflow uses `strategy.matrix: ${{ fromJSON(...) }}` to fan out
jobs within each level.

## Examples

### Small project (3 levels)

```yaml
levels:
  - id: L0
    stacks:
      - [core-lib]

  - id: L1
    resume: true
    stacks:
      - [api-service]
      - [worker-service]

  - id: L2
    stacks:
      - [web-app]
```

Build order: core-lib → (api-service | worker-service) → web-app.
Two runners at L1, one at L0 and L2.

### Large project (8 levels, 30+ repos)

```yaml
levels:
  - id: L0
    stacks:
      - [platform]

  - id: L1
    resume: true
    timeout: 35
    stacks:
      - [ledger, eidos]
      - [connectors]
      - [worker, pages]
      - [qhorus]

  - id: L2
    resume: true
    stacks:
      - [neocortex]
      - [qhorus]
      - repos: [work]
        test_slices: 2

  - id: L3
    resume: true
    timeout: 45
    stacks:
      - repos: [engine]
        test_slices: 3

  - id: L4
    resume: true
    stacks:
      - [ras, desiredstate]
      - [claudony]
      - [agency]
      - [langchain4j, workers]

  - id: L5
    stacks:
      - [ops]
      - [mosaic]
      - [drafthouse]

  - id: L6
    resume: true
    stacks:
      - [life]
      - [iot]
      - [quarkmind]
      - [devtown, aml, soc]
      - [chat-app, clinical, openclaw]

  - id: L7
    stacks:
      - [scaffold, fsitrading]
```

8 levels, 32 repos, 5 parallel runners at L6. The `engine` repo's
tests auto-distribute across 3 slices at L4. Resuming from L4 skips
L0–L3 and uses cached artifacts.

## Validation

`check-pipeline-consistency.py` validates that pipeline.yaml and the
workflow agree on levels, resume points, and repo assignments.
`check-cycles.py` detects circular dependencies in the topology.

Both run automatically in the `prepare` job.
