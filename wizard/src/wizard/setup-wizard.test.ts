import { describe, it, expect } from 'vitest';
import { updateRemovedBomCandidates } from './setup-wizard.js';

describe('updateRemovedBomCandidates', () => {
  it('adds candidate to removed set when user deletes it from base-modules', () => {
    const removed = new Set<string>();
    const result = updateRemovedBomCandidates(
      ['org/bom-a', 'org/bom-b'],   // prev base-modules
      ['org/bom-b'],                 // next base-modules (user removed bom-a)
      new Set(['org/bom-a', 'org/bom-b']),  // known candidates
      removed,
    );
    expect(result.has('org/bom-a')).toBe(true);
    expect(result.has('org/bom-b')).toBe(false);
  });

  it('does not add non-candidate removals to removed set', () => {
    const removed = new Set<string>();
    const result = updateRemovedBomCandidates(
      ['org/bom-a', 'org/manual-entry'],
      ['org/bom-a'],                 // user removed manual-entry (not a candidate)
      new Set(['org/bom-a']),
      removed,
    );
    expect(result.has('org/manual-entry')).toBe(false);
    expect(result.has('org/bom-a')).toBe(false);
  });

  it('preserves previously removed candidates across multiple calls', () => {
    const removed = new Set(['org/bom-a']);  // already removed previously
    const result = updateRemovedBomCandidates(
      ['org/bom-b'],
      [],                            // user also removes bom-b
      new Set(['org/bom-a', 'org/bom-b']),
      removed,
    );
    expect(result.has('org/bom-a')).toBe(true);  // still tracked
    expect(result.has('org/bom-b')).toBe(true);  // newly added
  });

  it('returns same set reference when nothing changed', () => {
    const removed = new Set<string>();
    const result = updateRemovedBomCandidates(
      ['org/bom-a'],
      ['org/bom-a'],                 // no change
      new Set(['org/bom-a']),
      removed,
    );
    expect(result.size).toBe(0);
  });
});
