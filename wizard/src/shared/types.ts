import { v4 as uuid } from 'uuid';
import type { DeployState } from './deploy-types.js';

export type RuntimeMode = 'electron' | 'browser' | 'download';

export type BackendCategory = 'dashboard' | 'publish' | 'events' | 'storage' | 'counter';

export interface LevelAppearance {
  levelId: string;
  buildFile?: string;
  extraArgs?: string;
  stackPosition?: number;
}

export interface RepoEntry {
  id: string;
  name: string;
  displayName?: string;
  provider: string;
  appearances: LevelAppearance[];
  manuallyPlaced?: boolean;
}

export interface ManualSlice {
  name: string;
  modules: string;
}

export interface PinnedSlice {
  slice: number;
  modules: string[];
}

export interface SliceConfig {
  mode: 'auto' | 'manual';
  count?: number;
  slices?: ManualSlice[];
  pin?: PinnedSlice[];
}

export interface Stack {
  repos: string[];
  testSlices?: SliceConfig;
}

export interface Level {
  id: string;
  stacks: Stack[];
  resume: boolean;
  timeout: number;
  names?: Record<string, string>;
  extraArgs?: Record<string, string>;
  buildFile?: Record<string, string>;
}

export interface RepoOverride {
  buildFile?: string;
  skipTests?: boolean;
  timeout?: number;
}

export interface BackendRef {
  type: BackendCategory;
  infraId: string;
}



export interface Topology {
  id: string;
  name: string;
  org: string;
  topologyId?: string;
  repos: RepoEntry[];
  levels: Level[];
  buildConfig: Record<string, unknown>;
  backendRefs: BackendRef[];
  overrides: Record<string, RepoOverride>;
}

export interface InfraConfig {
  id: string;
  type: BackendCategory;
  implementation: string;
  name: string;
  config: Record<string, unknown>;
  status: 'configured' | 'deploying' | 'deployed' | 'error';
  deployState?: DeployState;
}

export interface DataSource {
  id: string;
  url: string;
  org: string;
  label: string;
}

export interface DashboardConfig {
  id: string;
  name: string;
  sources: DataSource[];
}

export interface Preferences {
  sidebarWidth?: number;
  lastTopologyId?: string;
  theme?: string;
}

export interface Workspace {
  id: string;
  name: string;
  topologies: Topology[];
  infrastructure: InfraConfig[];
  dashboards: DashboardConfig[];
  preferences: Preferences;
}

export function createTopology(opts: { name: string; org: string }): Topology {
  return {
    id: uuid(),
    name: opts.name,
    org: opts.org,
    repos: [],
    levels: [],
    buildConfig: {
      provider: 'maven',
      'base-modules': [],
      'artifact-group': '',
      'test-timing': 'skip',
      'flaky-detection': false,
      'submodule-depth': 50,
    },
    backendRefs: [],
    overrides: {},
  };
}

export function createLevel(opts: { id: string; resume?: boolean; timeout?: number }): Level {
  return {
    id: opts.id,
    stacks: [],
    resume: opts.resume ?? false,
    timeout: opts.timeout ?? 30,
  };
}

export function createRepoEntry(opts: { name: string; provider: string }): RepoEntry {
  return {
    id: uuid(),
    name: opts.name,
    provider: opts.provider,
    appearances: [{ levelId: '' }],
  };
}

export function createStack(opts: { repos: string[]; testSlices?: SliceConfig }): Stack {
  return { repos: opts.repos, testSlices: opts.testSlices };
}

export function addAppearance(repo: RepoEntry, appearance: LevelAppearance): RepoEntry {
  return { ...repo, appearances: [...repo.appearances, appearance] };
}

export function createWorkspace(name: string): Workspace {
  return {
    id: uuid(),
    name,
    topologies: [],
    infrastructure: [],
    dashboards: [],
    preferences: {},
  };
}
