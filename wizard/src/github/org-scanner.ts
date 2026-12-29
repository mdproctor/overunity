import type { GitHubClient } from './github-client.js';
import { parseMavenDeps, parseNpmDeps, type DepEdge } from '../topology/auto-suggest.js';
import { getRootModulePaths, isBomOrParentModule } from '../topology/pom-utils.js';

export interface ScannedRepo {
  name: string;
  fullName: string;
  provider: string;
  selected: boolean;
  language: string | null;
}

interface BuildSignature {
  file: string;
  provider: string;
}

const BUILD_SIGNATURES: BuildSignature[] = [
  { file: 'pom.xml', provider: 'maven' },
  { file: 'build.gradle', provider: 'gradle' },
  { file: 'build.gradle.kts', provider: 'gradle' },
  { file: 'package.json', provider: 'npm' },
  { file: 'Cargo.toml', provider: 'rust' },
];

export class OrgScanner {
  constructor(private client: GitHubClient) {}

  async scanOrg(org: string): Promise<ScannedRepo[]> {
    const ghRepos = await this.client.listOrgRepos(org);
    const results: ScannedRepo[] = [];
    for (const repo of ghRepos) {
      const provider = await this.detectBuildTool(org, repo.name);
      results.push({
        name: repo.name,
        fullName: repo.full_name,
        provider,
        selected: provider !== 'custom',
        language: repo.language,
      });
    }
    return results;
  }

  private async detectBuildTool(owner: string, repo: string): Promise<string> {
    const checks = BUILD_SIGNATURES.map(sig =>
      this.client.fileExists(owner, repo, sig.file).then(exists => exists ? sig.provider : null)
    );
    const results = await Promise.all(checks);
    return results.find(r => r !== null) ?? 'custom';
  }

  async scanDependencies(repos: ScannedRepo[]): Promise<DepEdge[]> {
    const knownRepos = new Set(repos.filter(r => r.selected).map(r => r.name));
    const edges: DepEdge[] = [];
    for (const repo of repos) {
      if (!repo.selected) continue;
      const [owner] = repo.fullName.split('/');
      const repoEdges = await this.scanRepoDeps(owner, repo.name, repo.provider, knownRepos);
      edges.push(...repoEdges);
    }
    return edges;
  }

  async detectBomModules(repos: ScannedRepo[]): Promise<string[]> {
    const BOM_MODULE_CAP = 50;
    const allCandidates: string[] = [];
    for (const repo of repos.filter(r => r.selected && r.provider === 'maven')) {
      try {
        const [owner] = repo.fullName.split('/');
        const rootPom = await this.client.getFileContent(owner, repo.name, 'pom.xml');
        if (!rootPom) continue;
        const modulePaths = getRootModulePaths(rootPom).slice(0, BOM_MODULE_CAP);
        for (const modPath of modulePaths) {
          try {
            const modPom = await this.client.getFileContent(owner, repo.name, `${modPath}/pom.xml`);
            if (modPom && isBomOrParentModule(modPom)) {
              allCandidates.push(`${repo.name}/${modPath}`);
            }
          } catch {
            // skip individual module fetch failures
          }
        }
      } catch {
        // skip entire repo on error — do not abort detection for other repos
      }
    }
    return allCandidates;
  }

  private async scanRepoDeps(owner: string, repo: string, provider: string, knownRepos: Set<string>): Promise<DepEdge[]> {
    switch (provider) {
      case 'maven': {
        const pom = await this.client.getFileContent(owner, repo, 'pom.xml');
        return pom ? parseMavenDeps(pom, repo, knownRepos) : [];
      }
      case 'npm': {
        const pkg = await this.client.getFileContent(owner, repo, 'package.json');
        return pkg ? parseNpmDeps(pkg, repo, knownRepos) : [];
      }
      case 'gradle': {
        const settings = await this.client.getFileContent(owner, repo, 'settings.gradle')
          ?? await this.client.getFileContent(owner, repo, 'settings.gradle.kts');
        return settings ? parseGradleDeps(settings, repo, knownRepos) : [];
      }
      default:
        return [];
    }
  }
}

export function parseGradleDeps(settingsGradle: string, repoName: string, knownRepos: Set<string>): DepEdge[] {
  const edges: DepEdge[] = [];
  const moduleRegex = /['"](:?[^'"]+)['"]/g;
  const lines = settingsGradle.split('\n');
  for (const line of lines) {
    if (!line.trim().startsWith('include')) continue;
    let match;
    while ((match = moduleRegex.exec(line)) !== null) {
      const module = match[1].replace(/^:/, '');
      if (knownRepos.has(module) && module !== repoName) {
        edges.push({ from: repoName, to: module });
      }
    }
    moduleRegex.lastIndex = 0;
  }
  return edges;
}
