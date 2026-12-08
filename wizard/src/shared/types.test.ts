import { describe, it, expect } from 'vitest';
import {
  createTopology, createLevel, createRepoEntry, createStack,
  addAppearance, type Topology, type RepoEntry
} from './types.js';

describe('types', () => {
  it('creates a topology with defaults', () => {
    const t = createTopology({ name: 'casehub-all', org: 'casehubio' });
    expect(t.id).toBeTruthy();
    expect(t.name).toBe('casehub-all');
    expect(t.org).toBe('casehubio');
    expect(t.repos).toEqual([]);
    expect(t.levels).toEqual([]);
  });

  it('creates a repo entry with single level appearance', () => {
    const r = createRepoEntry({ name: 'engine', provider: 'maven' });
    expect(r.appearances).toHaveLength(1);
    expect(r.appearances[0].levelId).toBe('');
  });

  it('adds an appearance for a splice', () => {
    const r = createRepoEntry({ name: 'qhorus', provider: 'maven' });
    const spliced = addAppearance(r, { levelId: 'L2', extraArgs: '-pl api -am' });
    expect(spliced.appearances).toHaveLength(2);
    expect(spliced.appearances[1].extraArgs).toBe('-pl api -am');
  });

  it('creates a stack with test slices', () => {
    const s = createStack({
      repos: ['engine'],
      testSlices: { mode: 'auto', count: 3 },
    });
    expect(s.testSlices?.mode).toBe('auto');
    expect(s.testSlices?.count).toBe(3);
  });

  it('creates a level with resume and timeout', () => {
    const l = createLevel({ id: 'L3', resume: true, timeout: 45 });
    expect(l.resume).toBe(true);
    expect(l.timeout).toBe(45);
  });
});
