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
| `stacks` | list | no | — | List of stacks (see below). Omit when using `repos` + `slices`. |
| `repos` | list | no | — | Single-repo list when using `slices`. Mutually exclusive with multi-repo `stacks`. |
| `slices` | integer | no | — | Split a single large repo's modules across N parallel runners. See [Module Slices](#module-slices). |
| `provider` | string | no | global | Override the build provider for this level only (e.g. `pnpm` when global is `maven`). Enables mixed-provider pipelines. |
| `depends-on` | list | no | previous level | Explicit level dependencies (e.g. `[L2]`). Controls both execution order AND parallelism: levels with the same declared parent run concurrently. Setting L4 `depends-on: [L2]` makes L4 and L3 run in parallel — a significant wall-clock saving when L4 does not need L3's outputs. |
| `resume` | boolean | no | false | Allow resuming from this level |
| `timeout` | integer | no | 30 | Build timeout in minutes |
| `level-flags` | string | no | — | Build flags for this level only, **replacing** the global `build.flags` from `overunity.yaml`. Use when a level intentionally needs different flags (e.g. a compile-only level and an augmentation level). `extra-args` still appends to whichever flags are active. |
| `extra-args` | map | no | — | Per-repo extra build args, appended to `level-flags` (or global `build.flags` if `level-flags` is absent) |
| `names` | map | no | — | Display name overrides |
| `build-file` | map | no | — | Build file path overrides |
| `build-cmd` | map | no | — | Per-repo custom build command. Overrides the provider's default. Runs via `bash -c` so `&&` and shell syntax work. |
| `test-cmd` | map | no | — | Per-repo custom test command. Overrides the provider's default. Same `bash -c` execution. |
| `artifact-install` | list | no | — | Copy L0 Maven artifacts from `~/.m2/repository` to custom target paths before the build runs. Each entry has `filter` (path under `~/.m2/repository`) and `target` (destination path). |
| `depends-on-runners` | list | no | — | Runner DAG dependency. At the **stack level**: list of upstream runner names this stack waits for. At the **level level** (on a sliced level): applied to all generated slice entries — each slice becomes a runner-slot depending on the listed upstream runners. Mode: test levels may be fully pruned into runner-slots this way. See [Runner DAG](#runner-dag). |
| `mode` | string | no | — | `test` marks a level as test-only. Its matrix entries get `test_only: true` (calls `provider_test_cmd` instead of `provider_build_cmd`, skips artifact collection). When `build_mode=compile`, `mode: test` levels are excluded from the DAG entirely — they only run in `full` or `test` builds. The fully-pruned constraint is relaxed for `mode: test` levels: all stacks may depend on upstream runners. |
| `run-when` | list | no | see below | Which `build_mode` values include this level. Defaults: `mode: test` levels → `[full, test]`; compile levels → `[compile, full, test]`. Use to add custom modes (e.g. `[full, nightly]`). |
| `os-matrix` | list | no | — | Runner OS values for multi-platform testing. **`mode: test` only** — ignored on compile levels. E.g. `[ubuntu-latest, macos-latest, windows-latest]`. |
| `java-matrix` | list | no | — | Java version values for multi-JVM testing. **`mode: test` only**. E.g. `['17', '21', '25']`. |
| `matrix-when` | list | no | always | Which `build_mode` values expand the full `os-matrix × java-matrix` cross-product. When omitted, matrix is always expanded. When set (e.g. `[nightly]`), other modes run single-combo. |

### Multi-platform matrix fields

`os-matrix` and `java-matrix` only apply to `mode: test` levels. When both are declared and `matrix-when` matches the current build_mode, each test runner is a cross-product entry: `slice_labels × os_matrix × java_matrix`. Entry names follow `{base}-{os_short}-java{version}` (e.g. `kie-tests-a-ubuntu-java17`).

When matrix is expanded, `depends-on-runners` is suppressed on the generated entries — they become regular level matrix jobs rather than runner-slots (keeps DAG within the 8-slot limit on nightly builds where latency is less critical).

**Example — KIE nightly matrix:**

```yaml
levels:
  - id: L1
    stacks: [[incubator-kie]]          # compile once on ubuntu/java21

  - id: L3
    mode: test
    run-when: [full, nightly]          # run on both full and nightly
    os-matrix: [ubuntu-latest, macos-latest, windows-latest]
    java-matrix: ['17', '21', '25']
    matrix-when: [nightly]             # expand 9-way only on nightly
    slices: 4
    # full build: 4 runner-slots (single combo, depends-on-runners active)
    # nightly:   36 regular matrix entries (9 combos × 4 slices, no DAG opt)
```

Trigger nightly: `gh workflow run reactor.yml -f build_mode=nightly`

**Example — MVEL (single-repo, all tests on nightly):**

```yaml
levels:
  - id: L1
    stacks: [[mvel]]

  - id: L2
    mode: test
    os-matrix: [ubuntu-latest, macos-latest, windows-latest]
    java-matrix: ['17', '21', '25']
    matrix-when: [nightly]
    # full build: 1 runner (single combo)
    # nightly:   9 runners (9 combos)
```

## Concurrent Level Execution

Two levels run concurrently when they share the same declared parent in `depends-on`. The classic pattern is making two independent processing stages (e.g. Quarkus augmentation and Assembly) fan out from the same compile level:

```yaml
levels:
  - id: L1
    stacks: [...]         # Maven compile

  - id: L2
    depends-on: [L1]      # pnpm build — concurrent with L3
    repos: [kie-tools]
    slices: 4
    provider: pnpm

  - id: L3
    depends-on: [L2]      # Quarkus augmentation — starts when L2 finishes
    stacks: [...]

  - id: L4
    depends-on: [L2]      # Assembly — concurrent with L3 (both need L2, not each other)
    stacks: [...]

  - id: L5
    depends-on: [L3, L4]  # Waits for BOTH L3 and L4 to complete
    stacks: [...]
```

overunity detects the `depends-on: [L2]` for L4 at the start of each run and routes it to the concurrent execution slot automatically. No reactor.yml changes needed.

**When to use this:** When two levels both depend on the previous level's artifacts but not on each other's. If L4 Assembly re-runs augmentation from `~/.m2` rather than consuming L3's `target/` outputs, it qualifies.

**How to verify safety:** Run the levels concurrently and check that both succeed. If L4 fails with "artifact not found" errors pointing to L3 outputs, it needs the sequential dependency.

---

## Runner DAG

`depends-on-runners:` enables sub-level parallelism: a stack declares which specific upstream runners it needs, rather than waiting for the entire prior level.

**When to use it:** When some runners in level N+1 only need a subset of level N's runners. Classic KIE example: `maven-augment-assemble` finishes in ~20m while pnpm slices take ~33m. Any downstream Maven work that only needs augment-assemble can start 13 minutes earlier.

```yaml
levels:
  - id: L2
    slices: 4
    provider: pnpm
    repos: [incubator-kie-tools]
    extra-stacks:
      - name: maven-augment-assemble
        repos: [incubator-kie]
        build-cmd:
          incubator-kie: bash scripts/build-kie-augment-assemble.sh
        # No depends-on-runners — starts with the full level (at L1 completion)

  - id: L3
    stacks:
      - name: maven-tests
        repos: [incubator-kie]
        depends-on-runners: [maven-augment-assemble]   # starts at ~20m, not ~33m
      - name: pnpm-tests
        repos: [incubator-kie-tools]
        depends-on-runners: [incubator-kie-tools-slice-b, incubator-kie-tools-slice-c]
```

**How it works:** Stacks referenced in `depends-on-runners:` and their upstream targets are extracted from the level matrix into pre-declared named runner-slot jobs in reactor.yml. Each slot starts as soon as its declared upstreams complete, using GitHub Actions `needs:` + `if: contains()` to gate on specific upstream slots. All other runners remain in the existing level matrix with unchanged behavior.

**Constraints:**
- Max 8 runners in a DAG (matches pre-declared runner-slot count in reactor.yml). To expand: add runner-slot-09 through runner-slot-16 in reactor.yml, increase `MAX_RUNNER_DAG_SLOTS` in `compute-matrices.py`, and raise the expression threshold in `test-ci-scripts.py`.
- Runner names must match the `name:` field of a stack in an earlier level.
- Cross-level dependencies only (a stack can't depend on runners in its own level).
- **Extracted runners lose their original level gate.** When a stack is assigned to a runner slot, it starts at `prepare`-completion — not at its original level's gate. This means extracted runners must be self-contained or only need base L0 artifacts. Do not reference stacks that depend on prior-level build output: they will start before that output exists and fail with artifact-not-found errors at runtime. The KIE `maven-augment-assemble` use case is safe because it only needs L0 base artifacts (parent POM, BOM).
- **Every level must retain at least one non-DAG stack** — unless `mode: test`. A level where all stacks are referenced in `depends-on-runners:` lists is fully pruned: its matrix is deleted, downstream levels gate on `needs.levelN.result == 'success'` which is never set, and the entire build chain stalls silently. `compute-matrices.py` raises a `ValueError` at build time when this condition is detected. Exception: `mode: test` levels may be fully pruned — test failures don't gate downstream levels (the pipeline reports results but continues), so the level's matrix being skipped is safe. The finalize job waits for all runner-slots directly.

---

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

## Build Command Overrides

When a repo doesn't follow the provider's standard build script — for example,
a pnpm workspace that uses a custom bootstrap step instead of `pnpm run build`:

```yaml
- id: L1
  provider: pnpm
  build-cmd:
    my-tools: "pnpm -C my-tools install --frozen-lockfile && pnpm -C my-tools run --recursive build:prod"
  stacks:
    - [my-tools]
```

The command runs via `bash -c`, so `&&`, environment variables, and other shell
syntax are supported. `test-cmd` works the same way for the test phase.

## Artifact Install

Some tools expect Maven artifacts in locations other than `~/.m2/repository`. Use
`artifact-install` to copy L0 artifacts from the standard Maven local repo to any
path the build tool checks.

```yaml
levels:
  - id: L1
    provider: pnpm
    artifact-install:
      - filter: "org/kie"
        target: "incubator-kie-tools/packages/drools-and-kogito/dist/1st-party-m2/repository"
      - filter: "org/drools"
        target: "incubator-kie-tools/packages/drools-and-kogito/dist/1st-party-m2/repository"
```

Each entry:
- `filter` — path under `~/.m2/repository` to copy (e.g. `org/kie` copies all `org/kie/**`)
- `target` — destination directory (created if missing; merged if already exists)

The step runs after L0 artifacts are merged into `~/.m2` and before the build command.
If `filter` path is not in `~/.m2`, a warning is printed but the build continues.

## Module Slices

For large Maven or Gradle repos with many modules, splitting the build
across N parallel runners reduces wall time from serial-all to max(slice-time).
There are two approaches — choose based on project complexity.

### Strategy A: Level-based slicing (recommended for complex projects)

Split the build across **two levels**: a base level for foundational modules,
then N parallel stacks for independent slices. Uses standard pipeline mechanisms
with no additional infrastructure.

```yaml
levels:
  # L1: base modules — foundational things everything depends on
  - id: L1
    stacks:
      - repos: [incubator-kie]
        name: base
        extra-args: "-pl kie-parent,drools-bom,kie-api -am"  # -am builds transitive deps

  # L2: N parallel stacks, each building an independent group
  #     L1 artifacts are available so -am is not needed here
  - id: L2
    depends-on: [L1]
    stacks:
      - repos: [incubator-kie]
        name: slice-a
        extra-args: "-pl drools-core,drools-compiler,drools-commands"
      - repos: [incubator-kie]
        name: slice-b
        extra-args: "-pl optaplanner-core,optaplanner-persistence"
      - repos: [incubator-kie]
        name: slice-c
        extra-args: "-pl jbpm-flow,jbpm-human-task"
```

This is the **proven pattern** (used for `qhorus` in casehub-all with
`extra-args: "-pl api -am"`). The setup wizard generates these stacks
automatically from `generate-slices.py --dry-run` output.

**When to use:** Projects with SNAPSHOT BOM imports between modules, Maven
plugin dependencies on project-internal JARs, or multiple Maven groups
(e.g. `org.kie` + `org.jbpm` + `org.drools`). If your BOM POMs are listed
in `base-modules`, the SNAPSHOT BOM initialization race doesn't occur — no
workarounds (`-fae`, aggregator XML) are needed.

### Strategy B: Automatic `slices: N` (simpler projects)

For projects without cross-group dependencies or profile-conditional modules,
`slices: N` assigns modules automatically at build time:

```yaml
levels:
  - id: L1
    repos: [my-service]     # single-repo level
    slices: 4               # split across 4 parallel runners
```

`repos:` must contain exactly one repo when `slices:` is set.

**How modules are assigned** (`generate-slices.py`):
1. Discovers top-level `<modules>` entries from the root pom.xml (profile-conditional
   modules in `<profiles>` are excluded — they may not be in the default reactor)
2. Builds the intra-repo dependency graph using `artifact-sweep-path` as the groupId filter
   (use `artifact-sweep-path: org` for multi-group projects to capture cross-group deps
   like `org.kie → org.drools`; falls back to `artifact-group` if not set)
3. Modules with more than 2 direct intra-repo dependents go into "base"
4. Remaining modules are grouped into connected components and bin-packed into N slices

**`artifact-sweep-path` is required for multi-group projects.** Without it, cross-group
dependencies (e.g. `org.kie:kie-memory-compiler → org.drools:drools-util`) are invisible
and modules may be assigned to wrong slices. Set in `overunity.yaml`:
```yaml
build:
  artifact-group: org/kie           # warm-cache exclude — keep narrow
  artifact-sweep-path: org          # dependency graph — broad enough to cover all groups
```

**Projected speedup** — wall-clock ≈ base time + longest slice time. For a
101-module repo with `slices: 4`: ~3 min base + ~16 min/slice ≈ 20 min total
vs ~90 min serial.

**Dry-run** (preview without CI):
```bash
python3 .overunity/scripts/generate-slices.py --dry-run \
  --pipeline docs/pipeline.yaml --config overunity.yaml
```

The setup wizard runs this automatically and lets you tune the slice count
before writing files.

**When to use:** Single-group Maven projects, Gradle projects, projects without
internal Maven plugin JARs as plugin dependencies.

### Slice Pins

Override automatic module-to-slice assignment for specific modules.
Use when the auto-balancer places a heavy module in the wrong slice
or when two modules must share a slice (e.g. one generates code the
other compiles).

```yaml
- id: L2
  repos: [my-repo]
  slices: 4
  slice-pins:
    my-heavy-module: a          # always goes to slice-a
    my-codegen-consumer: b      # always goes to slice-b with its generator
    my-codegen-generator: b
```

Pinned modules are placed first; remaining modules are bin-packed
around them. Pin names must match module directory names. Slice
labels are lowercase letters (`a` through `z`).

### Slice Excludes

Remove specific packages from slice assignments entirely. Overunity
adds negation filters (`--filter '!@pkg'` for pnpm, exclusions from
`-pl` for Maven) so the build skips them automatically.

```yaml
- id: L2
  repos: [my-tools]
  slices: 6
  provider: pnpm
  slice-excludes:
    - "@my-scope/problem-package"     # npm package name
    - "@my-scope/manual-build-pkg"
```

**When to use:** Packages that need manual pre-build before the
recursive workspace build — self-referential imports in pnpm isolated
mode, broken `${configDir}` resolution in TypeScript configs, or
packages whose `build:prod` script has side effects incompatible with
filtered execution. The build script handles these packages manually,
then `slice-excludes` keeps them out of the filtered pnpm build.

For pnpm providers, names are npm package names (e.g.
`@kie-tools-core/envelope-bus`). For Maven, names are module directory
paths (e.g. `my-module/sub-module`).

## Parallelism with `depends-on`

By default, levels run sequentially (level N+1 waits for level N). Use `depends-on:` to
express that two levels share a common ancestor but don't depend on each other — enabling
true parallel execution.

```yaml
levels:
  - id: L1   # compile
  - id: L2   # compile chains (after L1)
    depends-on: [L1]
  - id: L3   # Quarkus augmentation (after L2)
    depends-on: [L2]
  - id: L4   # pnpm tools (after L2 — NOT after L3!)
    depends-on: [L2]  # runs in PARALLEL with L3
  - id: L5   # assembly (after augmentation)
    depends-on: [L3]
```

L3 (augmentation, ~12m) and L4 (pnpm, ~2m) both start immediately after L2 completes.
L5 (assembly) waits for L3 (needs augmented JARs). Net saving: L4's wall time disappears.

**Quarkus augmentation with `-T 1C`:** In a monolithic single-Maven-invocation build,
augmentation must be sequential because `*-deployment` JARs from one module may not be
installed when another module starts augmenting. In a **separated pipeline** (compile levels
complete before augmentation starts), all JARs are pre-installed in `~/.m2` before
augmentation begins. The race condition does not exist. Add `-T 1C` to the augmentation
level's `level-flags` safely:

```yaml
- id: L3
  depends-on: [L2]
  level-flags: "-T 1C -fae -DskipTests ... -Dmaven.assembly.skip=true"
  stacks:
    - [incubator-kie]
```

**Expected improvement:** Sequential augmentation ~25m → parallel augmentation with `-T 1C` ~12m.

**Regenerate the topological compile levels** when module structure changes:
```bash
OVERUNITY_BUILD_PROVIDER=maven python3 scripts/generate-slices.py \
  --pipeline-fragment --collapse \
  --pipeline docs/pipeline.yaml --config overunity.yaml \
  --max-runners 4 --start-level 1 --level L1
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
- `level_provider` — per-level provider (from `provider:` field, absent if using global)
- `build_cmd_overrides` — JSON dict of per-repo build commands (from `build-cmd:`)
- `test_cmd_overrides` — JSON dict of per-repo test commands (from `test-cmd:`)
- `artifact_install` — JSON array of `{filter, target}` entries (from `artifact-install:`)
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

## Setup Wizard / Installer Detection (#149)

The setup wizard (`generate-slices.py --pipeline-fragment`) automatically computes
the optimal pipeline structure. Here is what it detects and how it generates the config:

| What to detect | How | Config generated |
|---|---|---|
| Multi-Maven-group project | `artifact-group` covers only one group; build fails on cross-group deps | Add `artifact-sweep-path: org` |
| Profile-conditional modules | `//m:modules/m:module` xpath finds profile-nested modules that aren't in default reactor | Excluded automatically (direct-child xpath) |
| Plugin dependency modules | `<plugin><dependencies>` not in `<dependencies>` | Add `-am` to that level, or put in earlier topological level |
| SNAPSHOT BOM imports between modules | Aggregator XML fails at build time | Use `-pl` on main pom.xml (not aggregator XML) |
| Quarkus augmentation level | Level has Quarkus flags but no `-T 1C` and comes after a compile level | Add `-T 1C` — safe because all JARs pre-installed |
| pnpm tools parallel with augmentation | pnpm needs L1/L2 JARs but NOT augmented JARs | Set `depends-on: [L2]` on pnpm level, not `[L3]` |
| Independent compile levels | Topological analysis shows two branches from common root | Use `depends-on:` to express both branches; reactor.yml runs them in parallel |

**Key installer commands:**

```bash
# Compute topological compile levels (2-level collapsed output)
OVERUNITY_BUILD_PROVIDER=maven python3 scripts/generate-slices.py \
  --pipeline-fragment --collapse \
  --pipeline docs/pipeline.yaml --config overunity.yaml \
  --max-runners 4 --start-level 1

# Check if any profile-conditional modules crept in (should be empty)
python3 scripts/generate-slices.py --dry-run --pipeline docs/pipeline.yaml \
  --config overunity.yaml | grep "/"

# Validate the generated pipeline
python3 scripts/check-pipeline-consistency.py \
  --pipeline docs/pipeline.yaml --config overunity.yaml --fail-on-error
```
