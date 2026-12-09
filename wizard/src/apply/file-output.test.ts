import { describe, it, expect } from 'vitest';
import type { Topology, Workspace } from '../shared/types.js';
import {
  generateFiles,
  generateReadme,
  statusIcon,
  statusLabel,
  allWritten,
  hasErrors,
} from './file-output.js';

function minimalTopology(): Topology {
  return {
    id: 't1',
    name: 'my-project',
    org: 'myorg',
    repos: [
      { id: 'r1', name: 'platform', provider: 'maven', appearances: [{ levelId: 'L0' }] },
      { id: 'r2', name: 'engine', provider: 'maven', appearances: [{ levelId: 'L1' }] },
    ],
    levels: [
      { id: 'L0', stacks: [{ repos: ['platform'] }], resume: false, timeout: 30 },
      { id: 'L1', stacks: [{ repos: ['engine'] }], resume: false, timeout: 30 },
    ],
    buildConfig: { provider: 'maven', 'base-modules': ['parent'], 'artifact-group': 'com.myorg' },
    backendRefs: [],
    overrides: {},
  };
}

describe('generateFiles', () => {
  it('produces three files', () => {
    const files = generateFiles(minimalTopology());
    expect(files).toHaveLength(3);
    expect(files.map(f => f.path)).toEqual([
      'pipeline.yaml',
      'overunity.yaml',
      '.github/workflows/ci.yml',
    ]);
  });

  it('pipeline.yaml contains level structure', () => {
    const files = generateFiles(minimalTopology());
    const pipeline = files.find(f => f.path === 'pipeline.yaml')!;
    expect(pipeline.content).toContain('L0');
    expect(pipeline.content).toContain('L1');
    expect(pipeline.content).toContain('platform');
    expect(pipeline.content).toContain('engine');
  });

  it('overunity.yaml contains org and build config', () => {
    const files = generateFiles(minimalTopology());
    const overunity = files.find(f => f.path === 'overunity.yaml')!;
    expect(overunity.content).toContain('org: myorg');
    expect(overunity.content).toContain('provider: maven');
  });

  it('workflow yaml contains reactor reference', () => {
    const files = generateFiles(minimalTopology());
    const workflow = files.find(f => f.path === '.github/workflows/ci.yml')!;
    expect(workflow.content).toContain('mdproctor/overunity');
    expect(workflow.content).toContain('reactor.yml@main');
  });

  it('passes workspace to overunity generator for backend resolution', () => {
    const topo = minimalTopology();
    topo.backendRefs = [{ type: 'dashboard', infraId: 'infra-1' }];
    const ws: Workspace = {
      id: 'ws1', name: 'test',
      topologies: [topo],
      infrastructure: [{
        id: 'infra-1', type: 'dashboard', implementation: 'cloudflare',
        name: 'Dashboard: cloudflare',
        config: { url: 'https://dash.example.com', 'token-secret': 'MY_TOKEN' },
        status: 'deployed',
      }],
      dashboards: [],
      preferences: {},
    };
    const files = generateFiles(topo, ws);
    const overunity = files.find(f => f.path === 'overunity.yaml')!;
    expect(overunity.content).toContain('backend: cloudflare');
    expect(overunity.content).toContain('https://dash.example.com');
  });
});

describe('generateReadme', () => {
  it('lists all file paths', () => {
    const files = generateFiles(minimalTopology());
    const readme = generateReadme(files);
    expect(readme).toContain('pipeline.yaml');
    expect(readme).toContain('overunity.yaml');
    expect(readme).toContain('.github/workflows/ci.yml');
  });

  it('includes setup instructions', () => {
    const readme = generateReadme(generateFiles(minimalTopology()));
    expect(readme).toContain('Extract');
    expect(readme).toContain('Commit');
  });
});

describe('statusIcon', () => {
  it('returns correct icons', () => {
    expect(statusIcon('done')).toBe('✓');
    expect(statusIcon('writing')).toBe('●');
    expect(statusIcon('pending')).toBe('○');
    expect(statusIcon('error')).toBe('✗');
  });
});

describe('statusLabel', () => {
  it('returns correct labels', () => {
    expect(statusLabel('done')).toBe('written');
    expect(statusLabel('writing')).toBe('writing…');
    expect(statusLabel('pending')).toBe('pending');
    expect(statusLabel('error')).toBe('error');
  });
});

describe('allWritten', () => {
  it('returns true when all done', () => {
    expect(allWritten([
      { path: 'a', content: '', existingContent: null, writeStatus: 'done' },
      { path: 'b', content: '', existingContent: null, writeStatus: 'done' },
    ])).toBe(true);
  });

  it('returns false when some pending', () => {
    expect(allWritten([
      { path: 'a', content: '', existingContent: null, writeStatus: 'done' },
      { path: 'b', content: '', existingContent: null, writeStatus: 'pending' },
    ])).toBe(false);
  });

  it('returns false for empty array', () => {
    expect(allWritten([])).toBe(false);
  });
});

describe('hasErrors', () => {
  it('returns true when any error', () => {
    expect(hasErrors([
      { path: 'a', content: '', existingContent: null, writeStatus: 'done' },
      { path: 'b', content: '', existingContent: null, writeStatus: 'error', error: 'fail' },
    ])).toBe(true);
  });

  it('returns false when no errors', () => {
    expect(hasErrors([
      { path: 'a', content: '', existingContent: null, writeStatus: 'done' },
      { path: 'b', content: '', existingContent: null, writeStatus: 'pending' },
    ])).toBe(false);
  });
});
