---
layout: post
title: "generate-slices.py: Unbricked for Non-Casehub Projects"
date: 2026-11-29
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [generate-slices, config, portability]
---

# generate-slices.py: Unbricked for Non-Casehub Projects

Overunity's test slicing — the thing that auto-distributes a Maven
multi-module repo's tests across parallel runners — had a problem: it
only worked for casehub. The groupId `io.casehub` was hardcoded in five
places across `generate-slices.py`, meaning any project with a different
Maven groupId would get zero intra-project dependency detection, wrong
artifact naming in the generated aggregator POMs, and broken slice
assignments.

This was a blocker for the whole "reusable GitHub Action" pitch.
A consumer adds `overunity.yaml` with their `artifact-group: io/myorg`
and `org: myorg`, and the orchestrator is supposed to handle the rest.
But `generate-slices.py` ignored the config entirely and went looking
for `io.casehub` dependencies regardless.

The fix is straightforward. A new `load_config()` reads `overunity.yaml`
(via a `--config` flag, defaulting to the repo root), converts the
slash-form artifact group to dot-form for Maven matching
(`io/myorg` → `io.myorg`), and threads `group_id` and `org` through
every function that previously hardcoded casehub values.

![Before and after: hardcoded casehub references replaced with config-driven parameters](images/generate-slices-before-after.svg)

The renamed `get_project_deps()` (was `get_casehub_deps()`) now takes
the groupId to filter on. When empty — which happens in `--dry-run`
mode without a config file — it returns an empty set, treating all
modules as independent. That keeps dry-run useful for quick local
testing without requiring a config file to exist.

The aggregator POM naming follows the same pattern: `{org}-{repo}-aggregator-base`
instead of `casehub-{repo}-aggregator-base`, and `{Org} :: {repo} :: Base`
for display names. The `<groupId>` in the generated XML uses the
dot-form from config instead of the hardcoded `io.casehub`.

One thing I noticed while reading the existing test suite:
`generate-slices.py` had zero test coverage. The auto-test-slices tests
in `test-ci-scripts.py` exercise `compute-matrices.py`, not
`generate-slices.py`. The `make_temp_repo` fixture already creates POMs
with `io.example` as the groupId — which means if someone had tried to
test `generate-slices.py` against those fixtures, the hardcoded
`io.casehub` filter would have silently found no dependencies. The bug
was invisible precisely because nothing tested the script directly.

Seven new tests cover the key paths: config loading with slash-to-dot
conversion, dependency filtering by groupId, empty-groupId short-circuit,
POM generation with custom group and org values, full `process_level`
integration, and dry-run fallback with missing config.

The `version` field in generated POMs is still hardcoded to
`0.4-SNAPSHOT` — a separate concern if it ever needs to be configurable,
but not part of the casehub extraction.
