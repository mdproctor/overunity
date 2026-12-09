import { describe, it, expect, vi } from 'vitest';
import { GitHubClient } from './github-client.js';
import { OrgScanner } from './org-scanner.js';
import { SecretsManager } from './secrets-manager.js';
import { autoSuggest } from '../topology/auto-suggest.js';
import { createRepoEntry } from '../shared/types.js';

describe('end-to-end: scan → detect → parse → suggest', () => {
  it('scans org, detects build tools, parses deps, suggests levels', async () => {
    const mockFetch = vi.fn();
    vi.stubGlobal('fetch', mockFetch);

    const client = new GitHubClient('ghp_test');
    const scanner = new OrgScanner(client);

    mockFetch.mockResolvedValueOnce({
      ok: true, status: 200,
      json: () => Promise.resolve([
        { name: 'platform', full_name: 'myorg/platform', default_branch: 'main', language: 'Java', topics: [] },
        { name: 'engine', full_name: 'myorg/engine', default_branch: 'main', language: 'Java', topics: [] },
        { name: 'work', full_name: 'myorg/work', default_branch: 'main', language: 'Java', topics: [] },
      ]),
      headers: new Headers(),
    });

    for (let i = 0; i < 15; i++) {
      const isPom = i % 5 === 0;
      mockFetch.mockResolvedValueOnce({ ok: isPom, status: isPom ? 200 : 404, headers: new Headers() });
    }

    const repos = await scanner.scanOrg('myorg');
    expect(repos).toHaveLength(3);
    expect(repos.every(r => r.provider === 'maven')).toBe(true);

    const platformPom = '<project><artifactId>platform</artifactId></project>';
    const enginePom = `<project><artifactId>engine</artifactId>
      <dependencies><dependency><groupId>io.myorg</groupId><artifactId>platform</artifactId></dependency></dependencies>
    </project>`;
    const workPom = `<project><artifactId>work</artifactId>
      <dependencies><dependency><groupId>io.myorg</groupId><artifactId>engine</artifactId></dependency></dependencies>
    </project>`;

    mockFetch
      .mockResolvedValueOnce({ ok: true, status: 200, json: () => Promise.resolve({ content: btoa(platformPom), encoding: 'base64' }), headers: new Headers() })
      .mockResolvedValueOnce({ ok: true, status: 200, json: () => Promise.resolve({ content: btoa(enginePom), encoding: 'base64' }), headers: new Headers() })
      .mockResolvedValueOnce({ ok: true, status: 200, json: () => Promise.resolve({ content: btoa(workPom), encoding: 'base64' }), headers: new Headers() });

    const edges = await scanner.scanDependencies(repos);
    expect(edges).toHaveLength(2);

    const repoEntries = repos.map(r => createRepoEntry({ name: r.name, provider: r.provider }));
    const levels = autoSuggest(repoEntries, edges);
    expect(levels).toHaveLength(3);
    expect(levels[0].stacks[0].repos).toEqual(['platform']);
    expect(levels[1].stacks[0].repos).toEqual(['engine']);
    expect(levels[2].stacks[0].repos).toEqual(['work']);
  });

  it('secrets manager identifies requirements from topology', () => {
    const client = new GitHubClient('ghp_test');
    const mgr = new SecretsManager(client);
    const workspace = {
      id: 'ws', name: 'test', topologies: [], dashboards: [], preferences: {},
      infrastructure: [{
        id: 'infra-dash', type: 'dashboard' as const, implementation: 'cloudflare',
        name: 'Dashboard', config: { 'token-secret': 'CI_DASHBOARD_TOKEN' },
        status: 'configured' as const,
      }],
    };
    const topology = {
      id: 'test', name: 'test', org: 'myorg',
      repos: [
        { id: '1', name: 'platform', provider: 'maven', appearances: [{ levelId: 'L0' }] },
        { id: '2', name: 'engine', provider: 'maven', appearances: [{ levelId: 'L1' }] },
      ],
      levels: [], buildConfig: { provider: 'maven', 'base-modules': [] as string[], 'artifact-group': '', 'test-timing': 'skip', 'flaky-detection': false, 'submodule-depth': 50 },
      backendRefs: [{ type: 'dashboard' as const, infraId: 'infra-dash' }],
      overrides: {},
    };
    const secrets = mgr.getRequiredSecrets(topology, workspace);
    expect(secrets).toHaveLength(2);
    expect(secrets[0].name).toBe('GH_PAT');
    expect(secrets[0].repos).toEqual(['platform', 'engine']);
    expect(secrets[1].name).toBe('CI_DASHBOARD_TOKEN');
  });
});
