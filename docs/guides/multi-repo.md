# Multi-repo pipeline

When your project spans multiple repos, overunity builds them in
dependency order — repos that share no dependencies build in parallel;
repos that depend on each other build in sequence.

## Add a pipeline topology file

Create `pipeline.yaml` at the root of your orchestration repo:

```yaml
levels:
  - id: L0
    stacks:
      - [shared-lib]           # builds first — others depend on it

  - id: L1
    resume: true               # resume from here on failure
    stacks:
      - [service-a, service-b] # parallel — both depend on shared-lib
      - [service-c]            # parallel with the above stack

  - id: L2
    resume: true
    stacks:
      - [app-x, app-y]         # parallel — depend on L1 output
```

Point your `overunity.yaml` at it:

```yaml
org: myorg
build:
  provider: maven
  java-version: '22'
  base-modules: [parent]
  artifact-group: io/myorg
pipeline: pipeline.yaml
```

## How it runs

1. L0 builds first. Artifacts are uploaded.
2. L1 stacks run in parallel, downloading L0 artifacts.
3. L2 runs after all of L1 succeeds.

If L1 fails, the next run resumes at L1 — L0 is skipped.

## Repo names

Names in `pipeline.yaml` are submodule directory names (or repo
slugs if you use full checkout). They must match the directory names
in your checkout.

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

## Full reference

See [../reference/pipeline-format.md](../reference/pipeline-format.md)
for the complete `pipeline.yaml` schema including slices, test-only
levels, and dependency validation.
