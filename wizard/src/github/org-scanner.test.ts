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

// @vitest-environment jsdom
describe('detectBomModules', () => {
  const NS = 'xmlns="http://maven.apache.org/POM/4.0.0"';

  function bomPom(artifactId: string): string {
    return `<project ${NS}><packaging>pom</packaging><artifactId>${artifactId}</artifactId><dependencyManagement><dependencies/></dependencyManagement></project>`;
  }
  function rootPom(modules: string[]): string {
    const mods = modules.map(m => `<module>${m}</module>`).join('');
    return `<project ${NS}><packaging>pom</packaging><modules>${mods}</modules></project>`;
  }
  function scannedRepo(name: string, provider = 'maven', selected = true): ScannedRepo {
    return { name, fullName: `myorg/${name}`, provider, selected, language: 'Java' };
  }

  it('returns repo-prefixed paths for detected BOM modules', async () => {
    const getFileContent = vi.fn().mockImplementation((_o: string, _r: string, path: string) => {
      if (path === 'pom.xml') return Promise.resolve(rootPom(['bom/core-bom', 'engine']));
      if (path === 'bom/core-bom/pom.xml') return Promise.resolve(bomPom('core-bom'));
      if (path === 'engine/pom.xml') return Promise.resolve(`<project ${NS}><packaging>jar</packaging></project>`);
      return Promise.resolve(null);
    });
    const scanner = new OrgScanner(mockClient({ getFileContent }));
    const result = await scanner.detectBomModules([scannedRepo('myrepo')]);
    expect(result).toEqual(['myrepo/bom/core-bom']);
  });

  it('produces zero API calls for non-maven repos', async () => {
    const getFileContent = vi.fn().mockResolvedValue(null);
    const scanner = new OrgScanner(mockClient({ getFileContent }));
    await scanner.detectBomModules([scannedRepo('myrepo', 'npm')]);
    expect(getFileContent).not.toHaveBeenCalled();
  });

  it('produces zero API calls for non-selected repos', async () => {
    const getFileContent = vi.fn().mockResolvedValue(null);
    const scanner = new OrgScanner(mockClient({ getFileContent }));
    await scanner.detectBomModules([scannedRepo('myrepo', 'maven', false)]);
    expect(getFileContent).not.toHaveBeenCalled();
  });

  it('fetches exactly 50 module pom.xml files when root POM has 51 modules', async () => {
    const modules = Array.from({ length: 51 }, (_, i) => `mod${i}`);
    const getFileContent = vi.fn().mockImplementation((_o: string, _r: string, path: string) => {
      if (path === 'pom.xml') return Promise.resolve(rootPom(modules));
      return Promise.resolve(`<project ${NS}><packaging>jar</packaging></project>`);
    });
    const scanner = new OrgScanner(mockClient({ getFileContent }));
    await scanner.detectBomModules([scannedRepo('myrepo')]);
    // 1 root pom.xml + 50 module pom.xml calls (cap applied, not 51)
    expect(getFileContent).toHaveBeenCalledTimes(51);
  });

  it('continues scanning remaining repos when one repo throws', async () => {
    const getFileContent = vi.fn().mockImplementation((_o: string, repo: string, path: string) => {
      if (repo === 'broken' && path === 'pom.xml') return Promise.reject(new Error('rate limit'));
      if (path === 'pom.xml') return Promise.resolve(rootPom(['bom/core-bom']));
      if (path === 'bom/core-bom/pom.xml') return Promise.resolve(bomPom('core-bom'));
      return Promise.resolve(null);
    });
    const scanner = new OrgScanner(mockClient({ getFileContent }));
    const result = await scanner.detectBomModules([
      scannedRepo('broken'),
      scannedRepo('healthy'),
    ]);
    expect(result).toEqual(['healthy/bom/core-bom']);
  });
});
