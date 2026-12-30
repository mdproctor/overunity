---
layout: post
title: "Runner DAG: Sub-Level Parallelism via depends-on-runners:"
date: 2026-12-30
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [runner-dag, pipeline, parallelism, github-actions, kie]
---

Overunity's pipeline model has always been level-to-level: every runner in level N must
finish before any runner in level N+1 starts. That barrier is clean and predictable, but
it throws away real parallelism when runners within a level have wildly different runtimes.

The KIE pipeline makes this painful. Level 2 has two kinds of work: four pnpm slices that
take ~33 minutes, and a Maven augment-assemble runner that finishes in ~20 minutes. Any
downstream Maven test work that only needs augment-assemble has been sitting idle for 13
minutes every run, waiting for pnpm to catch up. At scale — multiple runs per day across a
large team — that's a substantial tax.

The runner DAG feature eliminates it.

![Before and after the runner DAG](images/runner-dag-before-after.svg)

## The DSL

Stacks gain a `depends-on-runners:` key. It lists the upstream runner names (stack `name:`
values from earlier levels) that this stack needs before it can start:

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
        # No depends-on-runners — starts at L1-completion, same as before

  - id: L3
    stacks:
      - name: maven-tests
        repos: [incubator-kie]
        depends-on-runners: [maven-augment-assemble]   # starts at ~20m, not ~33m
      - name: pnpm-tests
        repos: [incubator-kie-tools]
        depends-on-runners: [incubator-kie-tools-slice-b, incubator-kie-tools-slice-c]
```

No other pipeline changes needed. Runners without `depends-on-runners:` behave exactly as
before.

## The design constraint — and how we worked around it

GitHub Actions `needs:` is static YAML, evaluated at workflow parse time. A reusable
workflow like reactor.yml cannot generate job definitions at runtime — the job graph is
fixed when the workflow file is committed. Dynamic matrix jobs (which reactor.yml uses
heavily) share identical `needs:` within a matrix: all entries start at the same gate.
Per-entry dependency variation is impossible with the matrix approach.

The solution: pre-declare a fixed set of numbered runner slot jobs in reactor.yml
(`runner-slot-01` through `runner-slot-08`). Each slot has a static `needs:` listing all
prior slots. At runtime, `compute-matrices.py` emits a `runner_dag` JSON array that maps
each slot to a specific runner and its upstream slot indices. The slot's `if:` condition
uses `contains()` on a sentinel-comma string to check whether its specific upstream slots
have succeeded — without knowing which upstreams they are at commit time:

```yaml
runner-slot-04:
  needs: [read-config, config, prepare, runner-slot-01, runner-slot-02, runner-slot-03]
  if: >-
    always() && !cancelled()
    && needs.config.result == 'success'
    && fromJSON(needs.config.outputs.runner-dag)[3] != null
    && (!contains(fromJSON(needs.config.outputs.runner-dag)[3].upstream_slots_str, ',0,') || needs.runner-slot-01.result == 'success')
    && (!contains(fromJSON(needs.config.outputs.runner-dag)[3].upstream_slots_str, ',1,') || needs.runner-slot-02.result == 'success')
    && (!contains(fromJSON(needs.config.outputs.runner-dag)[3].upstream_slots_str, ',2,') || needs.runner-slot-03.result == 'success')
  uses: mdproctor/overunity/.github/workflows/build-level.yml@main
  with:
    level: ${{ fromJSON(needs.config.outputs.runner-dag)[3].level }}
    matrix_json: ${{ toJSON(fromJSON(needs.config.outputs.runner-dag)[3].matrix) }}
    ...
```

The sentinel-comma format (`,0,2,` for slots 0 and 2) makes `contains(',0,')` safe even
for two-digit slot indices — no false positives from partial matches.

Pipelines without `depends-on-runners:` produce `runner_dag: []`, so all 8 slots have
`if: false` and skip in under a second. Zero overhead for existing consumers.

## What compute-matrices.py does

`build_runner_dag()` runs after all level matrices are built:

1. Scans every stack and extra-stack for `depends-on-runners:` declarations.
2. Collects all runners in the DAG: declared downstream runners and their upstream targets.
3. Topological sort (Kahn's algorithm) assigns slot indices — upstreams always get lower
   indices than their downstream dependents.
4. Builds the `runner_dag` output: `[{slot, name, level, timeout, matrix, upstream_slots,
   upstream_slots_str}]`.
5. Prunes extracted runners from their level matrices — they now run as slots, not in the
   level matrix job.

## Known limitations

Three issues were filed immediately after review:

- **#165** — if an entire level is pruned to slots, the downstream chain stalls silently
  (the level job skips, and downstream level jobs gate on its `success` result).
- **#166** — `build_runner_dag()` has no behavioral tests; the sample pipeline fixture has
  no `depends-on-runners:` declarations.
- **#167** — `resume_from` semantics are undefined for runner slots; they re-run
  unconditionally on resume rather than respecting the resume level.

And one structural note: extracted runners lose their original level gate — they start at
`prepare`-completion, not from their original level's predecessor. This is intentional for
`maven-augment-assemble` (which only needs L0 base artifacts), but users must not reference
stacks that actually depend on prior-level build output. The docs now say this explicitly.

## The result

For KIE: 13 minutes recovered per run on the Maven test path. The pnpm-tests path is
unchanged — it still waits for its specific slice dependencies, as before. Everything that
doesn't use `depends-on-runners:` is fully unchanged.
