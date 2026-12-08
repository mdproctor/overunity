import { describe, it, expect, beforeEach } from 'vitest';
import { WorkspaceStore } from './state.js';
import { createTopology, createWorkspace } from './types.js';
import 'fake-indexeddb/auto';

describe('WorkspaceStore', () => {
  let store: WorkspaceStore;

  beforeEach(() => {
    store = new WorkspaceStore('test-db-' + Math.random());
  });

  it('creates a default workspace on first load', async () => {
    const ws = await store.load();
    expect(ws.name).toBe('Default');
    expect(ws.topologies).toEqual([]);
  });

  it('saves and loads a workspace', async () => {
    const ws = createWorkspace('My Workspace');
    ws.topologies.push(createTopology({ name: 'test', org: 'myorg' }));
    await store.save(ws);
    const loaded = await store.load();
    expect(loaded.name).toBe('My Workspace');
    expect(loaded.topologies).toHaveLength(1);
    expect(loaded.topologies[0].name).toBe('test');
  });

  it('adds a topology', async () => {
    await store.load();
    const t = createTopology({ name: 'new', org: 'org' });
    await store.addTopology(t);
    const ws = await store.load();
    expect(ws.topologies).toHaveLength(1);
  });

  it('removes a topology', async () => {
    await store.load();
    const t = createTopology({ name: 'removeme', org: 'org' });
    await store.addTopology(t);
    await store.removeTopology(t.id);
    const ws = await store.load();
    expect(ws.topologies).toHaveLength(0);
  });

  it('exports and imports JSON', async () => {
    const ws = createWorkspace('Export Test');
    ws.topologies.push(createTopology({ name: 'exported', org: 'myorg' }));
    await store.save(ws);
    const json = await store.exportJson();
    const parsed = JSON.parse(json);
    expect(parsed.name).toBe('Export Test');

    const imported = await store.importJson(json);
    expect(imported.topologies[0].name).toBe('exported');
  });
});
