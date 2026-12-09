import { describe, it, expect, vi } from 'vitest';
import { OrgScanner, type ScannedRepo, parseGradleDeps } from './org-scanner.js';
import type { GitHubClient, GitHubRepo } from './github-client.js';
import type { DepEdge } from '../topology/auto-suggest.js';

function mockClient(overrides: Partial<GitHubClient> = {}): GitHubClient {
  return {
    validateToken: vi.fn(),
    listOrgRepos: vi.fn().mockResolvedValue([]),
    getFileContent: vi.fn().mockResolvedValue(null),
    fileExists: vi.fn().mockResolvedValue(false),
    getRepoPublicKey: vi.fn(),
    setRepoSecret: vi.fn(),
    ...overrides,
  } as unknown as GitHubClient;
}

describe('OrgScanner', () => {
  it('detects maven repos', async () => {
    const client = mockClient({
      listOrgRepos: vi.fn().mockResolvedValue([
        { name: 'engine', full_name: 'myorg/engine', default_branch: 'main', language: 'Java', topics: [] },
      ] as GitHubRepo[]),
      fileExists: vi.fn().mockImplementation((_o: string, _r: string, path: string) =>
        Promise.resolve(path === 'pom.xml')),
    });
    const scanner = new OrgScanner(client);
    const repos = await scanner.scanOrg('myorg');
    expect(repos).toHaveLength(1);
    expect(repos[0].provider).toBe('maven');
  });

  it('detects npm repos', async () => {
    const client = mockClient({
      listOrgRepos: vi.fn().mockResolvedValue([
        { name: 'chat-app', full_name: 'myorg/chat-app', default_branch: 'main', language: 'TypeScript', topics: [] },
      ] as GitHubRepo[]),
      fileExists: vi.fn().mockImplementation((_o: string, _r: string, path: string) =>
        Promise.resolve(path === 'package.json')),
    });
    const scanner = new OrgScanner(client);
    const repos = await scanner.scanOrg('myorg');
    expect(repos[0].provider).toBe('npm');
  });

  it('detects gradle repos', async () => {
    const client = mockClient({
      listOrgRepos: vi.fn().mockResolvedValue([
        { name: 'android-app', full_name: 'myorg/android-app', default_branch: 'main', language: 'Kotlin', topics: [] },
      ] as GitHubRepo[]),
      fileExists: vi.fn().mockImplementation((_o: string, _r: string, path: string) =>
        Promise.resolve(path === 'build.gradle' || path === 'build.gradle.kts')),
    });
    const scanner = new OrgScanner(client);
    const repos = await scanner.scanOrg('myorg');
    expect(repos[0].provider).toBe('gradle');
  });

  it('falls back to custom for unknown repos', async () => {
    const client = mockClient({
      listOrgRepos: vi.fn().mockResolvedValue([
        { name: 'scripts', full_name: 'myorg/scripts', default_branch: 'main', language: null, topics: [] },
      ] as GitHubRepo[]),
      fileExists: vi.fn().mockResolvedValue(false),
    });
    const scanner = new OrgScanner(client);
    const repos = await scanner.scanOrg('myorg');
    expect(repos[0].provider).toBe('custom');
  });

  it('scans maven dependencies', async () => {
    const pomContent = `<project>
      <artifactId>engine</artifactId>
      <dependencies>
        <dependency>
          <groupId>io.casehub</groupId>
          <artifactId>platform</artifactId>
        </dependency>
      </dependencies>
    </project>`;
    const client = mockClient({
      getFileContent: vi.fn().mockImplementation((_o: string, repo: string, path: string) => {
        if (repo === 'engine' && path === 'pom.xml') return Promise.resolve(pomContent);
        return Promise.resolve(null);
      }),
    });
    const scanner = new OrgScanner(client);
    const repos: ScannedRepo[] = [
      { name: 'platform', fullName: 'myorg/platform', provider: 'maven', selected: true, language: 'Java' },
      { name: 'engine', fullName: 'myorg/engine', provider: 'maven', selected: true, language: 'Java' },
    ];
    const edges = await scanner.scanDependencies(repos);
    expect(edges).toHaveLength(1);
    expect(edges[0]).toEqual({ from: 'engine', to: 'platform' });
  });

  it('scans npm dependencies', async () => {
    const pkgJson = JSON.stringify({
      name: '@myorg/app',
      dependencies: { '@myorg/core': '^1.0.0', 'lodash': '^4.0.0' },
    });
    const client = mockClient({
      getFileContent: vi.fn().mockImplementation((_o: string, repo: string, path: string) => {
        if (repo === 'app' && path === 'package.json') return Promise.resolve(pkgJson);
        return Promise.resolve(null);
      }),
    });
    const scanner = new OrgScanner(client);
    const repos: ScannedRepo[] = [
      { name: 'core', fullName: 'myorg/core', provider: 'npm', selected: true, language: 'TypeScript' },
      { name: 'app', fullName: 'myorg/app', provider: 'npm', selected: true, language: 'TypeScript' },
    ];
    const edges = await scanner.scanDependencies(repos);
    expect(edges).toHaveLength(1);
    expect(edges[0]).toEqual({ from: 'app', to: 'core' });
  });
});

describe('parseGradleDeps', () => {
  it('parses settings.gradle include directives', () => {
    const settings = `
      rootProject.name = 'my-app'
      include 'core'
      include 'api'
      include 'worker'
    `;
    const known = new Set(['core', 'api', 'worker', 'my-app']);
    const edges = parseGradleDeps(settings, 'my-app', known);
    expect(edges).toHaveLength(3);
    expect(edges[0]).toEqual({ from: 'my-app', to: 'core' });
  });

  it('ignores unknown modules', () => {
    const settings = `include 'core', 'external-lib'`;
    const known = new Set(['core', 'my-app']);
    const edges = parseGradleDeps(settings, 'my-app', known);
    expect(edges).toHaveLength(1);
  });

  it('handles colon-prefixed module names', () => {
    const settings = `include ':core', ':api'`;
    const known = new Set(['core', 'api', 'my-app']);
    const edges = parseGradleDeps(settings, 'my-app', known);
    expect(edges).toHaveLength(2);
  });
});
