import YAML from 'js-yaml';
import type { Topology, Level, Stack, BuildConfig, BackendRef, SliceConfig } from './types.js';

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

export function generateOverunityYaml(topology: Topology): string {
  const bc = topology.buildConfig;
  const doc: any = { org: topology.org };
  if (topology.topologyId) doc['topology-id'] = topology.topologyId;

  const build: any = { provider: bc.provider };
  if (bc.javaVersion) build['java-version'] = bc.javaVersion;
  if (bc.nodeVersion) build['node-version'] = bc.nodeVersion;
  if (bc.baseModules.length > 0) build['base-modules'] = bc.baseModules;
  if (bc.artifactGroup) build['artifact-group'] = bc.artifactGroup;
  if (bc.testTiming !== 'skip') build['test-timing'] = bc.testTiming;
  if (bc.flakyDetection) build['flaky-detection'] = true;
  if (bc.submoduleDepth !== 50) build['submodule-depth'] = bc.submoduleDepth;
  if (bc.mavenMirror) build['maven-mirror'] = bc.mavenMirror;
  if (bc.mavenProxy) build['maven-proxy'] = bc.mavenProxy;
  if (bc.mirrorSeed?.length) build['mirror-seed'] = bc.mirrorSeed;
  if (bc.mirrorPrime?.length) build['mirror-prime'] = bc.mirrorPrime;
  if (bc.cachePath) build['cache-path'] = bc.cachePath;
  if (bc.extraCachePath) build['extra-cache-path'] = bc.extraCachePath;
  if (bc.extraCacheKey) build['extra-cache-key'] = bc.extraCacheKey;
  if (bc.extraWarmCommands?.length) build['extra-warm-commands'] = bc.extraWarmCommands;
  doc.build = build;

  doc.pipeline = 'pipeline.yaml';

  for (const ref of topology.backendRefs) {
    const section: any = {};
    if (ref.type === 'dashboard') {
      section.backend = ref.config.backend || 'none';
      if (ref.config.url) section.url = ref.config.url;
      if (ref.config.tokenSecret) section['token-secret'] = ref.config.tokenSecret;
    } else if (ref.type === 'publish') {
      section.target = ref.config.target || 'none';
      if (ref.config.repo) section.repo = ref.config.repo;
      if (ref.config.url) section.url = ref.config.url;
    } else if (ref.type === 'events') {
      section.backend = ref.config.backend || 'none';
    } else if (ref.type === 'storage') {
      section.backend = ref.config.backend || 'none';
      if (ref.config.url) section.url = ref.config.url;
    } else if (ref.type === 'counter') {
      section.backend = ref.config.backend || 'none';
      if (ref.config.url) section.url = ref.config.url;
    }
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
  buildConfig: BuildConfig;
  backendRefs: BackendRef[];
  org: string;
  topologyId?: string;
} {
  const doc = YAML.load(yaml) as any;
  const b = doc.build || {};
  const buildConfig: BuildConfig = {
    provider: b.provider || 'maven',
    javaVersion: b['java-version'],
    nodeVersion: b['node-version'],
    baseModules: b['base-modules'] || [],
    artifactGroup: b['artifact-group'] || '',
    testTiming: b['test-timing'] || 'skip',
    flakyDetection: b['flaky-detection'] || false,
    submoduleDepth: b['submodule-depth'] ?? 50,
    mavenMirror: b['maven-mirror'],
    mavenProxy: b['maven-proxy'],
    mirrorSeed: b['mirror-seed'],
    mirrorPrime: b['mirror-prime'],
    cachePath: b['cache-path'],
    extraCachePath: b['extra-cache-path'],
    extraCacheKey: b['extra-cache-key'],
    extraWarmCommands: b['extra-warm-commands'],
  };
  const backendRefs: BackendRef[] = [];
  for (const type of ['dashboard', 'publish', 'events', 'storage', 'counter'] as const) {
    if (doc[type]) {
      backendRefs.push({ type, config: doc[type] });
    }
  }
  return {
    buildConfig,
    backendRefs,
    org: doc.org || '',
    topologyId: doc['topology-id'],
  };
}
