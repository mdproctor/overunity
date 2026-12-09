# Schema-Driven Backend Configuration & Deployment

**Issue:** #47 (part of epic #51)
**Date:** 2026-12-09
**Branch:** issue-47-backend-config-deploy
**Depends on:** #45 (core UI — app shell, wizard flow, extension registry)

## Overview

A schema-driven extension configuration system for the overunity setup
wizard. Each extension (backend or provider) declares its configuration
shape as a JSON Schema file. The wizard renders forms dynamically from
these schemas using the pages `schema-form` component. Backends with
deployable infrastructure also ship a TypeScript `DeployProvider` that
the wizard executes as a step-by-step deployment workflow.

No backend-specific or provider-specific form code in the wizard. The
wizard is a generic schema consumer. Extensions are self-describing.

## Architecture

### Extension schema contract

Every extension folder gains up to two new files:

```
scripts/backends/dashboard/cloudflare/
  backend.sh           # existing — runtime shell functions
  INTERFACE.md         # existing — function contract docs
  config-schema.json   # NEW — JSON Schema for config form
  deploy.ts            # NEW — DeployProvider (only if has infrastructure)
  worker/              # existing — deployable infrastructure

scripts/providers/maven/
  provider.sh          # existing
  INTERFACE.md         # existing
  config-schema.json   # NEW — provider-specific build config fields
```

#### config-schema.json

Standard JSON Schema with pages extensions for form rendering:

| Extension | Purpose |
|-----------|---------|
| `x-order` | Field display order (number) |
| `x-group` | Collapsible group name |
| `x-visibility` | `"advanced"` hides behind toggle |
| `x-help` | Tooltip text |

Field names use hyphenated form matching `overunity.yaml` config keys
directly — no translation layer. The existing yaml-generator's
camelCase access patterns (`ref.config.tokenSecret`) are retired in
favor of direct key passthrough. The `title` property provides the
form label.

Example — `backends/dashboard/cloudflare/config-schema.json`:

```json
{
  "properties": {
    "url": {
      "type": "string",
      "format": "uri",
      "title": "Worker URL",
      "x-help": "The deployed Cloudflare Worker endpoint",
      "x-order": 1
    },
    "token-secret": {
      "type": "string",
      "title": "Token Secret Name",
      "default": "CI_DASHBOARD_TOKEN",
      "x-help": "GitHub secret name containing the write token",
      "x-order": 2
    },
    "debounce": {
      "type": "integer",
      "title": "Debounce (seconds)",
      "default": 3,
      "minimum": 0,
      "x-visibility": "advanced",
      "x-order": 3
    }
  },
  "required": ["url", "token-secret"]
}
```

The `none` backend for every category ships an empty schema:
`{ "properties": {} }`.

#### deploy.ts

TypeScript module implementing the `DeployProvider` interface. Only
shipped by backends with deployable infrastructure.

```typescript
export interface DeployStep {
  id: string;
  name: string;
  description: string;
  requiresShell: boolean;
  shellCommand?: string;
}

export interface DeployProvider {
  steps(): DeployStep[];
  checkPrerequisites(): Promise<{
    ok: boolean;
    missing: string[];
  }>;
  execute(
    stepId: string,
    config: Record<string, string>,
    context: Record<string, string>,
  ): Promise<{
    ok: boolean;
    output?: string;
    error?: string;
    context?: Record<string, string>;
  }>;
  verify(
    config: Record<string, string>,
    context: Record<string, string>,
  ): Promise<{
    ok: boolean;
    url?: string;
  }>;
  checkStep?(
    stepId: string,
    config: Record<string, string>,
    context: Record<string, string>,
  ): Promise<{ ok: boolean; error?: string }>;
}
```

| Method | Purpose |
|--------|---------|
| `steps()` | Returns ordered list of deployment steps with metadata |
| `checkPrerequisites()` | Validates tools/auth are available before starting |
| `execute(stepId, config, context)` | Runs a single step; receives accumulated context from prior steps |
| `verify(config, context)` | Post-deployment health check; receives full accumulated context |
| `checkStep?(stepId, config, context)` | Optional lightweight verification after browser-mode manual "Done" click |

#### Step context accumulation

Deployment steps often produce values consumed by subsequent steps
(e.g., "Create KV namespace" produces a namespace ID needed by
"Deploy Worker"). The `context` parameter accumulates across steps:

1. The deploy orchestrator initializes `context = {}`
2. Each `execute()` call receives the current `context`
3. If the step returns `context` entries, they are merged into the
   accumulator (`Object.assign(context, result.context)`)
4. `verify()` receives the final accumulated context

This replaces the need for steps to communicate through side channels
or hardcoded assumptions about shared state.

#### Idempotency contract

All `DeployProvider` steps MUST be idempotent. If a step creates a
resource, it must check whether the resource already exists and
succeed without duplicating it. This is a contract requirement, not
a per-step annotation — the "Retry" button in the deploy progress UI
is safe for all steps because all steps are idempotent by contract.

Steps must follow a check-then-act pattern:
- "Create KV namespace" → check if namespace exists, create only if
  missing, return the namespace ID in `context` either way
- "Deploy Worker" → wrangler deploy is inherently idempotent
- "Generate write token" → check if token is already valid, generate
  only if missing or expired

#### Partial deployment safety

Steps should be designed so that partially-deployed infrastructure is
safe to leave in place. The deploy workflow does not provide automatic
rollback — if step 3 of 5 fails, steps 1-2 remain deployed. This is
intentional: infrastructure providers (Cloudflare Workers, Turso
databases) are designed for incremental setup, and partial state is
benign until the final verification step confirms end-to-end
functionality. Users can re-run the deployment to complete remaining
steps, or manually clean up via the provider's own management UI.

#### Runtime mode contract for shell steps

Steps with `requiresShell: true` have different execution paths
depending on the runtime mode:

| Mode | Shell step behavior |
|------|-------------------|
| **Electron** | `execute()` is called — runs the shell command and returns structured output |
| **Browser** | `execute()` is NOT called — the wizard renders the `shellCommand` with a copy button, waits for the user to click "Done" (`step-done` event), then transitions the step status to `done` directly |

The deploy orchestrator is mode-aware: it checks `runtimeMode` before
calling `execute()` on `requiresShell` steps. In browser mode, the
user's "Done" click is a confirmation of manual execution, not a
verification of success — the return value semantics of `execute()`
(structured `ok`/`error`) cannot be satisfied by user confirmation.

After the user clicks "Done" on a browser-mode shell step, the
orchestrator calls `checkStep?(stepId, config, context)` if the
provider implements it. This provides lightweight post-confirmation
verification (e.g., confirming a KV namespace now exists) without
requiring full programmatic execution. If `checkStep?` is not
implemented, the step transitions to `done` on the user's
confirmation alone.

`verify(config, context)` is called after all steps complete in BOTH
modes. This is the actual post-deployment health check: it hits the
deployed endpoint and confirms reachability. For browser-mode
deployments where shell steps were manually confirmed, `verify()`
provides the final programmatic validation.

### Schema extensions deployed

| Extension folder | config-schema.json | deploy.ts |
|-----------------|-------------------|-----------|
| `backends/dashboard/cloudflare` | url, token-secret, debounce | check wrangler, create KV, deploy Worker, generate token, verify |
| `backends/dashboard/github-pages` | (empty — no config needed) | — |
| `backends/dashboard/none` | (empty) | — |
| `backends/publish/github-pages` | repo, repos (list), token-secret | — |
| `backends/publish/r2` | url, token-secret | deploy R2 Worker, verify |
| `backends/publish/none` | (empty) | — |
| `backends/events/cloudflare-kv` | (empty — shared with dashboard Worker) | — |
| `backends/events/webhook` | subscribers (array of {name, url, filter, secret-name}) | — |
| `backends/events/github-artifacts` | (empty) | — |
| `backends/events/none` | (empty) | — |
| `backends/storage/turso` | url, token-secret | create database, get auth token, verify |
| `backends/storage/none` | (empty) | — |
| `backends/counter/upstash` | url, token-secret | — |
| `backends/counter/none` | (empty) | — |
| `providers/maven` | java-version, maven-mirror, maven-proxy, mirror-seed, mirror-prime | — |
| `providers/npm` | node-version | — |
| `providers/gradle` | java-version | — |
| `providers/rust` | (empty) | — |
| `providers/dotnet` | (empty) | — |
| `providers/custom` | (empty) | — |

### Build-time schema composition

The webpack manifest plugin (from #45) is extended to:

1. Scan each extension folder for `config-schema.json`
2. For each backend category, compose all implementation schemas into
   a single `oneOf` schema with `const` discriminator
3. For providers, compose all provider schemas into a single `oneOf`
   schema with `const` discriminator on the provider name
4. Bundle `deploy.ts` modules for dynamic import
5. Emit the composed schemas and deploy module paths in the manifest

#### Composed category schema (dashboard example)

The build reads per-implementation schemas and produces:

```json
{
  "properties": {
    "backend": {
      "type": "string",
      "enum": ["cloudflare", "github-pages", "none"],
      "title": "Dashboard Backend"
    }
  },
  "oneOf": [
    {
      "properties": {
        "backend": { "const": "cloudflare" },
        "url": { "type": "string", "format": "uri", "title": "Worker URL" },
        "token-secret": { "type": "string", "title": "Token Secret Name",
          "default": "CI_DASHBOARD_TOKEN" },
        "debounce": { "type": "integer", "title": "Debounce (seconds)",
          "default": 3, "x-visibility": "advanced" }
      },
      "required": ["url", "token-secret"]
    },
    {
      "properties": {
        "backend": { "const": "github-pages" }
      }
    },
    {
      "properties": {
        "backend": { "const": "none" }
      }
    }
  ]
}
```

The pages `schema-form` component handles `oneOf` switching natively —
selecting "cloudflare" shows the URL/token fields; selecting "none"
hides them.

#### Provider schema composition

Same pattern. Build reads each provider's `config-schema.json` and
composes with `const` discriminator on the provider name:

```json
{
  "properties": {
    "provider": {
      "type": "string",
      "enum": ["maven", "npm", "gradle", "rust", "dotnet", "custom"],
      "title": "Build Provider"
    }
  },
  "oneOf": [
    {
      "properties": {
        "provider": { "const": "maven" },
        "java-version": { "type": "string", "title": "Java Version",
          "default": "22" },
        "maven-mirror": { "type": "string", "format": "uri",
          "title": "Maven Mirror URL" },
        "maven-proxy": { "type": "string", "format": "uri",
          "title": "Maven Proxy URL", "x-visibility": "advanced" },
        "mirror-seed": { "type": "array", "items": { "type": "string" },
          "title": "Mirror Seed Artifacts" },
        "mirror-prime": { "type": "array", "items": { "type": "string" },
          "title": "Mirror Prime Artifacts" }
      }
    },
    {
      "properties": {
        "provider": { "const": "npm" },
        "node-version": { "type": "string", "title": "Node Version",
          "default": "22" }
      }
    },
    {
      "properties": {
        "provider": { "const": "gradle" },
        "java-version": { "type": "string", "title": "Java Version",
          "default": "22" }
      }
    },
    {
      "properties": { "provider": { "const": "rust" } }
    },
    {
      "properties": { "provider": { "const": "dotnet" } }
    },
    {
      "properties": { "provider": { "const": "custom" } }
    }
  ]
}
```

#### Base build schema

Shared build config fields that apply regardless of provider selection.
Rendered above the provider-specific `oneOf` form:

```json
{
  "properties": {
    "base-modules": { "type": "array", "items": { "type": "string" },
      "title": "Base Modules", "x-order": 1 },
    "artifact-group": { "type": "string", "title": "Artifact Group",
      "x-order": 2 },
    "test-timing": { "type": "string",
      "enum": ["skip", "per-level", "after-pipeline"],
      "title": "Test Timing", "x-order": 3 },
    "flaky-detection": { "type": "boolean", "title": "Flaky Detection",
      "x-order": 4 },
    "submodule-depth": { "type": "integer", "title": "Submodule Depth",
      "default": 50, "minimum": 0, "x-visibility": "advanced",
      "x-order": 5 },
    "cache-path": { "type": "string", "title": "Cache Path",
      "x-visibility": "advanced", "x-order": 6 },
    "extra-cache-path": { "type": "string", "title": "Extra Cache Path",
      "x-visibility": "advanced", "x-order": 7 },
    "extra-cache-key": { "type": "string", "title": "Extra Cache Key",
      "x-visibility": "advanced", "x-order": 8 },
    "extra-warm-commands": { "type": "array",
      "items": { "type": "string" },
      "title": "Extra Warm Commands", "x-visibility": "advanced",
      "x-order": 9 },
    "cache-source": { "type": "string", "title": "Cache Source",
      "x-visibility": "advanced", "x-order": 10 }
  }
}
```

This base schema is not composed via `oneOf` — it is a separate schema
rendered as its own `schema-form` above the provider-specific form.

#### Manifest output

This manifest structure supersedes the `ExtensionManifest` defined in
the #45 core UI spec. Changes: (1) providers and backends now include
`composedSchema` for schema-driven form rendering, (2) providers gain
`baseSchema` for the shared build config form, (3) `BackendInfo` gains
`hasDeploy` and `deployModule` for deploy provider support (retaining
`hasWorker` for infrastructure presence — a backend can have a worker
directory without an automated deploy script), (4) `BackendCategory`
no longer includes `'cache'` — cache
config is handled through provider schemas and the base build schema.
`ProviderInfo.requiredFunctions`/`optionalFunctions` and
`BackendInfo.requiredFunctions`/`envVars` are retained for INTERFACE.md
capability surfacing in the wizard's information panels.

```typescript
interface ExtensionManifest {
  providers: {
    composedSchema: JSONSchema;
    baseSchema: JSONSchema;
    implementations: ProviderInfo[];
  };
  backends: Record<BackendCategory, {
    composedSchema: JSONSchema;
    implementations: BackendInfo[];
  }>;
}

interface ProviderInfo {
  name: string;
  buildFile: string;
  requiredFunctions: string[];
  optionalFunctions: string[];
  configKeys: string[];
}

interface BackendInfo {
  name: string;
  category: BackendCategory;
  requiredFunctions: string[];
  configKeys: string[];
  hasWorker: boolean;
  hasDeploy: boolean;
  deployModule?: string;
  envVars: string[];
}

type BackendCategory =
  | 'dashboard' | 'publish' | 'events'
  | 'storage' | 'counter';
```

## UI Architecture

### Wizard flow (first-run)

Step 4 "Configure" is split into sub-steps within `pages-step-wizard`:

1. **Build config** — two `schema-form` instances: base build schema
   (provider-independent fields) rendered above the provider `oneOf`
   schema (provider-specific fields like java-version, maven-mirror).
   No wrapper component — the wizard step template composes them directly.
2. **Dashboard** — composed dashboard schema form + deploy progress
3. **Publish** — composed publish schema form + deploy progress
4. **Events** — composed events schema form
5. **Storage** — composed storage schema form + deploy progress +
   capacity estimate panel (repo count × estimated build frequency →
   projected row count and storage size, derived from current topology)
6. **Counter** — composed counter schema form
7. **Secrets summary** — derived from all configured backends (existing
   from #46, updated to read from `InfraConfig` — see §Secrets
   resolution below)

Each sub-step:
1. Renders a `schema-form` from the manifest's composed schema
2. If the selected implementation has a deploy provider, shows the
   deploy progress UI below the form
3. Saves form values to `InfraConfig` in IndexedDB
4. Creates a `BackendRef` linking the active topology to the infra
   instance

### Infrastructure sidebar (management mode)

The sidebar's Infrastructure section (stubbed as "Coming soon" in #45)
is populated with configured `InfraConfig` instances:

```
Infrastructure
  ├ Dashboard: Cloudflare     ✓ deployed
  ├ Publish: GitHub Pages     ✓ configured
  ├ Events: Webhook           ✓ configured
  ├ Storage: Turso            ● error
  └ + Add backend
```

Clicking an item opens its `schema-form` in the main content area
with the composed category schema, pre-filled with current config
values. Deploy status and re-deploy action shown for backends with
deploy providers.

### Deploy progress component

A reusable `<deploy-progress>` Lit component:

```
┌─────────────────────────────────────────┐
│ Deployment                              │
│                                         │
│  ✓ Check wrangler auth          done    │
│  ✓ Create KV namespace          done    │
│  ● Deploy Worker              running   │
│  ○ Generate write token        pending   │
│  ○ Verify endpoint             pending   │
│                                         │
│  [Retry]  [Skip step]                   │
│                                         │
│  In browser mode, shell steps show:     │
│  ┌────────────────────────────────────┐ │
│  │ $ wrangler deploy               📋│ │
│  │ Run this command, then click Done │ │
│  │               [Done]              │ │
│  └────────────────────────────────────┘ │
└─────────────────────────────────────────┘
```

Props:
- `steps: DeployStep[]` — from `DeployProvider.steps()`
- `stepStatuses: Map<string, StepStatus>` — current state
- `runtimeMode: RuntimeMode` — determines shell step rendering

Events:
- `step-retry` — user clicked retry on a failed step
- `step-skip` — user clicked skip
- `step-done` — user confirmed manual step completion (browser mode)

### Backend config component

A reusable `<backend-config>` Lit component that composes the
schema-form and deploy-progress:

```typescript
@customElement('backend-config')
export class BackendConfig extends LitElement {
  @property({ attribute: false }) category!: BackendCategory;
  @property({ attribute: false }) schema!: JSONSchema;
  @property({ attribute: false }) config!: Record<string, unknown>;
  @property({ attribute: false }) deployProvider?: DeployProvider;
  @property() runtimeMode: RuntimeMode = 'download';

  // Renders:
  // 1. schema-form from composed schema
  // 2. deploy-progress (if deployProvider exists)
  // Emits config-changed, deploy-requested events
}
```

Used identically in wizard sub-steps and infrastructure detail views.

## Data Model Changes

### BuildConfig (restructured)

The typed `BuildConfig` interface is replaced with a kebab-case config
record matching the backend pattern:

```typescript
// Before (typed, camelCase):
interface BuildConfig {
  provider: string;
  javaVersion?: string;
  mavenMirror?: string;
  // ... 14 more explicit properties
}

// After (schema-driven, kebab-case):
// Topology.buildConfig is Record<string, unknown>
```

The `Topology` interface changes:

```typescript
interface Topology {
  // ... other fields unchanged
  buildConfig: Record<string, unknown>;    // was: BuildConfig
  // ... other fields unchanged
}
```

The YAML generator spreads build config like backend config:

```typescript
const build: any = {};
for (const [key, value] of Object.entries(topology.buildConfig)) {
  if (value != null && value !== '' &&
      !(Array.isArray(value) && value.length === 0)) {
    build[key] = value;
  }
}
doc.build = build;
```

The `createTopology()` factory uses kebab-case keys:

```typescript
buildConfig: {
  provider: 'maven',
  'base-modules': [],
  'artifact-group': '',
  'test-timing': 'skip',
  'flaky-detection': false,
  'submodule-depth': 50,
},
```

The `parseOverunityYaml()` function copies the `build` section
directly instead of mapping 16 individual properties:

```typescript
const buildConfig: Record<string, unknown> = {};
for (const [key, value] of Object.entries(doc.build || {})) {
  buildConfig[key] = value;
}
```

### InfraConfig (expanded)

```typescript
interface InfraConfig {
  id: string;
  type: BackendCategory;
  implementation: string;             // 'cloudflare', 'github-pages', etc.
  name: string;                       // user-facing label
  config: Record<string, unknown>;    // form values — kebab-case keys matching YAML
  status: 'configured' | 'deploying' | 'deployed' | 'error';
  deployState?: DeployState;
}

interface DeployState {
  steps: DeployStepStatus[];
  lastError?: string;
  lastDeployedAt?: string;            // ISO-8601
  deployContext?: Record<string, string>;  // accumulated step context
}

interface DeployStepStatus {
  id: string;
  status: 'pending' | 'running' | 'done' | 'error' | 'skipped';
  output?: string;
  error?: string;
}
```

#### Type widening: `config` is `Record<string, unknown>`

The existing `BackendRef.config` is `Record<string, string>`. The new
`InfraConfig.config` is `Record<string, unknown>` to support arrays
(webhook subscribers, publish repos list) and integers (debounce).
The JSON Schema for each extension defines the expected types —
validation happens at the form layer via ajv, so runtime consumers
can safely narrow after schema validation.

Consumers of `InfraConfig.config` values (the YAML generator,
secrets-manager) must handle the wider type. The YAML generator
passes values through to js-yaml, which serializes all JS types
correctly. The secrets-manager reads `token-secret` as a string —
this is safe because the schema constrains it to `"type": "string"`.

#### Key naming convention

`InfraConfig.config` uses kebab-case keys matching `overunity.yaml`
field names directly (e.g., `{'token-secret': 'CI_DASHBOARD_TOKEN'}`,
not `{tokenSecret: 'CI_DASHBOARD_TOKEN'}`). This follows from the
design principle that "field names match overunity.yaml config keys
directly — no translation layer."

All consumers must use kebab-case accessors:
`infra.config['token-secret']`, not `infra.config.tokenSecret`. The
existing `secrets-manager.ts` checks both forms for backward
compatibility with old `BackendRef.config` data — after migration,
only the kebab-case form is populated.

#### Secrets resolution

After migration, `secrets-manager.ts` resolves secrets from
`InfraConfig` instead of `BackendRef.config`:

```typescript
getRequiredSecrets(topology: Topology, workspace: Workspace): SecretRequirement[] {
  const allRepos = topology.repos.map(r => r.name);
  const secrets: SecretRequirement[] = [
    { name: 'GH_PAT', description: '...', scope: 'all-repos', repos: allRepos },
  ];
  for (const ref of topology.backendRefs) {
    const infra = workspace.infrastructure.find(i => i.id === ref.infraId);
    if (!infra) continue;
    const tokenKey = infra.config['token-secret'] as string | undefined;
    if (tokenKey) {
      secrets.push({
        name: tokenKey,
        description: `Auth token for ${ref.type} backend (${infra.implementation})`,
        scope: 'caller-repo',
        repos: allRepos.slice(0, 1),
      });
    }
  }
  return secrets;
}
```

The lookup chain: `topology.backendRefs[].infraId` →
`workspace.infrastructure.find(i => i.id === infraId)` →
`InfraConfig.config['token-secret']`.

The method signature gains a `workspace` parameter — callers must
pass the workspace to resolve infra references. This is a breaking
change to `SecretsManager.getRequiredSecrets()`.

#### Stale deployment detection

If the user closes the browser during a deployment, `status` remains
`'deploying'` with some steps in `'running'` state. On load, the
state manager detects this:

1. If `status === 'deploying'`, transition any `running` steps to
   `'error'` with message "Deployment was interrupted"
2. Set `status = 'error'` and `lastError = 'Deployment was
   interrupted — click Retry to resume'`
3. The user can then retry individual steps from the deploy progress
   UI (all steps are idempotent, so retry is always safe)

### BackendRef (simplified)

```typescript
interface BackendRef {
  type: BackendCategory;
  infraId: string;                    // required pointer to InfraConfig
}
```

The topology doesn't duplicate config — it references the
infrastructure instance by ID. Multiple topologies can share the
same infrastructure (e.g., one Cloudflare dashboard Worker serving
multiple topologies via topology-id scoping).

#### Reference integrity

When an `InfraConfig` is deleted, all `BackendRef` entries pointing
to it must be updated. The infrastructure management UI enforces this:

1. Before deletion, resolve all topologies that reference the
   `InfraConfig` via `backendRefs[n].infraId`
2. If references exist, show a confirmation dialog listing the
   affected topologies: "This infrastructure is shared by N
   topologies. Removing it will clear their backend configuration
   for this category."
3. On confirmation, set each affected `BackendRef.infraId` to the
   `none` implementation's `InfraConfig` for that category (every
   category always has a `none` instance)
4. The YAML generator handles `none` implementations by emitting the
   discriminator key with value `none` and no additional config

The state manager provides `getInfraReferences(infraId): BackendRef[]`
for the UI and the deletion logic.

### Migration

Existing workspaces with the old `BackendRef` format
(`config: Record<string, string>`) are migrated on load:

1. For each old `BackendRef` with inline `config`:
   a. If `BackendRef` already has a non-empty `infraId`, skip — this
      ref was already migrated (idempotent for partial migrations)
   b. Extract `implementation` from the discriminator key in `config`
      (e.g., `config.backend` for dashboard, `config.target` for
      publish). If absent, default to `'none'`
   c. Create an `InfraConfig` with a generated ID (one per BackendRef,
      no sharing detection — users consolidate shared infrastructure
      manually through the UI after migration)
   d. Move `config` values to `InfraConfig.config`, excluding the
      discriminator key itself (it becomes `InfraConfig.implementation`)
   e. Normalize camelCase keys to hyphenated form (e.g., `tokenSecret`
      → `token-secret`) to match the canonical YAML key format
   f. For `none` implementations: `InfraConfig.config` is `{}` (empty),
      `InfraConfig.status = 'configured'`
   g. For real implementations: set `InfraConfig.status = 'configured'`
   h. Replace `BackendRef.config` with `BackendRef.infraId`, remove
      the `config` field
2. Normalize `Topology.buildConfig` camelCase keys to kebab-case:
   a. For each topology, iterate `buildConfig` entries
   b. Convert camelCase keys to kebab-case (e.g., `javaVersion` →
      `java-version`, `mavenMirror` → `maven-mirror`)
   c. The key mapping is the same `camelToKebab()` utility used in
      step 1e for `InfraConfig` keys
   d. `provider` is unchanged (single word, no case difference)
3. Bump IndexedDB schema version

The migration creates one `InfraConfig` per `BackendRef`, always —
even when two topologies appear to share the same backend config.
Deep equality on `Record<string, string>` is brittle due to trailing
slash differences, missing defaults, and the existing camelCase/
hyphenated key inconsistency. Users can merge duplicate instances
through the infrastructure sidebar after migration.

### YAML generation

`yaml-generator.ts` resolves `BackendRef.infraId` → `InfraConfig`
→ YAML config keys:

```typescript
const DISCRIMINATOR_KEY: Record<BackendCategory, string> = {
  dashboard: 'backend',
  publish: 'target',
  events: 'backend',
  storage: 'backend',
  counter: 'backend',
};

// For each BackendRef in topology:
const infra = workspace.infrastructure.find(i => i.id === ref.infraId);
if (!infra) continue;  // stale reference — skip (should not happen with reference integrity)
const section: any = {};
Object.assign(section, infra.config);
section[DISCRIMINATOR_KEY[ref.type]] = infra.implementation;  // discriminator wins over config bag
doc[ref.type] = section;
```

The `implementation` field maps to the discriminator key per category:

| Category | YAML section | Discriminator key |
|----------|-------------|-------------------|
| dashboard | `dashboard` | `backend` |
| publish | `publish` | `target` |
| events | `events` | `backend` |
| storage | `storage` | `backend` |
| counter | `counter` | `backend` |

#### Config key normalization

All config keys in `InfraConfig.config` use hyphenated form matching
`overunity.yaml` keys: `token-secret`, `maven-mirror`, etc. The
existing yaml-generator uses camelCase access (`ref.config.tokenSecret`)
and the secrets-manager works around it by trying both forms
(`ref.config['token-secret'] ?? ref.config.tokenSecret`). The new
generator retires this pattern — `InfraConfig.config` keys are
always hyphenated, and `Object.assign(section, infra.config)` emits
them directly as YAML keys with no translation.

`BuildConfig` is restructured to match the backend pattern: a
`Record<string, unknown>` with kebab-case keys matching `overunity.yaml`
directly. The existing typed interface with 16 camelCase properties
(`javaVersion`, `mavenMirror`, etc.) is replaced — each property had
an explicit camelCase→kebab-case mapping in the YAML generator and
the reverse in the parser (30+ translation lines total). The schema-
driven approach eliminates this: the base build schema and provider
`oneOf` schema define the keys, the config record stores them in
kebab-case, and the YAML generator spreads them into the `build`
section without per-key mapping.

This unification enables custom provider extensibility: a new provider
that ships a `config-schema.json` with arbitrary keys will have those
keys flow through to `overunity.yaml` without any code changes — the
same self-describing extension property that backend config already
has. The typed `BuildConfig` interface blocked this because new keys
had no corresponding property and no YAML generator mapping.

See §Data Model Changes for the new `Topology.buildConfig` type and
§Migration for the camelCase→kebab-case normalization step.

#### Complex config type handling

`Object.assign(section, infra.config)` works for all config shapes
because js-yaml serializes all JS types correctly — strings, integers,
arrays of objects (webhook subscribers), and string arrays (publish
repos). No per-type logic is needed in the generator.

The YAML generator must handle one special case: if `infra.config`
contains the discriminator key (e.g., a `backend` field from the
composed oneOf schema's form data), `Object.assign` would overwrite
the discriminator set from `infra.implementation`. The generator
prevents this by setting the discriminator AFTER the spread:

```typescript
const section: any = {};
Object.assign(section, infra.config);
section[DISCRIMINATOR_KEY[ref.type]] = infra.implementation;
doc[ref.type] = section;
```

The discriminator always comes from `InfraConfig.implementation`, not
from the config bag — this is the single source of truth for which
implementation is active.

## Directory Structure (new and changed files)

```
wizard/src/
  config/
    build-config.ts              # REPLACED — schema-driven form
    backend-config.ts            # NEW — reusable schema + deploy component
    deploy-progress.ts           # NEW — step-by-step deploy UI
    infra-list.ts                # NEW — infrastructure sidebar list
    infra-detail.ts              # NEW — infrastructure detail view
  wizard/
    wizard-steps.ts              # CHANGED — step 4 split into sub-steps
  shared/
    types.ts                     # CHANGED — BuildConfig→Record, InfraConfig, BackendRef, DeployState
    yaml-generator.ts            # CHANGED — infraId resolution
    state.ts                     # CHANGED — IndexedDB migration
    deploy-types.ts              # NEW — DeployProvider, DeployStep interfaces

scripts/
  backends/dashboard/cloudflare/
    config-schema.json           # NEW
    deploy.ts                    # NEW
  backends/dashboard/github-pages/
    config-schema.json           # NEW (empty)
  backends/dashboard/none/
    config-schema.json           # NEW (empty)
  backends/publish/github-pages/
    config-schema.json           # NEW
  backends/publish/r2/
    config-schema.json           # NEW
    deploy.ts                    # NEW
  backends/publish/none/
    config-schema.json           # NEW (empty)
  backends/events/cloudflare-kv/
    config-schema.json           # NEW (empty)
  backends/events/webhook/
    config-schema.json           # NEW (subscribers array)
  backends/events/github-artifacts/
    config-schema.json           # NEW (empty)
  backends/events/none/
    config-schema.json           # NEW (empty)
  backends/storage/turso/
    config-schema.json           # NEW
    deploy.ts                    # NEW
  backends/storage/none/
    config-schema.json           # NEW (empty)
  backends/counter/upstash/
    config-schema.json           # NEW
  backends/counter/none/
    config-schema.json           # NEW (empty)
  providers/maven/
    config-schema.json           # NEW
  providers/npm/
    config-schema.json           # NEW (node-version)
  providers/gradle/
    config-schema.json           # NEW (java-version)
  providers/rust/
    config-schema.json           # NEW (empty)
  providers/dotnet/
    config-schema.json           # NEW (empty)
  providers/custom/
    config-schema.json           # NEW (empty)
```

## Scope Boundary

### In scope

- `config-schema.json` for all 5 backend categories, all implementations
- `config-schema.json` for all 6 providers
- Base build schema (shared fields across providers)
- Webpack manifest plugin extension (schema scan, `oneOf` composition,
  deploy module bundling)
- `DeployProvider` interface and implementations for: cloudflare
  dashboard, r2 publish, turso storage
- `<backend-config>` component (schema-form + deploy progress)
- `<deploy-progress>` component (step-by-step UI)
- Wizard step 4 sub-steps (one per backend category + build config)
- Infrastructure sidebar section (populated, no longer "Coming soon")
- Infrastructure detail view
- Data model changes (`InfraConfig` expansion, `BackendRef` pointer)
- IndexedDB migration for existing workspaces
- YAML generator updates (infraId → config resolution)
- Replaces hard-coded `build-config-editor.ts` with schema-driven form

### Out of scope

| Feature | Where |
|---------|-------|
| Dashboard management screens | Future issue |
| File System Access API write | #48 |
| Electron shell execution | #49 |
| Actual wrangler/turso CLI in browser | Shows commands with copy buttons |
| Cache backend config UI | Cache is not a `BackendCategory` — config is handled via `build.maven-mirror`/`build.maven-proxy` in the base build schema. If a cache backend selection mechanism is added to the runtime, it can be introduced as a category then. |
| `runners`, `health`, `healing`, `propagation` schemas | Advanced configuration sections — not covered by this spec or by the existing build-config-editor. Future issue for management-mode schema coverage. |

## Testing Strategy

### Schema validation tests

- Each `config-schema.json` is valid JSON Schema (validate with ajv)
- Composed `oneOf` schemas produce valid structures
- All `const` discriminator values match the enum in the base property
- Required fields in implementation schemas don't conflict with `oneOf`

### Manifest build tests

- Scan finds all extension folders with `config-schema.json`
- Composition produces correct `oneOf` with discriminator per category
- Missing `config-schema.json` → empty schema fallback
- Deploy module paths resolve correctly
- New extension folder auto-discovered after rebuild

### Form rendering tests

- `schema-form` renders correct fields per implementation selection
- Switching implementation updates visible fields (oneOf switching)
- Required field validation fires for missing values
- Advanced fields hidden by default, shown on toggle
- Default values populated from schema

### YAML roundtrip tests

- `InfraConfig` → YAML → parse → matches original config values
- Implementation field maps to correct YAML key per category
- Empty config (none backend) produces minimal YAML section
- Webhook subscribers array serializes correctly

### Deploy provider tests

- Each `DeployProvider.steps()` returns non-empty ordered steps
- `checkPrerequisites()` reports missing deps accurately
- Step execution returns structured success/error
- Step context accumulates correctly across steps
- Retry of a completed step succeeds (idempotency contract)
- `verify()` receives full accumulated context and confirms endpoint
- `checkStep()` (if provided) validates after manual step completion

### Storage capacity estimate test

- Capacity estimate computed from topology repo count and build frequency
- Estimate updates when repos are added/removed from topology
- Reasonable defaults when build frequency is unknown (e.g., 2 builds/day)

### Data model migration test

- Old `BackendRef` with inline `config` → creates one `InfraConfig`
  per `BackendRef` (no sharing detection)
- `BackendRef.infraId` correctly references new `InfraConfig.id`
- CamelCase config keys normalized to hyphenated form
- Discriminator key extracted as `InfraConfig.implementation`
- `none` backend `BackendRef` → `InfraConfig` with empty config
- `BackendRef` with existing `infraId` → skipped (idempotent)
- IndexedDB version bump triggers migration on existing workspaces

### Stale state detection test

- `InfraConfig` with `status === 'deploying'` on load → transitions
  to `'error'`, running steps set to `'error'`
- `InfraConfig` with `status === 'configured'` on load → no change

### Reference integrity test

- Deleting an `InfraConfig` referenced by one topology → confirmation
  dialog shown, affected `BackendRef` reset to `none` on confirm
- Deleting an `InfraConfig` referenced by multiple topologies →
  confirmation lists all affected topologies
- `getInfraReferences(infraId)` returns correct references

### Integration tests

- Full wizard flow: select backends → fill forms → deploy → review YAML
- Infrastructure sidebar: list, click, edit, re-deploy
- Multiple topologies sharing one infrastructure instance

## Documentation updates required

The following `docs/configuration.md` updates are needed alongside
this spec's implementation:

1. **`events.subscribers[].secret-name`** — the subscriber table
   currently lists only `name`, `url`, and `filter`. Add `secret-name`
   (optional string) for HMAC-SHA256 webhook signing, matching the
   events INTERFACE.md and the webhook backend's config-schema.json.

2. **`build.cache-backend`** — the cache INTERFACE.md documents
   `build.cache-backend: <name>` as the backend selection key, but
   configuration.md's `build` section reference doesn't include it.
   Note: `read-config.py` does not currently export this as an env
   var — the runtime selects the cache backend implicitly through
   `OVERUNITY_MAVEN_MIRROR`. This documentation gap should be resolved
   when the cache backend selection is wired up in the runtime.

## References

- `/Users/mdproctor/claude/overunity/docs/specs/issue-51-setup-wizard/2026-12-08-setup-wizard-core-ui-design.md` — core UI spec (#45)
- `/Users/mdproctor/claude/overunity/scripts/backends/dashboard/INTERFACE.md` — dashboard backend contract
- `/Users/mdproctor/claude/overunity/scripts/backends/publish/INTERFACE.md` — publish backend contract
- `/Users/mdproctor/claude/overunity/scripts/backends/events/INTERFACE.md` — events backend contract
- `/Users/mdproctor/claude/overunity/scripts/backends/storage/INTERFACE.md` — storage backend contract
- `/Users/mdproctor/claude/overunity/scripts/backends/counter/INTERFACE.md` — counter backend contract
- `/Users/mdproctor/claude/overunity/scripts/backends/cache/INTERFACE.md` — cache backend contract
- `/Users/mdproctor/claude/overunity/scripts/providers/INTERFACE.md` — provider contract
- `/Users/mdproctor/claude/overunity/docs/configuration.md` — full overunity.yaml reference
- `/Users/mdproctor/claude/casehub/pages/packages/pages-property-palette/src/resolver.ts` — pages form resolver (JSON Schema → field editors)
- `/Users/mdproctor/claude/casehub/pages/examples/samples/Forms/Schema Form.page.yaml` — pages schema-form with oneOf examples
- `/Users/mdproctor/claude/casehub/pages/examples/samples/Forms/Contact Manager.page.yaml` — pages nested schema forms
- Issue #45 — core UI (app shell, wizard flow, extension registry)
- Issue #46 — scanning (GitHub client, secrets manager)
- Issue #48 — File System Access API
- Issue #49 — Electron wrapper
