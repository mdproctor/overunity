import { describe, it, expect } from 'vitest';
import {
  createTopology, createLevel, createRepoEntry, createStack,
  addAppearance, createWorkspace,
  type Topology, type RepoEntry, type InfraConfig, type BackendRef, type BackendCategory,
} from './types.js';

describe('types', () => {
  it('creates a topology with defaults', () => {
    const t = createTopology({ name: 'casehub-all', org: 'casehubio' });
    expect(t.id).toBeTruthy();
    expect(t.name).toBe('casehub-all');
    expect(t.org).toBe('casehubio');
    expect(t.repos).toEqual([]);
    expect(t.levels).toEqual([]);
  });

  it('creates a repo entry with single level appearance', () => {
    const r = createRepoEntry({ name: 'engine', provider: 'maven' });
    expect(r.appearances).toHaveLength(1);
    expect(r.appearances[0].levelId).toBe('');
  });

  it('adds an appearance for a splice', () => {
    const r = createRepoEntry({ name: 'qhorus', provider: 'maven' });
    const spliced = addAppearance(r, { levelId: 'L2', extraArgs: '-pl api -am' });
    expect(spliced.appearances).toHaveLength(2);
    expect(spliced.appearances[1].extraArgs).toBe('-pl api -am');
  });

  it('creates a stack with test slices', () => {
    const s = createStack({
      repos: ['engine'],
      testSlices: { mode: 'auto', count: 3 },
    });
    expect(s.testSlices?.mode).toBe('auto');
    expect(s.testSlices?.count).toBe(3);
  });

  it('creates a level with resume and timeout', () => {
    const l = createLevel({ id: 'L3', resume: true, timeout: 45 });
    expect(l.resume).toBe(true);
    expect(l.timeout).toBe(45);
  });
});

describe('updated data model', () => {
  it('createTopology uses kebab-case buildConfig keys', () => {
    const t = createTopology({ name: 'test', org: 'myorg' });
    expect(t.buildConfig).toHaveProperty('provider');
    expect(t.buildConfig).toHaveProperty('base-modules');
    expect(t.buildConfig).toHaveProperty('artifact-group');
    expect(t.buildConfig).toHaveProperty('test-timing');
    expect(t.buildConfig).toHaveProperty('flaky-detection');
    expect(t.buildConfig).toHaveProperty('submodule-depth');
    expect(t.buildConfig).not.toHaveProperty('baseModules');
    expect(t.buildConfig).not.toHaveProperty('testTiming');
    expect(t.buildConfig).not.toHaveProperty('flakyDetection');
  });

  it('createTopology buildConfig has correct defaults', () => {
    const t = createTopology({ name: 'test', org: 'myorg' });
    expect(t.buildConfig.provider).toBe('maven');
    expect(t.buildConfig['base-modules']).toEqual([]);
    expect(t.buildConfig['artifact-group']).toBe('');
    expect(t.buildConfig['test-timing']).toBe('skip');
    expect(t.buildConfig['flaky-detection']).toBe(false);
    expect(t.buildConfig['submodule-depth']).toBe(50);
  });

  it('InfraConfig shape is correct', () => {
    const infra: InfraConfig = {
      id: 'infra-1', type: 'dashboard', implementation: 'cloudflare',
      name: 'My Dashboard', config: { url: 'https://...', 'token-secret': 'TOK' },
      status: 'configured',
    };
    expect(infra.type).toBe('dashboard');
    expect(infra.implementation).toBe('cloudflare');
    expect(infra.config['token-secret']).toBe('TOK');
    expect(infra.deployState).toBeUndefined();
  });

  it('InfraConfig supports deploying status and deploy state', () => {
    const infra: InfraConfig = {
      id: 'infra-2', type: 'storage', implementation: 'turso',
      name: 'Turso DB', config: { url: 'https://turso.dev' },
      status: 'deploying',
      deployState: {
        steps: [
          { id: 'create-db', status: 'done' },
          { id: 'get-token', status: 'running' },
        ],
        deployContext: { databaseUrl: 'https://turso.dev/db/my-db' },
      },
    };
    expect(infra.status).toBe('deploying');
    expect(infra.deployState?.steps).toHaveLength(2);
    expect(infra.deployState?.deployContext?.databaseUrl).toBe('https://turso.dev/db/my-db');
  });

  it('BackendRef is a thin pointer with required infraId', () => {
    const ref: BackendRef = { type: 'dashboard', infraId: 'infra-1' };
    expect(ref.infraId).toBe('infra-1');
    expect(ref.type).toBe('dashboard');
    expect(ref).not.toHaveProperty('config');
  });

  it('BackendCategory does not include cache', () => {
    const categories: BackendCategory[] = ['dashboard', 'publish', 'events', 'storage', 'counter'];
    expect(categories).toHaveLength(5);
    expect(categories).not.toContain('cache');
  });
});
