import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, existsSync } from 'fs';
import { join, resolve } from 'path';

const SCRIPTS_ROOT = resolve(__dirname, '../../../scripts');

function findSchemaFiles(dir: string): string[] {
  const results: string[] = [];
  if (!existsSync(dir)) return results;
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) results.push(...findSchemaFiles(full));
    else if (entry.name === 'config-schema.json') results.push(full);
  }
  return results;
}

describe('config-schema.json files', () => {
  const schemaFiles = findSchemaFiles(SCRIPTS_ROOT);

  it('finds at least 20 schema files', () => {
    expect(schemaFiles.length).toBeGreaterThanOrEqual(20);
  });

  it.each(schemaFiles)('%s is valid JSON with properties key', (file) => {
    const content = JSON.parse(readFileSync(file, 'utf-8'));
    expect(content).toHaveProperty('properties');
    expect(typeof content.properties).toBe('object');
  });

  it('cloudflare dashboard schema has required url and token-secret', () => {
    const file = join(SCRIPTS_ROOT, 'backends/dashboard/cloudflare/config-schema.json');
    const schema = JSON.parse(readFileSync(file, 'utf-8'));
    expect(schema.required).toContain('url');
    expect(schema.required).toContain('token-secret');
    expect(schema.properties.debounce.default).toBe(3);
    expect(schema.properties.debounce.title).toContain('seconds');
  });

  it('maven provider schema has java-version and mirror fields', () => {
    const file = join(SCRIPTS_ROOT, 'providers/maven/config-schema.json');
    const schema = JSON.parse(readFileSync(file, 'utf-8'));
    expect(schema.properties).toHaveProperty('java-version');
    expect(schema.properties).toHaveProperty('maven-mirror');
    expect(schema.properties).toHaveProperty('mirror-seed');
    expect(schema.properties).toHaveProperty('mirror-prime');
  });

  it('npm provider schema has node-version', () => {
    const file = join(SCRIPTS_ROOT, 'providers/npm/config-schema.json');
    const schema = JSON.parse(readFileSync(file, 'utf-8'));
    expect(schema.properties).toHaveProperty('node-version');
  });

  it('gradle provider schema has java-version', () => {
    const file = join(SCRIPTS_ROOT, 'providers/gradle/config-schema.json');
    const schema = JSON.parse(readFileSync(file, 'utf-8'));
    expect(schema.properties).toHaveProperty('java-version');
  });

  it('webhook events schema has subscribers array with secret-name', () => {
    const file = join(SCRIPTS_ROOT, 'backends/events/webhook/config-schema.json');
    const schema = JSON.parse(readFileSync(file, 'utf-8'));
    expect(schema.properties.subscribers.type).toBe('array');
    expect(schema.properties.subscribers.items.properties).toHaveProperty('name');
    expect(schema.properties.subscribers.items.properties).toHaveProperty('url');
    expect(schema.properties.subscribers.items.properties).toHaveProperty('filter');
    expect(schema.properties.subscribers.items.properties).toHaveProperty('secret-name');
    expect(schema.properties.subscribers.items.required).toEqual(['name', 'url', 'filter']);
  });

  it('turso storage schema has url and token-secret', () => {
    const file = join(SCRIPTS_ROOT, 'backends/storage/turso/config-schema.json');
    const schema = JSON.parse(readFileSync(file, 'utf-8'));
    expect(schema.required).toContain('url');
    expect(schema.required).toContain('token-secret');
  });

  it('none backends have empty properties', () => {
    const noneDirs = [
      'backends/dashboard/none',
      'backends/publish/none',
      'backends/events/none',
      'backends/storage/none',
      'backends/counter/none',
    ];
    for (const dir of noneDirs) {
      const file = join(SCRIPTS_ROOT, dir, 'config-schema.json');
      const schema = JSON.parse(readFileSync(file, 'utf-8'));
      expect(Object.keys(schema.properties)).toHaveLength(0);
    }
  });

  it('no schema uses camelCase field names', () => {
    for (const file of schemaFiles) {
      const schema = JSON.parse(readFileSync(file, 'utf-8'));
      for (const key of Object.keys(schema.properties || {})) {
        expect(key).not.toMatch(/[A-Z]/);
      }
    }
  });
});
