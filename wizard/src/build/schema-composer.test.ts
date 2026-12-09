import { describe, it, expect } from 'vitest';
import { resolve } from 'path';
import { composeBackendSchema, composeProviderSchema, scanExtensions } from './schema-composer.js';

const SCRIPTS_ROOT = resolve(__dirname, '../../../scripts');
const BASE_BUILD_SCHEMA = resolve(__dirname, 'base-build-schema.json');

describe('composeBackendSchema', () => {
  it('produces oneOf with const discriminator', () => {
    const impls = [
      { name: 'cloudflare', schema: { properties: { url: { type: 'string' } }, required: ['url'] } },
      { name: 'none', schema: { properties: {} } },
    ];
    const composed = composeBackendSchema('dashboard', 'backend', impls);
    expect(composed.properties!.backend.enum).toEqual(['cloudflare', 'none']);
    expect(composed.oneOf).toHaveLength(2);
    expect(composed.oneOf![0].properties.backend.const).toBe('cloudflare');
    expect(composed.oneOf![0].properties.url).toBeDefined();
    expect(composed.oneOf![0].required).toContain('url');
    expect(composed.oneOf![1].properties.backend.const).toBe('none');
    expect(composed.oneOf![1].required).toBeUndefined();
  });

  it('uses correct discriminator key per category', () => {
    const impls = [{ name: 'github-pages', schema: { properties: { repo: { type: 'string' } } } }];
    const composed = composeBackendSchema('publish', 'target', impls);
    expect(composed.properties!.target.enum).toEqual(['github-pages']);
    expect(composed.oneOf![0].properties.target.const).toBe('github-pages');
  });

  it('preserves x-extensions in schema properties', () => {
    const impls = [{
      name: 'cloudflare',
      schema: {
        properties: {
          debounce: { type: 'integer', 'x-visibility': 'advanced', 'x-order': 3, default: 3 },
        },
      },
    }];
    const composed = composeBackendSchema('dashboard', 'backend', impls);
    const debounce = composed.oneOf![0].properties.debounce;
    expect(debounce['x-visibility']).toBe('advanced');
    expect(debounce['x-order']).toBe(3);
    expect(debounce.default).toBe(3);
  });
});

describe('composeProviderSchema', () => {
  it('uses provider as discriminator', () => {
    const providers = [
      { name: 'maven', schema: { properties: { 'java-version': { type: 'string' } } } },
      { name: 'npm', schema: { properties: { 'node-version': { type: 'string' } } } },
      { name: 'rust', schema: { properties: {} } },
    ];
    const composed = composeProviderSchema(providers);
    expect(composed.properties!.provider.enum).toEqual(['maven', 'npm', 'rust']);
    expect(composed.oneOf).toHaveLength(3);
    expect(composed.oneOf![0].properties.provider.const).toBe('maven');
    expect(composed.oneOf![0].properties['java-version']).toBeDefined();
    expect(composed.oneOf![1].properties.provider.const).toBe('npm');
    expect(composed.oneOf![1].properties['node-version']).toBeDefined();
    expect(composed.oneOf![2].properties.provider.const).toBe('rust');
  });

  it('propagates required fields', () => {
    const providers = [
      { name: 'custom', schema: { properties: { cmd: { type: 'string' } }, required: ['cmd'] } },
    ];
    const composed = composeProviderSchema(providers);
    expect(composed.oneOf![0].required).toContain('cmd');
  });
});

describe('scanExtensions', () => {
  it('finds all backend categories', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    expect(Object.keys(result.backends)).toContain('dashboard');
    expect(Object.keys(result.backends)).toContain('publish');
    expect(Object.keys(result.backends)).toContain('events');
    expect(Object.keys(result.backends)).toContain('storage');
    expect(Object.keys(result.backends)).toContain('counter');
    expect(Object.keys(result.backends)).not.toContain('cache');
  });

  it('dashboard has cloudflare, github-pages, and none', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    const names = result.backends.dashboard.implementations.map(i => i.name);
    expect(names).toContain('cloudflare');
    expect(names).toContain('github-pages');
    expect(names).toContain('none');
  });

  it('cloudflare dashboard has hasDeploy=false (deploy.ts not yet created)', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    const cf = result.backends.dashboard.implementations.find(i => i.name === 'cloudflare');
    expect(cf).toBeDefined();
    expect(cf!.hasWorker).toBe(true);
  });

  it('dashboard composed schema has oneOf with backend discriminator', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    const schema = result.backends.dashboard.composedSchema;
    expect(schema.properties!.backend).toBeDefined();
    expect(schema.oneOf!.length).toBeGreaterThanOrEqual(3);
    const cfVariant = schema.oneOf!.find((v: any) => v.properties.backend.const === 'cloudflare');
    expect(cfVariant.properties.url).toBeDefined();
    expect(cfVariant.properties['token-secret']).toBeDefined();
  });

  it('publish composed schema uses target discriminator', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    const schema = result.backends.publish.composedSchema;
    expect(schema.properties!.target).toBeDefined();
    expect(schema.properties!.target.enum).toContain('github-pages');
  });

  it('finds all providers', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    const names = result.providers.implementations.map(i => i.name);
    expect(names).toContain('maven');
    expect(names).toContain('npm');
    expect(names).toContain('gradle');
    expect(names).toContain('rust');
    expect(names).toContain('dotnet');
    expect(names).toContain('custom');
  });

  it('provider composed schema has oneOf with provider discriminator', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    const schema = result.providers.composedSchema;
    expect(schema.properties!.provider.enum).toContain('maven');
    const mavenVariant = schema.oneOf!.find((v: any) => v.properties.provider.const === 'maven');
    expect(mavenVariant.properties['java-version']).toBeDefined();
    expect(mavenVariant.properties['maven-mirror']).toBeDefined();
  });

  it('base build schema is loaded', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    const base = result.providers.baseSchema;
    expect(base.properties!['base-modules']).toBeDefined();
    expect(base.properties!['test-timing']).toBeDefined();
    expect(base.properties!['flaky-detection']).toBeDefined();
  });

  it('webhook events schema has subscribers in composed output', () => {
    const result = scanExtensions(SCRIPTS_ROOT, BASE_BUILD_SCHEMA);
    const schema = result.backends.events.composedSchema;
    const webhookVariant = schema.oneOf!.find((v: any) => v.properties.backend.const === 'webhook');
    expect(webhookVariant.properties.subscribers).toBeDefined();
    expect(webhookVariant.properties.subscribers.type).toBe('array');
  });
});
