import type { RepoEntry, Level, Stack } from '../shared/types.js';

export interface DepEdge {
  from: string;
  to: string;
}

export interface DepGraph {
  nodes: string[];
  edges: DepEdge[];
  adjacency: Map<string, string[]>;
  reverseAdj: Map<string, string[]>;
}

export function buildDepGraph(repos: RepoEntry[], edges: DepEdge[]): DepGraph {
  const nodes = repos.map(r => r.name);
  const nodeSet = new Set(nodes);
  const filtered = edges.filter(e => nodeSet.has(e.from) && nodeSet.has(e.to));
  const adjacency = new Map<string, string[]>();
  const reverseAdj = new Map<string, string[]>();
  for (const n of nodes) {
    adjacency.set(n, []);
    reverseAdj.set(n, []);
  }
  for (const e of filtered) {
    adjacency.get(e.from)!.push(e.to);
    reverseAdj.get(e.to)!.push(e.from);
  }
  return { nodes, edges: filtered, adjacency, reverseAdj };
}

export function assignLevels(graph: DepGraph): Map<string, number> {
  const inDegree = new Map<string, number>();
  for (const n of graph.nodes) inDegree.set(n, 0);
  for (const e of graph.edges) {
    inDegree.set(e.from, (inDegree.get(e.from) ?? 0) + 1);
  }

  const queue: string[] = [];
  const levels = new Map<string, number>();
  for (const [n, d] of inDegree) {
    if (d === 0) {
      queue.push(n);
      levels.set(n, 0);
    }
  }

  let processed = 0;
  while (queue.length > 0) {
    const node = queue.shift()!;
    processed++;
    const nodeLevel = levels.get(node)!;
    for (const dependent of graph.reverseAdj.get(node) ?? []) {
      const newLevel = nodeLevel + 1;
      levels.set(dependent, Math.max(levels.get(dependent) ?? 0, newLevel));
      inDegree.set(dependent, (inDegree.get(dependent) ?? 0) - 1);
      if (inDegree.get(dependent) === 0) queue.push(dependent);
    }
  }

  if (processed < graph.nodes.length) {
    throw new Error('Circular dependency detected in repo graph');
  }
  return levels;
}

export function autoSuggest(repos: RepoEntry[], depEdges: DepEdge[]): Level[] {
  const graph = buildDepGraph(repos, depEdges);
  const levelMap = assignLevels(graph);

  const maxLevel = Math.max(0, ...levelMap.values());
  const levels: Level[] = [];
  for (let i = 0; i <= maxLevel; i++) {
    const reposAtLevel = graph.nodes.filter(n => levelMap.get(n) === i);
    const stacks: Stack[] = reposAtLevel.map(r => ({ repos: [r] }));
    levels.push({ id: `L${i}`, stacks, resume: i > 0, timeout: 30 });
  }
  return levels;
}

export function parseMavenDeps(pomXml: string, repoName: string, knownRepos: Set<string>): DepEdge[] {
  const edges: DepEdge[] = [];
  const depRegex = /<dependency>\s*<groupId>([^<]+)<\/groupId>\s*<artifactId>([^<]+)<\/artifactId>/g;
  let match;
  while ((match = depRegex.exec(pomXml)) !== null) {
    const artifactId = match[2];
    if (knownRepos.has(artifactId) && artifactId !== repoName) {
      edges.push({ from: repoName, to: artifactId });
    }
  }
  const parentRegex = /<parent>\s*<groupId>([^<]+)<\/groupId>\s*<artifactId>([^<]+)<\/artifactId>/;
  const parentMatch = parentRegex.exec(pomXml);
  if (parentMatch) {
    const parentArtifact = parentMatch[2];
    if (knownRepos.has(parentArtifact) && parentArtifact !== repoName) {
      edges.push({ from: repoName, to: parentArtifact });
    }
  }
  return edges;
}

export function parseNpmDeps(packageJson: string, repoName: string, knownRepos: Set<string>): DepEdge[] {
  const edges: DepEdge[] = [];
  const pkg = JSON.parse(packageJson);
  const allDeps = { ...(pkg.dependencies ?? {}), ...(pkg.devDependencies ?? {}) };
  for (const depName of Object.keys(allDeps)) {
    const shortName = depName.replace(/^@[^/]+\//, '');
    if (knownRepos.has(shortName) && shortName !== repoName) {
      edges.push({ from: repoName, to: shortName });
    }
  }
  return edges;
}
