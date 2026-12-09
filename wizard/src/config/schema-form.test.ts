import { describe, it, expect, vi } from 'vitest';
import { renderSchemaFields, selectOneOfVariant } from './schema-form.js';

describe('schema-form', () => {
  describe('selectOneOfVariant', () => {
    const schema = {
      properties: {
        backend: { type: 'string', enum: ['cloudflare', 'none'], title: 'Backend' },
      },
      oneOf: [
        {
          properties: {
            backend: { const: 'cloudflare' },
            url: { type: 'string', format: 'uri', title: 'Dashboard URL' },
            'token-secret': { type: 'string', title: 'Token Secret' },
          },
          required: ['url', 'token-secret'],
        },
        {
          properties: {
            backend: { const: 'none' },
          },
        },
      ],
    };

    it('selects variant matching discriminator value', () => {
      const variant = selectOneOfVariant(schema, 'backend', 'cloudflare');
      expect(variant).toBeDefined();
      expect(variant?.properties?.url).toBeDefined();
      expect(variant?.properties?.['token-secret']).toBeDefined();
    });

    it('returns none variant for none', () => {
      const variant = selectOneOfVariant(schema, 'backend', 'none');
      expect(variant).toBeDefined();
      expect(Object.keys(variant?.properties ?? {})).toEqual(['backend']);
    });

    it('returns undefined for unknown discriminator', () => {
      const variant = selectOneOfVariant(schema, 'backend', 'unknown');
      expect(variant).toBeUndefined();
    });
  });

  describe('renderSchemaFields', () => {
    it('returns field descriptors for string properties', () => {
      const schema = {
        properties: {
          url: { type: 'string', format: 'uri', title: 'Dashboard URL' },
          name: { type: 'string', title: 'Name' },
        },
        required: ['url'],
      };
      const fields = renderSchemaFields(schema, {});
      expect(fields).toHaveLength(2);
      expect(fields[0]).toEqual({
        key: 'url', type: 'string', format: 'uri',
        title: 'Dashboard URL', required: true, value: undefined,
        enumValues: undefined, defaultValue: undefined,
        itemType: undefined,
      });
      expect(fields[1].required).toBe(false);
    });

    it('returns field descriptors for integer with default', () => {
      const schema = {
        properties: {
          debounce: {
            type: 'integer', title: 'Debounce (seconds)', default: 3,
          },
        },
      };
      const fields = renderSchemaFields(schema, {});
      expect(fields[0].type).toBe('integer');
      expect(fields[0].defaultValue).toBe(3);
    });

    it('returns field descriptors for boolean', () => {
      const schema = {
        properties: {
          enabled: { type: 'boolean', title: 'Enabled', default: false },
        },
      };
      const fields = renderSchemaFields(schema, { enabled: true });
      expect(fields[0].type).toBe('boolean');
      expect(fields[0].value).toBe(true);
    });

    it('returns field descriptors for array of strings', () => {
      const schema = {
        properties: {
          modules: {
            type: 'array', items: { type: 'string' },
            title: 'Base Modules',
          },
        },
      };
      const fields = renderSchemaFields(schema, { modules: ['a', 'b'] });
      expect(fields[0].type).toBe('array');
      expect(fields[0].itemType).toBe('string');
      expect(fields[0].value).toEqual(['a', 'b']);
    });

    it('skips discriminator properties', () => {
      const schema = {
        properties: {
          backend: { const: 'cloudflare' },
          url: { type: 'string', title: 'URL' },
        },
      };
      const fields = renderSchemaFields(schema, {});
      expect(fields).toHaveLength(1);
      expect(fields[0].key).toBe('url');
    });

    it('returns enum field for string with enum', () => {
      const schema = {
        properties: {
          provider: { type: 'string', enum: ['maven', 'npm'], title: 'Provider' },
        },
      };
      const fields = renderSchemaFields(schema, { provider: 'npm' });
      expect(fields[0].enumValues).toEqual(['maven', 'npm']);
      expect(fields[0].value).toBe('npm');
    });

    it('populates values from config', () => {
      const schema = {
        properties: {
          url: { type: 'string', title: 'URL' },
        },
      };
      const fields = renderSchemaFields(schema, { url: 'https://example.com' });
      expect(fields[0].value).toBe('https://example.com');
    });
  });
});
