import { readFileSync, readdirSync, existsSync } from 'fs';
import { join } from 'path';
import type { BackendCategory } from '../shared/types.js';

export interface JSONSchema {
  properties?: Record<string, any>;
  required?: string[];
  oneOf?: any[];
  [key: string]: any;
}

interface ImplSchema {
  name: string;
  schema: JSONSchema;
}

interface BackendImplInfo {
  name: string;
  hasDeploy: boolean;
  deployModule?: string;
  hasWorker: boolean;
}

interface BackendCategoryResult {
  composedSchema: JSONSchema;
  implementations: BackendImplInfo[];
}

interface ProviderImplInfo {
  name: string;
}

interface ScanResult {
  backends: Record<string, BackendCategoryResult>;
  providers: {
    composedSchema: JSONSchema;
    baseSchema: JSONSchema;
    implementations: ProviderImplInfo[];
  };
}

const DISCRIMINATOR_KEYS: Record<string, string> = {
  dashboard: 'backend',
  publish: 'target',
  events: 'backend',
  storage: 'backend',
  counter: 'backend',
};

const BACKEND_CATEGORIES = ['dashboard', 'publish', 'events', 'storage', 'counter'];

export function composeBackendSchema(
  category: string,
  discriminatorKey: string,
  implementations: ImplSchema[],
): JSONSchema {
  return {
    properties: {
      [discriminatorKey]: {
        type: 'string',
        enum: implementations.map(i => i.name),
        title: `${category.charAt(0).toUpperCase() + category.slice(1)} Backend`,
      },
    },
    oneOf: implementations.map(impl => {
      const variant: any = {
        properties: {
          [discriminatorKey]: { const: impl.name },
          ...impl.schema.properties,
        },
      };
      if (impl.schema.required?.length) {
        variant.required = impl.schema.required;
      }
      return variant;
    }),
  };
}

export function composeProviderSchema(providers: ImplSchema[]): JSONSchema {
  return {
    properties: {
      provider: {
        type: 'string',
        enum: providers.map(p => p.name),
        title: 'Build Provider',
      },
    },
    oneOf: providers.map(p => ({
      properties: {
        provider: { const: p.name },
        ...p.schema.properties,
      },
      ...(p.schema.required?.length ? { required: p.schema.required } : {}),
    })),
  };
}

function readSchema(dir: string): JSONSchema {
  const file = join(dir, 'config-schema.json');
  if (!existsSync(file)) return { properties: {} };
  return JSON.parse(readFileSync(file, 'utf-8'));
}

export function scanExtensions(scriptsRoot: string, baseBuildSchemaPath?: string): ScanResult {
  const backends: Record<string, BackendCategoryResult> = {};
  const backendsDir = join(scriptsRoot, 'backends');

  for (const categoryName of BACKEND_CATEGORIES) {
    const categoryDir = join(backendsDir, categoryName);
    if (!existsSync(categoryDir)) continue;

    const impls: ImplSchema[] = [];
    const implInfos: BackendImplInfo[] = [];

    for (const entry of readdirSync(categoryDir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      const implDir = join(categoryDir, entry.name);
      if (!existsSync(join(implDir, 'backend.sh'))) continue;

      impls.push({ name: entry.name, schema: readSchema(implDir) });
      const hasDeploy = existsSync(join(implDir, 'deploy.ts'));
      const hasWorker = existsSync(join(implDir, 'worker'));
      implInfos.push({
        name: entry.name,
        hasDeploy,
        deployModule: hasDeploy ? `backends/${categoryName}/${entry.name}/deploy` : undefined,
        hasWorker,
      });
    }

    const discKey = DISCRIMINATOR_KEYS[categoryName] || 'backend';
    backends[categoryName] = {
      composedSchema: composeBackendSchema(categoryName, discKey, impls),
      implementations: implInfos,
    };
  }

  const providersDir = join(scriptsRoot, 'providers');
  const provImpls: ImplSchema[] = [];
  const provInfos: ProviderImplInfo[] = [];

  if (existsSync(providersDir)) {
    for (const entry of readdirSync(providersDir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      const provDir = join(providersDir, entry.name);
      if (!existsSync(join(provDir, 'provider.sh'))) continue;

      provImpls.push({ name: entry.name, schema: readSchema(provDir) });
      provInfos.push({ name: entry.name });
    }
  }

  let baseSchema: JSONSchema = { properties: {} };
  if (baseBuildSchemaPath && existsSync(baseBuildSchemaPath)) {
    baseSchema = JSON.parse(readFileSync(baseBuildSchemaPath, 'utf-8'));
  }

  return {
    backends,
    providers: {
      composedSchema: composeProviderSchema(provImpls),
      baseSchema,
      implementations: provInfos,
    },
  };
}
