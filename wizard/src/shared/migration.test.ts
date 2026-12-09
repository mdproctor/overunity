import { describe, it, expect } from 'vitest';
import { migrateWorkspace, detectStaleDeployments } from './migration.js';
import type { Workspace, InfraConfig } from './types.js';

describe('workspace migration v1→v2', () => {
  it('converts BackendRef with inline config to InfraConfig pointer', () => {
    const oldWorkspace = {
      id: 'ws1', name: 'Test', topologies: [{
        id: 't1', name: 'test', org: 'myorg', repos: [], levels: [],
        buildConfig: { provider: 'maven', javaVersion: '22', baseModules: [], artifactGroup: '', testTiming: 'skip', flakyDetection: false, submoduleDepth: 50 },
        backendRefs: [{ type: 'dashboard', config: { backend: 'cloudflare', url: 'https://...', tokenSecret: 'TOK' } }],
        overrides: {},
      }],
      infrastructure: [], dashboards: [], preferences: {},
    };
    const migrated = migrateWorkspace(oldWorkspace);
    expect(migrated.topologies[0].backendRefs[0]).toHaveProperty('infraId');
    expect(migrated.topologies[0].backendRefs[0]).not.toHaveProperty('config');
    expect(migrated.infrastructure).toHaveLength(1);
    expect(migrated.infrastructure[0].implementation).toBe('cloudflare');
    expect(migrated.infrastructure[0].config['token-secret']).toBe('TOK');
    expect(migrated.infrastructure[0].config).not.toHaveProperty('tokenSecret');
    expect(migrated.infrastructure[0].config).not.toHaveProperty('backend');
  });

  it('converts buildConfig camelCase to kebab-case', () => {
    const oldWorkspace = {
      id: 'ws', name: 'T', topologies: [{
        id: 't', name: 't', org: 'o', repos: [], levels: [],
        buildConfig: { provider: 'maven', javaVersion: '22', baseModules: ['parent'], artifactGroup: 'io/test', testTiming: 'per-level', flakyDetection: true, submoduleDepth: 50, mavenMirror: 'https://mirror.test' },
        backendRefs: [], overrides: {},
      }],
      infrastructure: [], dashboards: [], preferences: {},
    };
    const migrated = migrateWorkspace(oldWorkspace);
    const bc = migrated.topologies[0].buildConfig;
    expect(bc['java-version']).toBe('22');
    expect(bc['base-modules']).toEqual(['parent']);
    expect(bc['artifact-group']).toBe('io/test');
    expect(bc['test-timing']).toBe('per-level');
    expect(bc['flaky-detection']).toBe(true);
    expect(bc['submodule-depth']).toBe(50);
    expect(bc['maven-mirror']).toBe('https://mirror.test');
    expect(bc).not.toHaveProperty('javaVersion');
    expect(bc).not.toHaveProperty('baseModules');
  });

  it('extracts discriminator as implementation for publish', () => {
    const oldWorkspace = {
      id: 'ws', name: 'T', topologies: [{
        id: 't', name: 't', org: 'o', repos: [], levels: [],
        buildConfig: { provider: 'maven' },
        backendRefs: [{ type: 'publish', config: { target: 'github-pages', repo: 'org/repo' } }],
        overrides: {},
      }],
      infrastructure: [], dashboards: [], preferences: {},
    };
    const migrated = migrateWorkspace(oldWorkspace);
    expect(migrated.infrastructure[0].implementation).toBe('github-pages');
    expect(migrated.infrastructure[0].config).not.toHaveProperty('target');
    expect(migrated.infrastructure[0].config.repo).toBe('org/repo');
  });

  it('none backend creates InfraConfig with empty config', () => {
    const oldWorkspace = {
      id: 'ws', name: 'T', topologies: [{
        id: 't', name: 't', org: 'o', repos: [], levels: [],
        buildConfig: { provider: 'maven' },
        backendRefs: [{ type: 'events', config: { backend: 'none' } }],
        overrides: {},
      }],
      infrastructure: [], dashboards: [], preferences: {},
    };
    const migrated = migrateWorkspace(oldWorkspace);
    expect(migrated.infrastructure[0].implementation).toBe('none');
    expect(migrated.infrastructure[0].config).toEqual({});
    expect(migrated.infrastructure[0].status).toBe('configured');
  });

  it('skips BackendRef that already has infraId and no config', () => {
    const oldWorkspace = {
      id: 'ws', name: 'T', topologies: [{
        id: 't', name: 't', org: 'o', repos: [], levels: [],
        buildConfig: { provider: 'maven', 'base-modules': [] },
        backendRefs: [{ type: 'dashboard', infraId: 'existing-id' }],
        overrides: {},
      }],
      infrastructure: [{ id: 'existing-id', type: 'dashboard', implementation: 'cloudflare', name: 'Dash', config: {}, status: 'configured' }],
      dashboards: [], preferences: {},
    };
    const migrated = migrateWorkspace(oldWorkspace);
    expect(migrated.infrastructure).toHaveLength(1);
    expect(migrated.topologies[0].backendRefs[0].infraId).toBe('existing-id');
  });

  it('creates one InfraConfig per BackendRef, no sharing detection', () => {
    const oldWorkspace = {
      id: 'ws', name: 'T', topologies: [
        { id: 't1', name: 't1', org: 'o', repos: [], levels: [],
          buildConfig: { provider: 'maven' },
          backendRefs: [{ type: 'dashboard', config: { backend: 'cloudflare', url: 'https://same.workers.dev' } }],
          overrides: {} },
        { id: 't2', name: 't2', org: 'o', repos: [], levels: [],
          buildConfig: { provider: 'maven' },
          backendRefs: [{ type: 'dashboard', config: { backend: 'cloudflare', url: 'https://same.workers.dev' } }],
          overrides: {} },
      ],
      infrastructure: [], dashboards: [], preferences: {},
    };
    const migrated = migrateWorkspace(oldWorkspace);
    expect(migrated.infrastructure).toHaveLength(2);
    expect(migrated.topologies[0].backendRefs[0].infraId).not.toBe(
      migrated.topologies[1].backendRefs[0].infraId,
    );
  });
});

describe('stale deployment detection', () => {
  it('transitions deploying infra to error on load', () => {
    const ws: Workspace = {
      id: 'ws', name: 'T', topologies: [], dashboards: [], preferences: {},
      infrastructure: [{
        id: 'i1', type: 'dashboard', implementation: 'cloudflare',
        name: 'Dash', config: {}, status: 'deploying',
        deployState: {
          steps: [
            { id: 's1', status: 'done' },
            { id: 's2', status: 'running' },
            { id: 's3', status: 'pending' },
          ],
        },
      }],
    };
    detectStaleDeployments(ws);
    expect(ws.infrastructure[0].status).toBe('error');
    expect(ws.infrastructure[0].deployState!.steps[0].status).toBe('done');
    expect(ws.infrastructure[0].deployState!.steps[1].status).toBe('error');
    expect(ws.infrastructure[0].deployState!.steps[1].error).toBe('Deployment was interrupted');
    expect(ws.infrastructure[0].deployState!.steps[2].status).toBe('pending');
    expect(ws.infrastructure[0].deployState!.lastError).toContain('interrupted');
  });

  it('leaves configured infra untouched', () => {
    const ws: Workspace = {
      id: 'ws', name: 'T', topologies: [], dashboards: [], preferences: {},
      infrastructure: [{
        id: 'i1', type: 'storage', implementation: 'turso',
        name: 'Storage', config: {}, status: 'configured',
      }],
    };
    detectStaleDeployments(ws);
    expect(ws.infrastructure[0].status).toBe('configured');
  });
});
