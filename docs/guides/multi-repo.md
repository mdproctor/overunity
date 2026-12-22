# Multi-repo pipeline

When your project spans multiple repos, overunity builds them in
dependency order — repos that share no dependencies build in parallel;
repos that depend on each other build in sequence.

## Guided setup (recommended)

Run the setup wizard from an empty directory:

```bash
mkdir myproject-all && cd myproject-all
npx github:mdproctor/overunity setup
```

Select "multi-repo pipeline: yes". The wizard will ask for:
- **Orchestration repo name** — where `kie-all` / `myproject-all` lives (e.g. `myorg/myproject-all`)
- **Local path** — where to create it on disk
- **Target repos** — the repos to orchestrate (one per line)
- **Artifact group** — your Maven/Gradle groupId in path form (e.g. `org/kie` for `org.kie`). Required for correct slice analysis.
- **Base org** — if target repos are in a different org from the orchestration repo (cross-org is supported)

The wizard then:
1. Creates `myorg/myproject-all` on GitHub and initialises it locally
2. Adds each target repo as a git submodule
3. Runs **slice analysis** — shows module distribution and projected build time, lets you tune slice count
4. Writes `overunity.yaml`, `docs/pipeline.yaml`, `.github/workflows/ci.yml`
5. Commits and pushes — pipeline is live

## Manual setup

### 1. Create the orchestration repo

```bash
gh repo create myorg/myproject-all --public
mkdir myproject-all && cd myproject-all
git init && git remote add origin https://github.com/myorg/myproject-all.git
```

### 2. Add target repos as submodules

```bash
git submodule add https://github.com/myorg/shared-lib
git submodule add https://github.com/myorg/service-a
git submodule add https://github.com/myorg/service-b
```

### 3. Create the pipeline topology

```yaml
# docs/pipeline.yaml
levels:
  - id: L0
    stacks:
      - [shared-lib]           # builds first — others depend on it

  - id: L1
    resume: true               # resume from here on failure
    stacks:
      - [service-a, service-b] # parallel — both depend on shared-lib
      - [service-c]            # parallel with the above stack
```

### 4. Create overunity.yaml

```yaml
org: myorg
build:
  provider: maven         # global provider — applies to all levels unless overridden
  java-version: '22'
  base-modules: [parent]
  artifact-group: io/myorg   # required for slice dependency analysis
pipeline: docs/pipeline.yaml
```

**Mixed-provider pipelines** — when levels use different build tools, set the
global provider to the most common one and override per level:

```yaml
# overunity.yaml — global is maven (for L0)
org: kie-overunity
build:
  provider: maven
  java-version: '21'
  artifact-group: org/kie
  node-version: '24'      # also install Node (used by L1)
pipeline: docs/pipeline.yaml
```

```yaml
# docs/pipeline.yaml — L0 maven, L1 pnpm
levels:
  - id: L0
    repos: [incubator-kie]
    slices: 4

  - id: L1
    depends-on: [L0]
    provider: pnpm           # overrides maven for this level
    artifact-install:        # copy L0 Maven artifacts where L1 tools expect them
      - filter: "org/kie"
        target: "incubator-kie-tools/packages/drools-and-kogito/dist/1st-party-m2/repository"
      - filter: "org/drools"
        target: "incubator-kie-tools/packages/drools-and-kogito/dist/1st-party-m2/repository"
    build-cmd:
      incubator-kie-tools: "bash scripts/build-kie-tools.sh"
    stacks:
      - [incubator-kie-tools]
```

### 5. Add CI workflow

```yaml
# .github/workflows/ci.yml
name: CI
on:
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      resume_from:
        description: 'Resume from level (e.g. L1)'
        required: false
        default: ''

permissions:
  contents: write
  packages: read
  actions: write

jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
      resume_from: ${{ inputs.resume_from || '' }}
    secrets:
      GH_PAT: ${{ secrets.GH_PAT }}
      DASHBOARD_TOKEN: ${{ secrets.DASHBOARD_TOKEN }}
```

> **Cross-org note:** `secrets: inherit` only works when the calling workflow and
> `reactor.yml` are in the same org. For cross-org setups (e.g. `kie-overunity/kie-all`
> calling `mdproctor/overunity`), pass secrets explicitly as shown above.

> **GH_PAT is required** — set it on your orchestration repo before triggering a build:
>
> ```bash
> gh secret set GH_PAT --repo myorg/myproject-all
> ```
>
> Required scopes: `repo`, `workflow`, `read:packages`. Without it: Maven dependencies on
> GitHub Packages fail with 403, cross-org workflow calls fail, and dashboard gh-pages
> pushes fail. See [configuration reference](../reference/configuration.md#secrets) for details.

## Intra-repo module parallelism (slices)

For large Maven/Gradle repos with many modules, `slices` splits the
module build across parallel runners within a single level. The setup
wizard runs this analysis automatically; you can also run it manually:

```bash
python3 .overunity/scripts/generate-slices.py --dry-run \
  --pipeline docs/pipeline.yaml --config overunity.yaml
```

Output:

```
L0 (incubator-kie): 101 modules → base(3, est 3 min) + 4 slices
  slice a: 25 modules, est 16.5 min
  slice b: 25 modules, est 16.5 min
  slice c: 25 modules, est 16.0 min
  slice d: 24 modules, est 16.0 min
```

**How it works:**
- Modules depended on by more than 2 others go into "base" (built first on every runner)
- Remaining modules are grouped into connected components and bin-packed into N balanced slices
- Each slice runs on its own GitHub Actions runner in parallel
- Wall-clock time ≈ base time + longest slice time

Configure slices in `pipeline.yaml`:

```yaml
levels:
  - id: L0
    repos: [incubator-kie]
    slices: 4
```

**`artifact-group` is required** for slice dependency analysis. Without
it, `generate-slices.py` treats all modules as independent (no base,
random distribution). Set it to your Maven groupId with dots replaced
by slashes: `org.kie` → `org/kie`, `io.myorg` → `io/myorg`.

## Cross-org setup

The orchestration repo and target repos can be in different orgs. This
is the standard pattern for community adoption before an upstream project
officially owns the pipeline:

```
apache/incubator-kie       ← target repo (you don't control this)
kie-overunity/kie-all      ← orchestration repo (you control this)
```

The installer handles this via the "base org for repo URLs" prompt. In
`overunity.yaml` and `.gitmodules`, the target repo URLs reference the
correct org:

```ini
# .gitmodules
[submodule "incubator-kie"]
  path = incubator-kie
  url = https://github.com/kie-overunity/incubator-kie
```

Fork the target repos into the org you control first, then point the
submodules at the forks.

## How it runs

1. L0 builds first. Artifacts are uploaded.
2. L1 stacks run in parallel, downloading L0 artifacts.
3. L2 runs after all of L1 succeeds.

If L1 fails, the next run resumes at L1 — L0 is skipped.

## Repo names

Names in `pipeline.yaml` are submodule directory names. They must match
the directory the submodule is checked out into.

## Per-repo overrides

Override build file or extra args for specific repos:

```yaml
# pipeline.yaml
levels:
  - id: L2
    build-file:
      my-service: my-service/server/pom.xml
    extra-args:
      my-service: "-pl api -am"
    stacks:
      - [my-service]
```

## Maven flags for large pipelines

For Maven pipelines with 50+ modules or Quarkus projects, see the [Maven provider flags documentation](../reference/providers.md#build-flags-for-large-maven-projects) for guidance on:

- Using `-fn` (fail-never) when integration test modules require external services
- Avoiding `-DinstallAtEnd=true` with Quarkus (breaks inter-module Quarkus deployment JAR resolution)

## Full reference

See [../reference/pipeline-format.md](../reference/pipeline-format.md)
for the complete `pipeline.yaml` schema.
