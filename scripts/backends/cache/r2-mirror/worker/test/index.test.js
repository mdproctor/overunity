import { describe, it, expect, vi, beforeEach } from 'vitest';
import worker from '../src/index.js';

function mockR2Env(stored = {}) {
  return {
    MAVEN_CACHE: {
      get: vi.fn(async (key) => stored[key] || null),
      put: vi.fn(async () => {}),
    },
  };
}

function mockEdgeEnv() {
  return {};
}

function request(path, method = 'GET') {
  return new Request(`https://mirror.example.com/${path}`, { method });
}

function mockCtx() {
  return { waitUntil: vi.fn() };
}

describe('health endpoint', () => {
  it('returns edge storage type when no R2 binding', async () => {
    const res = await worker.fetch(request('health'), mockEdgeEnv(), mockCtx());
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.status).toBe('ok');
    expect(body.storage).toBe('edge');
    expect(body.timestamp).toBeDefined();
  });

  it('returns r2 storage type when R2 binding present', async () => {
    const res = await worker.fetch(request('health'), mockR2Env(), mockCtx());
    const body = await res.json();
    expect(body.storage).toBe('r2');
  });
});

describe('R2 storage mode', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('returns cached artifact on R2 hit with x-cache headers', async () => {
    const body = new Uint8Array([1, 2, 3]);
    const env = mockR2Env({
      'org/apache/maven/surefire/3.5.6/surefire-3.5.6.jar': {
        body, httpEtag: '"abc"',
      },
    });
    const res = await worker.fetch(
      request('org/apache/maven/surefire/3.5.6/surefire-3.5.6.jar'), env, mockCtx()
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toContain('immutable');
    expect(res.headers.get('x-cache')).toBe('HIT');
    expect(res.headers.get('x-cache-storage')).toBe('r2');
    expect(env.MAVEN_CACHE.put).not.toHaveBeenCalled();
  });

  it('fetches from Central on R2 miss and stores result', async () => {
    const env = mockR2Env();
    const ctx = mockCtx();
    globalThis.fetch = vi.fn(async () =>
      new Response('jar-bytes', { status: 200 })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0/foo-1.0.jar'), env, ctx
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('x-cache')).toBe('MISS');
    expect(res.headers.get('x-cache-storage')).toBe('r2');
    expect(ctx.waitUntil).toHaveBeenCalled();
  });

  it('HEAD returns null body on R2 hit', async () => {
    const env = mockR2Env({
      'org/example/foo/1.0/foo-1.0.pom': {
        body: '<project/>', httpEtag: '"pom"',
      },
    });
    const res = await worker.fetch(
      request('org/example/foo/1.0/foo-1.0.pom', 'HEAD'), env, mockCtx()
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('x-cache')).toBe('HIT');
    expect(await res.text()).toBe('');
  });
});

describe('edge cache mode', () => {
  let mockCache;

  beforeEach(() => {
    vi.restoreAllMocks();
    mockCache = { match: vi.fn(async () => null), put: vi.fn(async () => {}) };
    globalThis.caches = { default: mockCache };
  });

  it('fetches from Central on cache miss with correct headers', async () => {
    const ctx = mockCtx();
    globalThis.fetch = vi.fn(async () =>
      new Response('jar-bytes', { status: 200 })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0/foo-1.0.jar'), mockEdgeEnv(), ctx
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('x-cache')).toBe('MISS');
    expect(res.headers.get('x-cache-storage')).toBe('edge');
    expect(ctx.waitUntil).toHaveBeenCalled();
  });

  it('returns cached response on edge cache hit', async () => {
    mockCache.match = vi.fn(async () =>
      new Response('cached-bytes', {
        status: 200,
        headers: { 'content-type': 'application/java-archive' },
      })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0/foo-1.0.jar'), mockEdgeEnv(), mockCtx()
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('x-cache')).toBe('HIT');
    expect(res.headers.get('x-cache-storage')).toBe('edge');
  });

  it('HEAD returns null body on edge cache hit', async () => {
    mockCache.match = vi.fn(async () =>
      new Response('cached-bytes', {
        status: 200,
        headers: { 'content-type': 'application/java-archive' },
      })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0/foo-1.0.jar', 'HEAD'), mockEdgeEnv(), mockCtx()
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('x-cache')).toBe('HIT');
    expect(await res.text()).toBe('');
  });
});

describe('shared behaviour', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    globalThis.caches = {
      default: { match: vi.fn(async () => null), put: vi.fn(async () => {}) },
    };
  });

  it('passes through SNAPSHOT requests without caching', async () => {
    globalThis.fetch = vi.fn(async () =>
      new Response('snapshot-bytes', { status: 200, headers: new Headers() })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0-SNAPSHOT/foo-1.0-SNAPSHOT.jar'), mockEdgeEnv(), mockCtx()
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('x-cache')).toBe('PASS');
  });

  it('does not cache 404 responses', async () => {
    globalThis.fetch = vi.fn(async () =>
      new Response('Not Found', { status: 404 })
    );
    const res = await worker.fetch(
      request('org/example/missing/1.0/missing-1.0.jar'), mockEdgeEnv(), mockCtx()
    );
    expect(res.status).toBe(404);
    expect(res.headers.get('x-cache')).toBe('MISS');
  });

  it('passes through 429 responses without caching', async () => {
    globalThis.fetch = vi.fn(async () =>
      new Response('Too Many Requests', { status: 429 })
    );
    const res = await worker.fetch(
      request('org/example/foo/1.0/foo-1.0.jar'), mockEdgeEnv(), mockCtx()
    );
    expect(res.status).toBe(429);
    expect(res.headers.get('x-cache')).toBe('MISS');
  });

  it('returns short cache-control for maven-metadata.xml', async () => {
    const env = mockR2Env({
      'org/example/foo/maven-metadata.xml': {
        body: '<metadata/>', httpEtag: '"meta"',
      },
    });
    const res = await worker.fetch(
      request('org/example/foo/maven-metadata.xml'), env, mockCtx()
    );
    expect(res.headers.get('cache-control')).toBe('public, max-age=300');
  });

  it('returns 405 for non-GET/HEAD methods', async () => {
    const res = await worker.fetch(request('some/path', 'PUT'), mockEdgeEnv(), mockCtx());
    expect(res.status).toBe(405);
  });

  it('handles OPTIONS for CORS', async () => {
    const res = await worker.fetch(request('some/path', 'OPTIONS'), mockEdgeEnv(), mockCtx());
    expect(res.status).toBe(200);
    expect(res.headers.get('access-control-allow-origin')).toBe('*');
  });

  it('returns landing page for root path', async () => {
    const res = await worker.fetch(request(''), mockEdgeEnv(), mockCtx());
    expect(res.status).toBe(200);
    const text = await res.text();
    expect(text).toContain('Maven Cache Mirror');
  });
});
