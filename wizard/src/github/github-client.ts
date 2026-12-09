export interface GitHubRepo {
  name: string;
  full_name: string;
  default_branch: string;
  language: string | null;
  topics: string[];
}

export interface TokenInfo {
  login: string;
  scopes: string[];
}

const LINK_NEXT = /<([^>]+)>;\s*rel="next"/;

export class GitHubClient {
  private token: string;
  private baseUrl = 'https://api.github.com';

  constructor(token: string) {
    this.token = token;
  }

  async validateToken(): Promise<TokenInfo> {
    const res = await this.get('/user');
    const body = await res.json();
    const scopes = (res.headers.get('x-oauth-scopes') ?? '')
      .split(',').map(s => s.trim()).filter(Boolean);
    return { login: body.login, scopes };
  }

  async listOrgRepos(org: string): Promise<GitHubRepo[]> {
    const repos: GitHubRepo[] = [];
    let url: string | null = `/orgs/${org}/repos?per_page=100&type=all`;
    while (url) {
      const res = await this.get(url);
      const page = await res.json() as GitHubRepo[];
      repos.push(...page);
      const link = res.headers.get('link');
      const match = link ? LINK_NEXT.exec(link) : null;
      url = match ? match[1].replace(this.baseUrl, '') : null;
    }
    return repos;
  }

  async getFileContent(owner: string, repo: string, path: string): Promise<string | null> {
    try {
      const res = await this.get(`/repos/${owner}/${repo}/contents/${path}`);
      if (res.status === 404) return null;
      const body = await res.json();
      if (body.encoding === 'base64' && body.content) {
        return atob(body.content.replace(/\n/g, ''));
      }
      return body.content ?? null;
    } catch {
      return null;
    }
  }

  async fileExists(owner: string, repo: string, path: string): Promise<boolean> {
    try {
      const res = await fetch(`${this.baseUrl}/repos/${owner}/${repo}/contents/${path}`, {
        method: 'HEAD',
        headers: this.headers(),
      });
      return res.ok;
    } catch {
      return false;
    }
  }

  async getRepoPublicKey(owner: string, repo: string): Promise<{ key_id: string; key: string }> {
    const res = await this.get(`/repos/${owner}/${repo}/actions/secrets/public-key`);
    return res.json();
  }

  async setRepoSecret(owner: string, repo: string, name: string, encryptedValue: string, keyId: string): Promise<void> {
    const url = `${this.baseUrl}/repos/${owner}/${repo}/actions/secrets/${name}`;
    const res = await fetch(url, {
      method: 'PUT',
      headers: { ...this.headers(), 'Content-Type': 'application/json' },
      body: JSON.stringify({ encrypted_value: encryptedValue, key_id: keyId }),
    });
    if (!res.ok) throw new Error(`GitHub API error: ${res.status} ${await res.text()}`);
  }

  private async get(url: string): Promise<Response> {
    const fullUrl = url.startsWith('http') ? url : `${this.baseUrl}${url}`;
    const res = await fetch(fullUrl, { headers: this.headers() });
    if (!res.ok && res.status !== 404) {
      throw new Error(`GitHub API error: ${res.status} ${await res.text()}`);
    }
    return res;
  }

  private headers(): Record<string, string> {
    return {
      'Authorization': `Bearer ${this.token}`,
      'Accept': 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
    };
  }
}
