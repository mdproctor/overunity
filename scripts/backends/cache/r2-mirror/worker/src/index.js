const CENTRAL = 'https://repo.maven.apache.org/maven2';

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname.slice(1);

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 200, headers: corsHeaders() });
    }

    if (path === 'health') {
      return healthResponse(env);
    }

    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return new Response('Method Not Allowed', { status: 405, headers: corsHeaders() });
    }

    if (!path || path === '') {
      return new Response('Maven Cache Mirror', {
        headers: { ...corsHeaders(), 'content-type': 'text/plain' },
      });
    }

    if (path.includes('SNAPSHOT')) {
      const upstream = await fetch(`${CENTRAL}/${path}`);
      return new Response(request.method === 'HEAD' ? null : upstream.body, {
        status: upstream.status,
        headers: {
          ...corsHeaders(),
          ...passHeaders(upstream.headers),
          'x-cache': 'PASS',
          'x-cache-storage': storageType(env),
        },
      });
    }

    const hasR2 = env.MAVEN_CACHE != null;

    if (hasR2) {
      return handleWithR2(request, env, ctx, path);
    }
    return handleWithEdgeCache(request, env, ctx, path);
  },
};

async function handleWithR2(request, env, ctx, path) {
  const cached = await env.MAVEN_CACHE.get(path);
  if (cached) {
    const headers = {
      ...corsHeaders(),
      'content-type': contentType(path),
      'etag': cached.httpEtag,
      'cache-control': cacheControl(path),
      'x-cache': 'HIT',
      'x-cache-storage': 'r2',
    };
    return new Response(request.method === 'HEAD' ? null : cached.body, { headers });
  }

  const upstream = await fetch(`${CENTRAL}/${path}`);
  if (upstream.status !== 200) {
    return new Response(request.method === 'HEAD' ? null : upstream.body, {
      status: upstream.status,
      headers: { ...corsHeaders(), 'x-cache': 'MISS', 'x-cache-storage': 'r2' },
    });
  }

  const body = await upstream.arrayBuffer();
  ctx.waitUntil(
    env.MAVEN_CACHE.put(path, body, {
      httpMetadata: { contentType: contentType(path) },
    })
  );

  return new Response(request.method === 'HEAD' ? null : body, {
    headers: {
      ...corsHeaders(),
      'content-type': contentType(path),
      'cache-control': cacheControl(path),
      'x-cache': 'MISS',
      'x-cache-storage': 'r2',
    },
  });
}

async function handleWithEdgeCache(request, env, ctx, path) {
  const cache = caches.default;
  const cacheKey = new Request(request.url, { method: 'GET' });

  const cached = await cache.match(cacheKey);
  if (cached) {
    const headers = new Headers(cached.headers);
    headers.set('x-cache', 'HIT');
    headers.set('x-cache-storage', 'edge');
    Object.entries(corsHeaders()).forEach(([k, v]) => headers.set(k, v));
    return new Response(request.method === 'HEAD' ? null : cached.body, {
      status: cached.status,
      headers,
    });
  }

  const upstream = await fetch(`${CENTRAL}/${path}`);
  if (upstream.status !== 200) {
    return new Response(request.method === 'HEAD' ? null : upstream.body, {
      status: upstream.status,
      headers: { ...corsHeaders(), 'x-cache': 'MISS', 'x-cache-storage': 'edge' },
    });
  }

  const responseHeaders = {
    ...corsHeaders(),
    'content-type': contentType(path),
    'cache-control': cacheControl(path),
    'x-cache': 'MISS',
    'x-cache-storage': 'edge',
  };

  const responseBody = await upstream.arrayBuffer();
  const cacheResponse = new Response(responseBody.slice(0), {
    headers: {
      'content-type': contentType(path),
      'cache-control': cacheControl(path),
    },
  });
  ctx.waitUntil(cache.put(cacheKey, cacheResponse));

  return new Response(request.method === 'HEAD' ? null : responseBody, {
    headers: responseHeaders,
  });
}

function healthResponse(env) {
  const storage = storageType(env);
  return new Response(JSON.stringify({
    status: 'ok',
    storage,
    timestamp: new Date().toISOString(),
  }), {
    headers: {
      ...corsHeaders(),
      'content-type': 'application/json',
    },
  });
}

function storageType(env) {
  return env.MAVEN_CACHE != null ? 'r2' : 'edge';
}

function passHeaders(headers) {
  const result = {};
  for (const key of ['content-type', 'content-length', 'last-modified', 'etag']) {
    const val = headers.get(key);
    if (val) result[key] = val;
  }
  return result;
}

function corsHeaders() {
  return {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'GET, HEAD, OPTIONS',
    'access-control-allow-headers': 'Content-Type',
  };
}

function contentType(key) {
  if (key.endsWith('.pom') || key.endsWith('.xml')) return 'application/xml';
  if (key.endsWith('.jar')) return 'application/java-archive';
  if (key.endsWith('.sha1')) return 'text/plain';
  if (key.endsWith('.sha256')) return 'text/plain';
  if (key.endsWith('.sha512')) return 'text/plain';
  if (key.endsWith('.md5')) return 'text/plain';
  if (key.endsWith('.asc')) return 'text/plain';
  return 'application/octet-stream';
}

function cacheControl(key) {
  if (key.endsWith('maven-metadata.xml')) return 'public, max-age=300';
  return 'public, max-age=604800, immutable';
}
