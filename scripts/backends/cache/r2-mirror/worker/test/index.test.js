import { describe, it, expect, vi, beforeEach } from 'vitest';
import worker from '../src/index.js';

function mockEnv(stored = {}) {
  return {
    BUCKET: {
      get: vi.fn(async (key) => stored[key] || null),
      put: vi.fn(async () => {}),
    },
  };
}

function request(path, method = 'GET') {
  return new Request(`https://mirror.example.com/${path}`, { method });
}

describe('maven cache mirror', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('returns cached artifact on R2 hit', async () => {
    const body = new Uint8Array([1, 2, 3]);
    const env = mockEnv({
      'org/apache/maven/surefire/3.5.6/surefire-3.5.6.jar': {
        body, httpEtag: '"abc"',
      },
    });
    const res = await worker.fetch(
      request('org/apache/maven/surefire/3.5.6/surefire-3.5.6.jar'), env
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toContain('immutable');
    expect(env.BUCKET.put).not.toHaveBeenCalled();
  });

  it('fetches from Central on R2 miss and stores result', async () => {
    const env = mockEnv();
    globalThis.fetch = vi.fn(async () =>
      new Response('jar-bytes', { status: 200 })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0/foo-1.0.jar'), env
    );
    expect(res.status).toBe(200);
    expect(env.BUCKET.put).toHaveBeenCalledWith(
      'org/example/foo/1.0/foo-1.0.jar',
      expect.anything(),
      expect.anything()
    );
  });

  it('passes through SNAPSHOT requests without caching', async () => {
    const env = mockEnv();
    globalThis.fetch = vi.fn(async () =>
      new Response('snapshot-bytes', { status: 200 })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0-SNAPSHOT/foo-1.0-SNAPSHOT.jar'), env
    );
    expect(res.status).toBe(200);
    expect(env.BUCKET.get).not.toHaveBeenCalled();
    expect(env.BUCKET.put).not.toHaveBeenCalled();
  });

  it('does not cache non-200 responses from Central', async () => {
    const env = mockEnv();
    globalThis.fetch = vi.fn(async () =>
      new Response('Not Found', { status: 404 })
    );
    const res = await worker.fetch(
      request('org/example/missing/1.0/missing-1.0.jar'), env
    );
    expect(res.status).toBe(404);
    expect(env.BUCKET.put).not.toHaveBeenCalled();
  });

  it('returns short cache-control for maven-metadata.xml', async () => {
    const env = mockEnv({
      'org/example/foo/maven-metadata.xml': {
        body: '<metadata/>', httpEtag: '"meta"',
      },
    });
    const res = await worker.fetch(
      request('org/example/foo/maven-metadata.xml'), env
    );
    expect(res.headers.get('cache-control')).toBe('public, max-age=300');
  });

  it('returns 405 for non-GET methods', async () => {
    const env = mockEnv();
    const res = await worker.fetch(request('some/path', 'PUT'), env);
    expect(res.status).toBe(405);
  });

  it('handles OPTIONS for CORS', async () => {
    const env = mockEnv();
    const res = await worker.fetch(request('some/path', 'OPTIONS'), env);
    expect(res.status).toBe(200);
    expect(res.headers.get('access-control-allow-origin')).toBe('*');
  });
});
