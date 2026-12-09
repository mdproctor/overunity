import YAML from 'js-yaml';
import type { Topology, Level, Stack, SliceConfig, Workspace, BackendCategory } from './types.js';

function stackToYaml(stack: Stack): any {
  if (stack.testSlices) {
    const entry: any = { repos: stack.repos };
    if (stack.testSlices.mode === 'auto') {
      if (stack.testSlices.pin?.length) {
        entry.test_slices = { count: stack.testSlices.count, pin: stack.testSlices.pin };
      } else {
        entry.test_slices = stack.testSlices.count;
      }
    } else if (stack.testSlices.slices) {
      entry.test_slices = stack.testSlices.slices.map(s => ({
        name: s.name, modules: s.modules,
      }));
    }
    return entry;
  }
  return stack.repos;
}

function levelToYaml(level: Level): any {
  const obj: any = { id: level.id };
  const stacks = level.stacks.map(stackToYaml);
  obj.stacks = stacks;
  if (level.resume) obj.resume = true;
  if (level.timeout !== 30) obj.timeout = level.timeout;
  if (level.names && Object.keys(level.names).length > 0) obj.names = level.names;
  if (level.extraArgs && Object.keys(level.extraArgs).length > 0) obj['extra-args'] = level.extraArgs;
  if (level.buildFile && Object.keys(level.buildFile).length > 0) obj['build-file'] = level.buildFile;
  return obj;
}

export function generatePipelineYaml(topology: Topology): string {
  const doc = { levels: topology.levels.map(levelToYaml) };
  return YAML.dump(doc, { lineWidth: -1, quotingType: '"', forceQuotes: false });
}

const DISCRIMINATOR_KEY: Record<BackendCategory, string> = {
  dashboard: 'backend',
  publish: 'target',
  events: 'backend',
  storage: 'backend',
  counter: 'backend',
};

export function generateOverunityYaml(topology: Topology, workspace?: Workspace): string {
  const doc: any = { org: topology.org };
  if (topology.topologyId) doc['topology-id'] = topology.topologyId;

  const build: any = {};
  for (const [key, value] of Object.entries(topology.buildConfig)) {
    if (value != null && value !== '' && !(Array.isArray(value) && value.length === 0)) {
      build[key] = value;
    }
  }
  doc.build = build;
  doc.pipeline = 'pipeline.yaml';

  for (const ref of topology.backendRefs) {
    if (!workspace) continue;
    const infra = workspace.infrastructure.find(i => i.id === ref.infraId);
    if (!infra) continue;
    const section: any = {};
    Object.assign(section, infra.config);
    section[DISCRIMINATOR_KEY[ref.type]] = infra.implementation;
    doc[ref.type] = section;
  }

  if (Object.keys(topology.overrides).length > 0) doc.overrides = topology.overrides;

  return YAML.dump(doc, { lineWidth: -1, quotingType: '"', forceQuotes: false });
}

export function generateWorkflowYaml(topology: Topology): string {
  return `name: CI
on:
  push:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: write
  packages: read
  actions: write
  pull-requests: write
  checks: write

jobs:
  build:
    uses: mdproctor/overunity/.github/workflows/reactor.yml@main
    with:
      config_path: overunity.yaml
    secrets:
      DASHBOARD_TOKEN: \${{ secrets.CI_DASHBOARD_TOKEN }}
      GH_PAT: \${{ secrets.GH_PAT }}
`;
}

function parseStackYaml(raw: any): Stack {
  if (Array.isArray(raw)) {
    return { repos: raw };
  }
  const stack: Stack = { repos: raw.repos || [] };
  if (raw.test_slices != null) {
    if (typeof raw.test_slices === 'number') {
      stack.testSlices = { mode: 'auto', count: raw.test_slices };
    } else if (Array.isArray(raw.test_slices)) {
      stack.testSlices = {
        mode: 'manual',
        slices: raw.test_slices.map((s: any) => ({ name: s.name, modules: s.modules })),
      };
    } else if (raw.test_slices.count != null) {
      stack.testSlices = {
        mode: 'auto',
        count: raw.test_slices.count,
        pin: raw.test_slices.pin,
      };
    }
  }
  return stack;
}

export function parsePipelineYaml(yaml: string): Level[] {
  const doc = YAML.load(yaml) as any;
  if (!doc?.levels) return [];
  return doc.levels.map((raw: any) => ({
    id: raw.id,
    stacks: (raw.stacks || []).map(parseStackYaml),
    resume: raw.resume ?? false,
    timeout: raw.timeout ?? 30,
    names: raw.names,
    extraArgs: raw['extra-args'],
    buildFile: raw['build-file'],
  }));
}

export function parseOverunityYaml(yaml: string): {
  buildConfig: Record<string, unknown>;
  backendSections: Record<string, any>;
  org: string;
  topologyId?: string;
} {
  const doc = YAML.load(yaml) as any;
  const buildConfig: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(doc.build || {})) {
    buildConfig[key] = value;
  }
  if (!buildConfig.provider) buildConfig.provider = 'maven';
  const backendSections: Record<string, any> = {};
  for (const type of ['dashboard', 'publish', 'events', 'storage', 'counter']) {
    if (doc[type]) {
      backendSections[type] = doc[type];
    }
  }
  return {
    buildConfig,
    backendSections,
    org: doc.org || '',
    topologyId: doc['topology-id'],
  };
}
