import { describe, it, expect, vi } from 'vitest';
import { SecretsManager } from './secrets-manager.js';
import { createTopology, createWorkspace } from '../shared/types.js';
import type { InfraConfig } from '../shared/types.js';
import type { GitHubClient } from './github-client.js';

function mockClient(): GitHubClient {
  return {
    validateToken: vi.fn(),
    listOrgRepos: vi.fn(),
    getFileContent: vi.fn(),
    fileExists: vi.fn(),
    getRepoPublicKey: vi.fn().mockResolvedValue({ key_id: 'key-1', key: 'uQ49G748byZPqXBuJvaLtNUtlv+WJ2yP7l0wQlRH8qk=' }),
    setRepoSecret: vi.fn().mockResolvedValue(undefined),
  } as unknown as GitHubClient;
}

describe('SecretsManager', () => {
  it('identifies GH_PAT as required for any topology', () => {
    const t = createTopology({ name: 'test', org: 'myorg' });
    const ws = createWorkspace('test');
    t.repos = [
      { id: '1', name: 'engine', provider: 'maven', appearances: [{ levelId: 'L0' }] },
      { id: '2', name: 'work', provider: 'maven', appearances: [{ levelId: 'L1' }] },
    ];
    const mgr = new SecretsManager(mockClient());
    const secrets = mgr.getRequiredSecrets(t, ws);
    expect(secrets.some(s => s.name === 'GH_PAT')).toBe(true);
    expect(secrets.find(s => s.name === 'GH_PAT')!.repos).toEqual(['engine', 'work']);
  });

  it('identifies DASHBOARD_TOKEN when dashboard backend configured', () => {
    const t = createTopology({ name: 'test', org: 'myorg' });
    const ws = createWorkspace('test');
    const infra: InfraConfig = {
      id: 'infra-dash', type: 'dashboard', implementation: 'cloudflare',
      name: 'Dashboard', config: { 'token-secret': 'CI_DASHBOARD_TOKEN' },
      status: 'configured',
    };
    ws.infrastructure = [infra];
    t.repos = [{ id: '1', name: 'engine', provider: 'maven', appearances: [{ levelId: 'L0' }] }];
    t.backendRefs = [{ type: 'dashboard', infraId: 'infra-dash' }];
    const mgr = new SecretsManager(mockClient());
    const secrets = mgr.getRequiredSecrets(t, ws);
    expect(secrets.some(s => s.name === 'CI_DASHBOARD_TOKEN')).toBe(true);
  });

  it('distributes a secret to multiple repos', async () => {
    const client = mockClient();
    const mgr = new SecretsManager(client);
    const result = await mgr.distributeSecret('myorg', ['engine', 'work'], 'GH_PAT', 'ghp_abc123');
    expect(result.successes).toEqual(['engine', 'work']);
    expect(result.failures).toEqual([]);
    expect(client.setRepoSecret).toHaveBeenCalledTimes(2);
  });

  it('reports per-repo failures', async () => {
    const client = mockClient();
    (client.setRepoSecret as ReturnType<typeof vi.fn>)
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error('403 Forbidden'));
    const mgr = new SecretsManager(client);
    const result = await mgr.distributeSecret('myorg', ['engine', 'work'], 'GH_PAT', 'ghp_abc123');
    expect(result.successes).toEqual(['engine']);
    expect(result.failures).toHaveLength(1);
    expect(result.failures[0].repo).toBe('work');
  });

  it('returns empty requirements for topology with no repos', () => {
    const t = createTopology({ name: 'test', org: 'myorg' });
    const ws = createWorkspace('test');
    const mgr = new SecretsManager(mockClient());
    const secrets = mgr.getRequiredSecrets(t, ws);
    expect(secrets.find(s => s.name === 'GH_PAT')!.repos).toEqual([]);
  });
});
