import { describe, it, expect, beforeEach, vi } from 'vitest';
import { GitHubClient, type GitHubRepo } from './github-client.js';

const mockFetch = vi.fn();
vi.stubGlobal('fetch', mockFetch);

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
    headers: new Headers(headers),
  };
}

describe('GitHubClient', () => {
  let client: GitHubClient;

  beforeEach(() => {
    client = new GitHubClient('ghp_test_token');
    mockFetch.mockReset();
  });

  it('validates token and returns login + scopes', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(
      { login: 'mdproctor' }, 200,
      { 'x-oauth-scopes': 'repo, admin:org' }
    ));
    const info = await client.validateToken();
    expect(info.login).toBe('mdproctor');
    expect(info.scopes).toContain('repo');
    expect(info.scopes).toContain('admin:org');
  });

  it('rejects invalid token', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ message: 'Bad credentials' }, 401));
    await expect(client.validateToken()).rejects.toThrow(/401/);
  });

  it('lists org repos with pagination', async () => {
    const page1: Partial<GitHubRepo>[] = [{ name: 'engine', full_name: 'myorg/engine' }];
    const page2: Partial<GitHubRepo>[] = [{ name: 'work', full_name: 'myorg/work' }];
    mockFetch
      .mockResolvedValueOnce(jsonResponse(page1, 200, {
        link: '<https://api.github.com/orgs/myorg/repos?page=2>; rel="next"'
      }))
      .mockResolvedValueOnce(jsonResponse(page2, 200));
    const repos = await client.listOrgRepos('myorg');
    expect(repos).toHaveLength(2);
    expect(repos[0].name).toBe('engine');
    expect(repos[1].name).toBe('work');
  });

  it('reads file content via Contents API', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({
      content: btoa('hello world'), encoding: 'base64'
    }));
    const content = await client.getFileContent('myorg', 'engine', 'pom.xml');
    expect(content).toBe('hello world');
  });

  it('returns null for missing file', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ message: 'Not Found' }, 404));
    const content = await client.getFileContent('myorg', 'engine', 'missing.txt');
    expect(content).toBeNull();
  });

  it('checks file existence', async () => {
    mockFetch
      .mockResolvedValueOnce({ ok: true, status: 200, headers: new Headers() })
      .mockResolvedValueOnce({ ok: false, status: 404, headers: new Headers() });
    expect(await client.fileExists('myorg', 'engine', 'pom.xml')).toBe(true);
    expect(await client.fileExists('myorg', 'engine', 'Cargo.toml')).toBe(false);
  });
});
