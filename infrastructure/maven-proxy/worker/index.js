export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === '/health') {
      return new Response('ok');
    }

    const auth = request.headers.get('Authorization');
    if (!auth || !auth.startsWith('Basic ')) {
      return new Response('Unauthorized', { status: 401 });
    }
    const decoded = atob(auth.slice(6));
    const password = decoded.includes(':') ? decoded.split(':').slice(1).join(':') : decoded;
    if (password !== env.PROXY_TOKEN) {
      return new Response('Forbidden', { status: 403 });
    }

    const mavenCentral = 'https://repo.maven.apache.org/maven2' + path;

    // Policy rules 2 & 3: never cache SNAPSHOTs or metadata
    if (path.includes('SNAPSHOT') || path.endsWith('maven-metadata.xml')) {
      return fetch(mavenCentral);
    }

    // Policy rule 1: cache releases permanently
    try {
      const cached = await env.MAVEN_CACHE.get(path, 'arrayBuffer');
      if (cached) {
        return new Response(cached, {
          headers: { 'Content-Type': 'application/octet-stream', 'X-Cache': 'HIT' },
        });
      }
    } catch (e) {
      // R2 error — fall through to upstream
    }

    const upstream = await fetch(mavenCentral);
    if (!upstream.ok) {
      return upstream;
    }

    const body = await upstream.arrayBuffer();
    try {
      await env.MAVEN_CACHE.put(path, body);
    } catch (e) {
      // R2 write failure — still serve the artifact
    }

    return new Response(body, {
      headers: { 'Content-Type': 'application/octet-stream', 'X-Cache': 'MISS' },
    });
  },
};
