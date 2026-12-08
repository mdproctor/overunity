import { describe, it, expect } from 'vitest';
import { parseRoute } from './app-shell.js';

describe('routing', () => {
  it('parses topology route', () => {
    const r = parseRoute('#/topology/abc123');
    expect(r).toEqual({ view: 'topology', id: 'abc123' });
  });

  it('parses topology review route', () => {
    const r = parseRoute('#/topology/abc123/review');
    expect(r).toEqual({ view: 'topology-review', id: 'abc123' });
  });

  it('parses topology config route', () => {
    const r = parseRoute('#/topology/abc123/config');
    expect(r).toEqual({ view: 'topology-config', id: 'abc123' });
  });

  it('parses wizard route', () => {
    const r = parseRoute('#/wizard');
    expect(r).toEqual({ view: 'wizard' });
  });

  it('defaults to home for empty hash', () => {
    const r = parseRoute('');
    expect(r).toEqual({ view: 'home' });
  });

  it('defaults to home for unknown route', () => {
    const r = parseRoute('#/unknown/path');
    expect(r).toEqual({ view: 'home' });
  });
});
