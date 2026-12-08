---
layout: post
title: "From YAML Editing to Visual Pipeline Builder"
date: 2026-12-08
entry_type: note
subtype: diary
projects: [mdproctor/overunity]
tags: [setup-wizard, pipeline-builder, casehub-pages, design]
series: issue-51-setup-wizard
---

# From YAML Editing to Visual Pipeline Builder

Overunity's onboarding story is currently "open your editor, write YAML,
hope you got the topology right." For a system that manages 30+ repos
across 8 pipeline levels, that's a poor first impression. Today I
designed what replaces it — a management console built on the casehub
pages component framework.

## Not a Wizard — a Console

The original issue (#45) described a setup wizard. The design session
surfaced something bigger: users don't just need help creating a
configuration once. They need to manage multiple pipeline topologies,
deploy backend infrastructure (Workers, Turso, R2), and compose custom
dashboards from different data sources. A one-shot wizard doesn't serve
that.

The console has three layers:

- **Topologies** — 1..N CI pipelines, each with its own `pipeline.yaml`
  and `overunity.yaml`
- **Infrastructure** — the deployed backend stack (Cloudflare Workers,
  storage, caching, events)
- **Dashboards** — custom views that aggregate data across projects.
  A casehub-only dashboard. A personal dashboard pulling from casehub
  and mvel. Each is a composition of data sources.

First-run detection puts new users into a guided wizard flow. Returning
users land on the pipeline topology — the centerpiece of the console.

![Console architecture](images/2026-12-08-console-architecture.svg)

## The Pipeline Builder

The pipeline topology is a leveled structure — repos go into levels,
levels run sequentially, stacks within a level run in parallel. This
is not a free-form graph. It's closer to a kanban board than a node
editor.

Casehub pages already has the building blocks. The gravity-based grid
in `pages-component/renderer` does exactly what we need: panels as
`IdRect` objects on a CSS grid with downward compaction. Drag a panel
and overlapping panels push down, then everything compacts upward to
fill gaps. The mapping is clean — levels are rows, repos are cells,
stacks are columns within a level.

We also get cross-grid drag (`releaseItem` / `acceptForeignItem`) for
the palette-to-pipeline transfer, and `pages-diagram-palette` for the
repo palette sidebar grouped by build tool.

One thing the grid doesn't have yet: spacers. The existing dividers
(new lines) separate levels visually, but proper spacers — empty rows
that persist through compaction — would make level boundaries much
clearer. That's a pages enhancement we can add in parallel. Not a
blocker; dividers work for now.

## Auto-Suggest from Dependencies

I'd originally planned manual placement with optional validation. But
for Maven projects, the POM files already contain the dependency graph.
Topological sort and bin-packing produces the level assignments
automatically. The drag-and-drop is for adjustments, not initial
creation.

The flow: scan repos → parse POM dependencies → build a DAG → assign
levels bottom-up (repos with no internal dependencies go to L0, their
dependents to L1, and so on). Repos with no dependency relationship at
the same level become parallel stacks. The user lands on a pre-populated
grid and tweaks.

Non-Maven providers work the same way — `package.json` dependencies for
npm, `Cargo.toml` for Rust. The provider-specific parsing is scoped to
each provider, but the bin-packing algorithm is universal.

## Slices and Splices

Two topology features that go beyond simple "one repo = one cell":

**Slices** — a repo like `engine` whose tests split across 3 parallel
jobs. The compile cell gets a "3sl" badge and the builder auto-generates
test slice entries at the next level. Configured via the property
palette: auto-distributed (default) or manual module assignment.

**Splices** — a repo like `qhorus` that appears at multiple levels with
different build args. The design uses ghost clones: split a repo to
create a linked clone at another level. Ghost clones share a visual
link (dashed border, matching accent colour) and each is independently
configurable. Deleting the primary removes all ghosts.

## Extension Awareness

Overunity's architecture is four pluggable extension points — providers
and backends are drop-in folders, each with an INTERFACE.md contract.
The wizard needs to know about them, not hardcode lists.

The approach: a webpack plugin scans the repo at build time and generates
`extensions-manifest.json`. The manifest catalogs every provider and
backend with its name, required config keys, and capabilities. The
build config editor's dropdowns populate from this manifest rather than
a static list. Add a new provider folder and rebuild — the wizard sees
it.

In Electron mode, live filesystem scanning supplements the static
manifest. In browser mode, the manifest is all there is.

## What Comes Next

The spec and implementation plan are written. Seven batches:

1. Data model and YAML generation (pure TypeScript, no DOM)
2. Project scaffold and app shell
3. Pipeline grid core
4. Auto-suggest engine
5. Slices and splices
6. Review screen and wizard flow
7. Live preview integration and end-to-end tests

The later epic issues fill in the screens the shell stubs out — GitHub
org scanning (#46), backend deployment (#47), File System Access (#48),
Electron wrapper (#49), cloud state (#50). Dashboard management needs
its own issue.

The interesting constraint is that this is a Lit web component app using
casehub pages packages — the same framework that powers the casehub
platform's diagram editors and dashboard builders. The pipeline builder
reuses the gravity grid math (`grid-compaction.ts`) which is pure
TypeScript with no DOM dependencies, so the core logic is fully testable
without a browser.
