import { v4 as uuid } from 'uuid';
import type { Workspace, InfraConfig, BackendCategory } from './types.js';

const DISCRIMINATOR_KEYS: Record<string, string> = {
  dashboard: 'backend',
  publish: 'target',
  events: 'backend',
  storage: 'backend',
  counter: 'backend',
};

function camelToKebab(key: string): string {
  return key.replace(/([a-z])([A-Z])/g, '$1-$2').toLowerCase();
}

export function migrateWorkspace(old: any): Workspace {
  const ws = { ...old };
  if (!ws.infrastructure) ws.infrastructure = [];

  for (const topology of ws.topologies) {
    const newBuildConfig: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(topology.buildConfig)) {
      newBuildConfig[camelToKebab(key)] = value;
    }
    topology.buildConfig = newBuildConfig;

    for (let i = 0; i < topology.backendRefs.length; i++) {
      const ref = topology.backendRefs[i];
      if (ref.infraId && !ref.config) continue;

      const discKey = DISCRIMINATOR_KEYS[ref.type] || 'backend';
      const implementation = ref.config?.[discKey] || 'none';

      const config: Record<string, unknown> = {};
      if (ref.config) {
        for (const [key, value] of Object.entries(ref.config)) {
          if (key === discKey) continue;
          config[camelToKebab(key)] = value;
        }
      }

      const infraId = uuid();
      const infra: InfraConfig = {
        id: infraId,
        type: ref.type as BackendCategory,
        implementation,
        name: `${ref.type}: ${implementation}`,
        config: implementation === 'none' ? {} : config,
        status: 'configured',
      };
      ws.infrastructure.push(infra);
      topology.backendRefs[i] = { type: ref.type, infraId };
    }
  }
  return ws;
}

export function detectStaleDeployments(ws: Workspace): void {
  for (const infra of ws.infrastructure) {
    if (infra.status === 'deploying' && infra.deployState) {
      for (const step of infra.deployState.steps) {
        if (step.status === 'running') {
          step.status = 'error';
          step.error = 'Deployment was interrupted';
        }
      }
      infra.status = 'error';
      infra.deployState.lastError = 'Deployment was interrupted — click Retry to resume';
    }
  }
}
