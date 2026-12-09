import type { GitHubClient } from './github-client.js';
import type { Topology, Workspace } from '../shared/types.js';
import sodium from 'libsodium-wrappers';

export interface SecretRequirement {
  name: string;
  description: string;
  scope: 'all-repos' | 'caller-repo';
  repos: string[];
}

export interface SecretFailure {
  repo: string;
  error: string;
}

export interface DistributeResult {
  successes: string[];
  failures: SecretFailure[];
}

export class SecretsManager {
  constructor(private client: GitHubClient) {}

  getRequiredSecrets(topology: Topology, workspace: Workspace): SecretRequirement[] {
    const allRepos = topology.repos.map(r => r.name);
    const secrets: SecretRequirement[] = [
      { name: 'GH_PAT', description: 'Personal Access Token with repo scope for cross-repo dispatch',
        scope: 'all-repos', repos: allRepos },
    ];
    for (const ref of topology.backendRefs) {
      const infra = workspace.infrastructure.find(i => i.id === ref.infraId);
      if (!infra) continue;
      const tokenKey = infra.config['token-secret'] as string | undefined;
      if (tokenKey) {
        secrets.push({
          name: tokenKey,
          description: `Auth token for ${ref.type} backend (${infra.implementation})`,
          scope: 'caller-repo', repos: allRepos.slice(0, 1),
        });
      }
    }
    return secrets;
  }

  async distributeSecret(org: string, repos: string[], name: string, value: string): Promise<DistributeResult> {
    await sodium.ready;
    const successes: string[] = [];
    const failures: SecretFailure[] = [];
    for (const repo of repos) {
      try {
        const { key_id, key } = await this.client.getRepoPublicKey(org, repo);
        const encrypted = this.encrypt(value, key);
        await this.client.setRepoSecret(org, repo, name, encrypted, key_id);
        successes.push(repo);
      } catch (err) {
        failures.push({ repo, error: err instanceof Error ? err.message : String(err) });
      }
    }
    return { successes, failures };
  }

  private encrypt(value: string, publicKeyBase64: string): string {
    const publicKey = sodium.from_base64(publicKeyBase64, sodium.base64_variants.ORIGINAL);
    const messageBytes = sodium.from_string(value);
    const encrypted = sodium.crypto_box_seal(messageBytes, publicKey);
    return sodium.to_base64(encrypted, sodium.base64_variants.ORIGINAL);
  }
}
