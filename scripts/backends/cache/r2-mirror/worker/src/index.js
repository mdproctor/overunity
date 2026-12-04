const CENTRAL = 'https://repo.maven.apache.org/maven2';

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const key = url.pathname.slice(1);

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 200, headers: corsHeaders() });
    }

    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return new Response('Method Not Allowed', { status: 405, headers: corsHeaders() });
    }

    if (!key || key === '') {
      return new Response('Maven Cache Mirror', {
        headers: { ...corsHeaders(), 'content-type': 'text/plain' },
      });
    }

    if (key.includes('SNAPSHOT')) {
      const upstream = await fetch(`${CENTRAL}/${key}`);
      return new Response(upstream.body, {
        status: upstream.status,
        headers: { ...corsHeaders(), ...Object.fromEntries(upstream.headers) },
      });
    }

    const cached = await env.BUCKET.get(key);
    if (cached) {
      const headers = {
        ...corsHeaders(),
        'content-type': contentType(key),
        'etag': cached.httpEtag,
        'cache-control': cacheControl(key),
      };
      if (request.method === 'HEAD') {
        return new Response(null, { headers });
      }
      return new Response(cached.body, { headers });
    }

    const upstream = await fetch(`${CENTRAL}/${key}`);
    if (upstream.status !== 200) {
      return new Response(upstream.body, {
        status: upstream.status,
        headers: corsHeaders(),
      });
    }

    const body = await upstream.arrayBuffer();
    await env.BUCKET.put(key, body, {
      httpMetadata: { contentType: contentType(key) },
    });

    return new Response(body, {
      headers: {
        ...corsHeaders(),
        'content-type': contentType(key),
        'cache-control': cacheControl(key),
      },
    });
  },
};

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
  return 'public, max-age=86400, immutable';
}
