import { openDB, type IDBPDatabase } from 'idb';
import type { Workspace, Topology, BackendRef } from './types.js';
import { createWorkspace } from './types.js';
import { migrateWorkspace, detectStaleDeployments } from './migration.js';

const STORE_NAME = 'workspace';
const DB_VERSION = 2;
const DEFAULT_KEY = 'current';

export class WorkspaceStore {
  private dbName: string;
  private dbPromise: Promise<IDBPDatabase> | null = null;

  constructor(dbName = 'overunity-console') {
    this.dbName = dbName;
  }

  private getDb(): Promise<IDBPDatabase> {
    if (!this.dbPromise) {
      this.dbPromise = openDB(this.dbName, DB_VERSION, {
        upgrade(db) {
          if (!db.objectStoreNames.contains(STORE_NAME)) {
            db.createObjectStore(STORE_NAME);
          }
        },
      });
    }
    return this.dbPromise;
  }

  async load(): Promise<Workspace> {
    const db = await this.getDb();
    let ws = await db.get(STORE_NAME, DEFAULT_KEY);
    if (ws) {
      ws = migrateWorkspace(ws);
      detectStaleDeployments(ws as Workspace);
      await db.put(STORE_NAME, ws, DEFAULT_KEY);
      return ws as Workspace;
    }
    const defaultWs = createWorkspace('Default');
    await db.put(STORE_NAME, defaultWs, DEFAULT_KEY);
    return defaultWs;
  }

  getInfraReferences(ws: Workspace, infraId: string): BackendRef[] {
    const refs: BackendRef[] = [];
    for (const t of ws.topologies) {
      for (const ref of t.backendRefs) {
        if (ref.infraId === infraId) refs.push(ref);
      }
    }
    return refs;
  }

  async save(ws: Workspace): Promise<void> {
    const db = await this.getDb();
    await db.put(STORE_NAME, ws, DEFAULT_KEY);
  }

  async addTopology(t: Topology): Promise<void> {
    const ws = await this.load();
    ws.topologies.push(t);
    await this.save(ws);
  }

  async removeTopology(id: string): Promise<void> {
    const ws = await this.load();
    ws.topologies = ws.topologies.filter(t => t.id !== id);
    await this.save(ws);
  }

  async exportJson(): Promise<string> {
    const ws = await this.load();
    return JSON.stringify(ws, null, 2);
  }

  async importJson(json: string): Promise<Workspace> {
    const ws = JSON.parse(json) as Workspace;
    await this.save(ws);
    return ws;
  }
}
