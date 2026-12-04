export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === '/health') {
      return handleHealth(env);
    }

    if (request.method === 'PUT') {
      return handlePut(request, path, env);
    }

    if (request.method === 'GET') {
      return handleGet(path, env);
    }

    return new Response('Method Not Allowed', { status: 405 });
  },
};

async function handleHealth(env) {
  let count = 0;
  try {
    let cursor = undefined;
    do {
      const opts = { limit: 1000 };
      if (cursor) opts.cursor = cursor;
      const page = await env.MAVEN_CACHE.list(opts);
      count += page.objects.length;
      cursor = page.truncated ? page.cursor : null;
    } while (cursor);
  } catch (e) {
    return new Response(JSON.stringify({ status: 'error', error: e.message }), {
      status: 500,
      headers: { 'Content-Type': 'application/json' },
    });
  }
  return new Response(JSON.stringify({ status: 'ok', artifacts: count, storage: 'r2' }), {
    headers: { 'Content-Type': 'application/json' },
  });
}

function verifyWriteToken(request, env) {
  const auth = request.headers.get('Authorization');
  if (!auth || !auth.startsWith('Bearer ')) {
    return false;
  }
  return auth.slice(7) === env.WRITE_TOKEN;
}

async function handlePut(request, path, env) {
  if (!verifyWriteToken(request, env)) {
    return new Response('Forbidden', { status: 403 });
  }

  if (path.includes('SNAPSHOT') || path.endsWith('maven-metadata.xml')) {
    return new Response('SNAPSHOTs and metadata not accepted', { status: 422 });
  }

  try {
    const body = await request.arrayBuffer();
    await env.MAVEN_CACHE.put(path, body);
    return new Response('Created', {
      status: 201,
      headers: { 'Content-Length': String(body.byteLength) },
    });
  } catch (e) {
    return new Response('Storage error', { status: 500 });
  }
}

async function handleGet(path, env) {
  if (path.includes('SNAPSHOT') || path.endsWith('maven-metadata.xml')) {
    return new Response('Not Found', { status: 404 });
  }

  try {
    const object = await env.MAVEN_CACHE.get(path);
    if (!object) {
      return new Response('Not Found', { status: 404 });
    }
    return new Response(object.body, {
      headers: {
        'Content-Type': 'application/octet-stream',
        'Content-Length': String(object.size),
        'X-Cache': 'HIT',
      },
    });
  } catch (e) {
    return new Response('Storage error', { status: 500 });
  }
}
