# Setup Wizard — Core UI & Visual Pipeline Builder

**Issue:** #45 (part of epic #51)
**Date:** 2026-12-08
**Branch:** issue-51-setup-wizard

## Overview

A management console for overunity, built as a Lit web component SPA on
the casehub pages framework. Three-layer architecture: Topologies (1..N
CI pipelines), Infrastructure (backend deployments), Dashboards (custom
views). This spec covers the app shell, navigation, topology management,
and the visual pipeline builder — the core of the console.

The console serves two modes:
- **First-run wizard**: guided step-by-step flow for initial setup
- **Management mode**: topology-centered workspace for editing existing
  configurations, managing infrastructure, and creating dashboards

## Architecture

### Tech stack

| Layer | Technology |
|-------|-----------|
| Framework | Lit (web components), casehub pages ecosystem |
| Wizard flow | `pages-step-wizard` |
| Pipeline builder | Gravity-based grid (`pages-component/renderer`) |
| Repo palette | `pages-diagram-palette` + cross-grid drag |
| Property editing | `pages-property-palette` (JSON Schema driven) |
| Live preview | `<overunity-pipeline>` web component (existing) |
| Theming | `pages-ui-tokens` (OKLCH design tokens) |
| UI primitives | `pages-ui-components` |
| Build | Webpack (`pages-webpack-base`) |
| State | IndexedDB, localStorage, URL hash |

### Directory structure

```
wizard/
  package.json
  webpack.config.js
  tsconfig.json
  src/
    index.html
    main.ts                      # app entry point
    app-shell.ts                 # <overunity-console> root element
    sidebar/
      sidebar-nav.ts             # three-section sidebar
      topology-list.ts           # topology CRUD list
      infra-list.ts              # infrastructure list (stub)
      dashboard-list.ts          # dashboard list (stub)
    topology/
      topology-builder.ts        # pipeline builder screen
      topology-review.ts         # generated YAML review
      pipeline-grid.ts           # gravity grid adapted for pipeline levels
      repo-palette.ts            # repo palette sidebar
      level-divider.ts           # level spacer/divider component
      ghost-clone.ts             # splice visual linking
      slice-indicator.ts         # test slice badge + auto-generation
      auto-suggest.ts            # dependency analysis → level assignment
    wizard/
      setup-wizard.ts            # first-run wizard flow
      wizard-steps.ts            # step definitions
    config/
      build-config.ts            # overunity.yaml build section editor
      backend-config.ts          # backend config (stub, #47)
    shared/
      state.ts                   # IndexedDB workspace store
      types.ts                   # data model types
      yaml-generator.ts          # workspace → YAML output
      capability-detect.ts       # Electron vs browser vs download
  test/
    topology-builder.test.ts
    auto-suggest.test.ts
    yaml-generator.test.ts
    pipeline-grid.test.ts
```

## App Shell

### `<overunity-console>` root element

Single-page app. Layout:

```
┌──────────┬─────────────────────────────────┐
│          │                                 │
│ Sidebar  │   Main content area             │
│          │                                 │
│ Topol.   │   (topology builder /           │
│  ├ ch-all│    wizard / review / config)    │
│  ├ mvel  │                                 │
│  └ + Add │                                 │
│          │                                 │
│ Infra    │                                 │
│  ├ Dash  │                                 │
│  ├ Store │                                 │
│  └ ...   │                                 │
│          │                                 │
│ Dashb.   │                                 │
│  ├ ch-ci │                                 │
│  └ + New │                                 │
│          │                                 │
└──────────┴─────────────────────────────────┘
```

### Sidebar navigation

Three collapsible sections:

1. **Topologies** — managed CI pipelines. Each item shows topology name
   and repo count. Click opens the pipeline builder. Context menu:
   rename, duplicate, delete, export. "+ Add topology" triggers either
   the wizard (first topology) or a new-topology dialog.

2. **Infrastructure** — backend deployments. Stub in #45 — shows
   placeholder items. Populated by #47 (backend configuration and
   deployment screens).

3. **Dashboards** — custom dashboard deployments. Stub in #45. Each
   dashboard has a name and list of data sources. Creating/editing
   dashboards is a future issue.

### Routing

URL hash routing for deep-linking:

```
#/topology/{id}          → pipeline builder for topology
#/topology/{id}/review   → generated YAML review
#/topology/{id}/config   → build configuration
#/wizard                 → first-run wizard
#/infra/{id}             → infrastructure detail (stub)
#/dashboard/{id}         → dashboard config (stub)
```

### First-run detection

On load, check IndexedDB for existing workspace. If empty, redirect to
`#/wizard` and enter `pages-step-wizard` guided flow:

1. **Connect** — configure GitHub org (OAuth in #46, manual entry in #45)
2. **Detect** — enter repos or scan (scanning in #46, manual in #45)
3. **Topology** — pipeline builder (the core deliverable)
4. **Configure** — build settings (provider, java/node version, etc.)
5. **Review** — generated YAML output
6. **Apply** — download or write files (File System Access in #48)

Steps 1-2 have manual entry fallbacks in #45 that the later issues
replace with automation.

## Pipeline Builder

The centerpiece of the console. A visual editor for `pipeline.yaml`
topology.

### Layout

```
┌──────────────┬─────────────────────────┬──────────────┐
│              │                         │              │
│ Repo palette │   Pipeline grid         │  Property    │
│              │                         │  palette     │
│ ┌──────────┐ │  ┌─────────────────┐    │              │
│ │ Maven    │ │  │ L0: platform    │    │ Selected:    │
│ │  parent  │ │  ├─────────────────┤    │  engine      │
│ │  platfrm │ │  │ L1: ledger      │    │              │
│ │  engine  │ │  │     connectors  │    │ Build file:  │
│ │  work    │ │  │     worker      │    │  pom.xml     │
│ │  ...     │ │  ├─────────────────┤    │              │
│ ├──────────┤ │  │ L2: neocortex   │    │ Extra args:  │
│ │ npm      │ │  │     work [2sl]  │    │              │
│ │  chat-app│ │  ├─────────────────┤    │ Test slices: │
│ │  ...     │ │  │ L3: engine [3sl]│    │  3           │
│ └──────────┘ │  │     ...         │    │              │
│              │  └─────────────────┘    │ Timeout:     │
│              │                         │  30 min      │
│              │  ┌─────────────────┐    │              │
│              │  │ Live preview    │    │              │
│              │  │ <overunity-     │    │              │
│              │  │  pipeline>      │    │              │
│              │  └─────────────────┘    │              │
│              │                         │              │
└──────────────┴─────────────────────────┴──────────────┘
```

### Gravity grid adaptation

The gravity-based grid from `pages-component/renderer` adapted for
pipeline topology:

| Grid concept | Pipeline mapping |
|-------------|-----------------|
| Row | Level position |
| Column | Stack position (parallel repos) |
| Cell | Repo entry |
| Spacer | Level boundary (pages enhancement) |
| Cross-grid drag | Palette → pipeline transfer |

**Spacers (pages enhancement needed):** Empty rows that persist through
gravity compaction. When cells are moved, compaction operates within
level groups (between spacers), not across the entire grid. Each spacer
carries the level ID (L0, L1, ...) and level properties (resume, timeout).

**Cell operations:**
- Drag between levels (changes level assignment)
- Drag within a level (changes stack/column position)
- Move up/down via keyboard or buttons
- Select + property palette for per-repo config
- Cross-grid drag from palette to add new repos

### Auto-suggest from dependencies

When repos are added (via palette or scanning), the builder automatically
assigns levels using dependency analysis:

1. **Extract dependencies** per provider:
   - Maven: parse `pom.xml` `<dependency>` and `<parent>` elements
   - npm: parse `package.json` `dependencies` and `devDependencies`
   - Gradle: parse `build.gradle` `dependencies` block
   - Rust: parse `Cargo.toml` `[dependencies]`
   - Custom: manual assignment only

2. **Build dependency graph**: directed acyclic graph where edge A→B
   means "A depends on B" (B must build before A).

3. **Topological sort + bin-pack**: assign levels bottom-up. Repos with
   no internal dependencies go to L0. Repos depending only on L0 go to
   L1. Repos with no dependency relationship to each other at the same
   level become parallel stacks (columns).

4. **Populate grid**: place cells into the grid at their auto-assigned
   positions. User reviews and adjusts.

The auto-suggest runs on initial population and can be re-triggered after
manual edits (button: "Re-analyze dependencies"). Re-triggering preserves
repos that the user has manually moved — only repos without the
`manuallyPlaced` flag are re-assigned.

### Slices

A repo's tests can be split across N parallel jobs. Configured via the
property palette on the repo cell.

**Visual representation:**
- Compile cell shows a badge: "3 slices"
- Below the compile level, the preview shows N test slice entries
- Slice mode: auto-distributed (default) or manual (assign modules)

**Data model:**
```typescript
interface SliceConfig {
  mode: 'auto' | 'manual';
  count?: number;                // auto mode
  slices?: ManualSlice[];        // manual mode
  pin?: PinnedSlice[];           // auto mode with pinning
}

interface ManualSlice {
  name: string;
  modules: string;               // comma-separated
}

interface PinnedSlice {
  slice: number;
  modules: string[];
}
```

**Property palette UI for slices:**
- Toggle: "Enable test slicing"
- Mode selector: Auto / Manual
- Auto: slice count input + optional pin assignments
- Manual: list of named slices with module assignments

### Splices (ghost clones)

A repo that participates at multiple pipeline levels (like qhorus at L1
and L2 with different build args).

**Creating a splice:**
1. Select a repo cell in the grid
2. Action: "Add to another level" (context menu or property palette)
3. A ghost clone appears at the target level
4. Ghost clones share a visual link (matching accent color, optional
   dashed connector between levels)

**Data model:**
```typescript
interface RepoEntry {
  id: string;
  name: string;
  displayName?: string;
  provider: string;
  appearances: LevelAppearance[];
}

interface LevelAppearance {
  levelId: string;
  buildFile?: string;
  extraArgs?: string;
  stackPosition?: number;
}
```

**Visual treatment:**
- Primary cell: solid border, full opacity
- Ghost clone: dashed border, slightly reduced opacity, same accent color
- Both are independently selectable and configurable
- Deleting the primary removes all ghosts; deleting a ghost removes
  only that level appearance

### Live preview

The existing `<overunity-pipeline>` web component renders the topology
in real-time below the grid. As the user drags repos between levels,
the preview updates immediately. The preview shows:

- Level structure with fan-in/fan-out connectors
- Repo names in phase boxes
- Stack parallelism (side-by-side phases)
- Test slice entries (when configured)
- Splice appearances at multiple levels

### Review screen

Split-pane view:

```
┌────────────────────┬────────────────────┐
│ pipeline.yaml      │ overunity.yaml     │
│                    │                    │
│ levels:            │ org: casehub       │
│   - id: L0         │ build:             │
│     stacks:        │   provider: maven  │
│       - [platform] │   java-version: 22 │
│   - id: L1         │   base-modules:    │
│     ...            │     - parent       │
│                    │   ...              │
└────────────────────┴────────────────────┘
```

Features:
- Syntax-highlighted YAML
- Copy to clipboard buttons
- Download as files
- Diff view when editing existing configuration (shows what changed)
- Generated `.github/workflows/ci.yml` one-liner

## Data Model

### Workspace (top-level IndexedDB store)

```typescript
interface Workspace {
  id: string;
  name: string;
  topologies: Topology[];
  infrastructure: InfraConfig[];   // stub in #45
  dashboards: DashboardConfig[];   // stub in #45
  preferences: Preferences;
}

interface Topology {
  id: string;
  name: string;
  org: string;
  topologyId?: string;             // DNS label for multi-topology
  repos: RepoEntry[];
  levels: Level[];
  buildConfig: BuildConfig;
  backendRefs: BackendRef[];
  overrides: Record<string, RepoOverride>;
}

interface Level {
  id: string;
  stacks: Stack[];
  resume: boolean;
  timeout: number;
  names?: Record<string, string>;
  extraArgs?: Record<string, string>;
  buildFile?: Record<string, string>;
}

interface Stack {
  repos: string[];
  testSlices?: SliceConfig;
}

interface BuildConfig {
  provider: string;
  javaVersion?: string;
  nodeVersion?: string;
  baseModules: string[];
  artifactGroup: string;
  testTiming: 'skip' | 'per-level' | 'after-pipeline';
  flakyDetection: boolean;
  mavenMirror?: string;
  mavenProxy?: string;
  mirrorSeed?: string[];
  mirrorPrime?: string[];
  submoduleDepth: number;
  cachePath?: string;
  extraCachePath?: string;
  extraCacheKey?: string;
  extraWarmCommands?: string[];
}

interface RepoOverride {
  buildFile?: string;
  skipTests?: boolean;
  timeout?: number;
}

interface BackendRef {
  type: 'dashboard' | 'publish' | 'events' | 'storage' | 'counter';
  infraId?: string;              // pointer to Infrastructure instance
  config: Record<string, string>;
}

// Stubs for #45 — populated by later issues
interface InfraConfig {
  id: string;
  type: string;
  name: string;
  url?: string;
  status: 'configured' | 'deployed' | 'error';
}

interface DashboardConfig {
  id: string;
  name: string;
  sources: DataSource[];
}

interface DataSource {
  id: string;
  url: string;
  org: string;
  label: string;
}
```

### YAML generation

`yaml-generator.ts` converts `Topology` → `pipeline.yaml` +
`overunity.yaml` + `ci.yml`. The generator:

1. Maps `Level[]` + `Stack[]` → pipeline.yaml level/stack structure
2. Handles splice appearances (repo at multiple levels)
3. Expands slice config into proper `test_slices` format
4. Generates `overunity.yaml` from `BuildConfig` + `BackendRef[]`
5. Generates the one-liner `ci.yml` workflow file

Bidirectional: can also parse existing YAML files back into the data
model for editing existing configurations.

## State Persistence

| Store | Content | Lifetime |
|-------|---------|----------|
| IndexedDB | Full workspace (topologies, infra, dashboards) | Persistent across sessions |
| localStorage | UI preferences (sidebar width, last topology, theme) | Persistent |
| URL hash | Current route for deep-linking | Navigational |
| Export/import | JSON workspace snapshot | Manual backup/share |

### IndexedDB schema

Single object store `workspace` keyed by workspace ID. Full workspace
serialized as JSON. Versioned schema with migration support for future
changes.

### Export/import

Download workspace as JSON file. Import by dropping a JSON file or
pasting. Used for sharing configurations and backup before major changes.

## Runtime Capability Detection

```typescript
type RuntimeMode = 'electron' | 'browser' | 'download';

function detectRuntime(): RuntimeMode {
  if ('versions' in process && process.versions.electron)
    return 'electron';
  if ('showDirectoryPicker' in window)
    return 'browser';
  return 'download';
}
```

| Mode | Apply behavior |
|------|---------------|
| electron | Write files directly via Node fs (#49) |
| browser | Write via File System Access API (#48) |
| download | Generate zip for download, show CLI command |

#45 implements the detection skeleton and the download fallback. Browser
and Electron modes come in #48 and #49.

## Pages Enhancements

### Spacers for gravity grid

The grid compaction logic (`grid-compaction.ts`) needs a spacer concept:
empty rows that are exempt from compaction. When `compact()` runs, cells
move upward to fill gaps but stop at spacer boundaries. This keeps level
groups visually separated.

Proposed API addition to `grid-compaction.ts`:
```typescript
interface Spacer {
  y: number;        // row position
  id: string;       // level ID (L0, L1, ...)
  metadata?: any;   // level properties (resume, timeout)
}

function compactWithSpacers(
  items: IdRect[],
  spacers: Spacer[],
  cols: number
): IdRect[];
```

Spacers act as immovable barriers during compaction. Cells compact
within the region between two spacers (or between a spacer and the
grid boundary). This is a casehub pages enhancement — the work happens
in the pages repo.

**Not a blocker for #45.** The wizard can ship with dividers (existing
new-line separators) instead of spacers. Spacers improve the visual
separation but dividers are functional. The pages enhancement can land
in parallel or after #45's initial delivery.

## Extension Awareness

The wizard is aware of overunity's pluggable extension architecture.
Providers and backends are drop-in folders, each with an INTERFACE.md
documenting the contract.

### Extension registry

At build time, a webpack plugin scans the overunity repo and generates
`extensions-manifest.json`:

```typescript
interface ExtensionManifest {
  providers: ProviderInfo[];
  backends: Record<BackendCategory, BackendInfo[]>;
}

interface ProviderInfo {
  name: string;              // folder name: maven, npm, gradle, etc.
  buildFile: string;         // default build file from INTERFACE.md
  requiredFunctions: string[];
  optionalFunctions: string[];
  configKeys: string[];      // overunity.yaml keys this provider uses
}

type BackendCategory = 'dashboard' | 'publish' | 'events' | 'storage' | 'counter' | 'cache';

interface BackendInfo {
  name: string;              // folder name: cloudflare, github-pages, etc.
  category: BackendCategory;
  requiredFunctions: string[];
  configKeys: string[];      // overunity.yaml keys (url, token-secret, etc.)
  hasWorker: boolean;        // has deployable infrastructure
  envVars: string[];         // env vars the backend reads
}
```

### How the wizard uses the manifest

- **Provider selection**: build config editor's provider dropdown
  populated from `manifest.providers` — not hardcoded
- **Backend configuration**: each backend category shows available
  implementations and their required config keys
- **Custom extensions**: third-party extensions (drop a folder) appear
  automatically after rebuild
- **INTERFACE.md surfacing**: the wizard can show what functions a
  provider/backend implements, helping users understand capabilities

### Runtime modes

| Mode | Discovery |
|------|-----------|
| Browser / Download | Static manifest from build |
| Electron | Live filesystem scan + manifest fallback |

## Scope Boundary

### In scope for #45

- Extension registry (build-time manifest of providers + backends)
- App shell (`<overunity-console>`) with sidebar navigation
- Topology CRUD (create, rename, duplicate, delete, 1..N)
- Pipeline builder with gravity grid
- Repo palette with cross-grid drag
- Auto-suggest from dependency analysis (bin-packing)
- Test slices (auto-distributed + manual, with visual indicators)
- Splices via ghost clones (linked multi-level appearances)
- Property palette for per-repo configuration
- Live preview via `<overunity-pipeline>`
- Review screen with generated YAML + diff view
- Build config editor (overunity.yaml build section)
- IndexedDB state persistence + export/import
- First-run wizard flow (manual entry for repos)
- Download fallback for apply (generate zip)
- Runtime capability detection skeleton
- URL hash routing

### Out of scope (later issues)

| Feature | Issue |
|---------|-------|
| GitHub org scanning / OAuth | #46 |
| Backend deployment screens | #47 |
| File System Access API write | #48 |
| Electron wrapper | #49 |
| Cloud state persistence | #50 |
| Dashboard management | New issue needed |

## Testing Strategy

### Unit tests

- `auto-suggest.test.ts`: dependency graph → level assignment
  - Single chain: A→B→C → 3 levels
  - Diamond: A→B, A→C, B→D, C→D → 3 levels
  - Disconnected: no deps → all L0
  - Circular dependency detection and error
- `yaml-generator.test.ts`: data model → YAML roundtrip
  - Simple topology → pipeline.yaml
  - Sliced repo → test_slices format
  - Spliced repo → multi-level appearances
  - Full config → overunity.yaml
  - Bidirectional: parse → generate → parse matches
- `pipeline-grid.test.ts`: grid operations
  - Move cell between levels
  - Add/remove levels with spacers
  - Gravity compaction within level groups
  - Ghost clone create/delete
- `topology-builder.test.ts`: integration
  - First-run wizard flow
  - Add repos → auto-suggest → review → export

### Manual testing

- Reproduce casehub-all's 8-level, 32-repo topology from its pipeline.yaml
- Verify generated YAML matches the original
- Test slice configuration with engine (3 slices) and work (2 slices)
- Test splice with qhorus (L1 + L2)

## References

- casehub pages repo — `pages-step-wizard`, `pages-component/renderer`,
  `pages-diagram-palette`, `pages-property-palette`, `pages-ui-tokens`
- `/Users/mdproctor/claude/overunity/scripts/backends/dashboard/cloudflare/overunity-pipeline.js`
  — existing pipeline visualization web component
- `/Users/mdproctor/claude/overunity/docs/configuration.md` — full
  overunity.yaml reference
- `/Users/mdproctor/claude/overunity/docs/pipeline-format.md` — pipeline
  topology format
- `/Users/mdproctor/claude/overunity/tests/fixtures/sample-pipeline.yaml`
  — 8-level casehub-all topology
- Issue #51 — parent epic
- Issue #84 — pages-viz evaluation (already integrated)
- Issue #95 — multi-topology dashboard
- Issue #101 — federated dashboard views
