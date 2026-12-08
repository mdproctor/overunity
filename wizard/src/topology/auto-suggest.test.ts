import { describe, it, expect } from 'vitest';
import {
  buildDepGraph, assignLevels, autoSuggest,
  parseMavenDeps, parseNpmDeps, type DepEdge
} from './auto-suggest.js';
import { createRepoEntry } from '../shared/types.js';

describe('auto-suggest', () => {
  it('assigns independent repos to L0', () => {
    const repos = [
      createRepoEntry({ name: 'a', provider: 'maven' }),
      createRepoEntry({ name: 'b', provider: 'maven' }),
    ];
    const levels = autoSuggest(repos, []);
    expect(levels).toHaveLength(1);
    expect(levels[0].id).toBe('L0');
    expect(levels[0].stacks).toHaveLength(2);
  });

  it('assigns linear chain to sequential levels', () => {
    const repos = ['a', 'b', 'c'].map(n => createRepoEntry({ name: n, provider: 'maven' }));
    const edges: DepEdge[] = [
      { from: 'b', to: 'a' },
      { from: 'c', to: 'b' },
    ];
    const levels = autoSuggest(repos, edges);
    expect(levels).toHaveLength(3);
    expect(levels[0].stacks[0].repos).toEqual(['a']);
    expect(levels[1].stacks[0].repos).toEqual(['b']);
    expect(levels[2].stacks[0].repos).toEqual(['c']);
  });

  it('handles diamond dependencies', () => {
    const repos = ['a', 'b', 'c', 'd'].map(n => createRepoEntry({ name: n, provider: 'maven' }));
    const edges: DepEdge[] = [
      { from: 'b', to: 'a' },
      { from: 'c', to: 'a' },
      { from: 'd', to: 'b' },
      { from: 'd', to: 'c' },
    ];
    const levels = autoSuggest(repos, edges);
    expect(levels).toHaveLength(3);
    expect(levels[0].stacks[0].repos).toEqual(['a']);
    expect(levels[1].stacks).toHaveLength(2);
    expect(levels[2].stacks[0].repos).toEqual(['d']);
  });

  it('detects circular dependencies', () => {
    const repos = ['a', 'b'].map(n => createRepoEntry({ name: n, provider: 'maven' }));
    const edges: DepEdge[] = [
      { from: 'a', to: 'b' },
      { from: 'b', to: 'a' },
    ];
    expect(() => autoSuggest(repos, edges)).toThrow(/circular/i);
  });

  it('parses Maven POM dependencies', () => {
    const pom = `<project>
      <artifactId>engine</artifactId>
      <groupId>io.casehub</groupId>
      <dependencies>
        <dependency>
          <groupId>io.casehub</groupId>
          <artifactId>platform</artifactId>
        </dependency>
        <dependency>
          <groupId>org.apache</groupId>
          <artifactId>commons-lang3</artifactId>
        </dependency>
      </dependencies>
    </project>`;
    const known = new Set(['platform', 'engine', 'work']);
    const edges = parseMavenDeps(pom, 'engine', known);
    expect(edges).toHaveLength(1);
    expect(edges[0]).toEqual({ from: 'engine', to: 'platform' });
  });

  it('parses npm package.json dependencies', () => {
    const pkg = JSON.stringify({
      name: '@myorg/app',
      dependencies: { '@myorg/core': '^1.0.0', 'lodash': '^4.0.0' },
    });
    const known = new Set(['core', 'app', 'shared']);
    const edges = parseNpmDeps(pkg, 'app', known);
    expect(edges).toHaveLength(1);
    expect(edges[0]).toEqual({ from: 'app', to: 'core' });
  });
});
