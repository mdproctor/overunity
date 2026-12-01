const WINDOW_MS = 30_000;
const MAX_GENERATION = 8;

export class DispatchCoordinator {
  constructor(state, env) {
    this.state = state;
    this.env = env;
  }

  async fetch(request) {
    const url = new URL(request.url);

    if (url.pathname === '/graph' && request.method === 'PUT') {
      const graph = await request.json();
      await this.state.storage.put('dep_graph', graph);
      return new Response(JSON.stringify({ ok: true, repos: Object.keys(graph).length }));
    }

    if (url.pathname === '/graph' && request.method === 'GET') {
      const graph = await this.state.storage.get('dep_graph') || {};
      return new Response(JSON.stringify(graph));
    }

    if (url.pathname === '/webhook' && request.method === 'POST') {
      return this.handleWebhook(request);
    }

    if (url.pathname === '/status') {
      const pending = await this.state.storage.get('pending_events') || [];
      const dispatched = await this.state.storage.get('dispatched') || {};
      return new Response(JSON.stringify({ pending: pending.length, dispatched }));
    }

    return new Response('Not found', { status: 404 });
  }

  async handleWebhook(request) {
    const signature = request.headers.get('X-Webhook-Signature');
    if (!signature) {
      return new Response('Missing signature', { status: 401 });
    }
    const body = await request.text();
    const expected = await this.computeHmac(body);
    if (signature !== expected) {
      return new Response('Invalid signature', { status: 401 });
    }

    const event = JSON.parse(body);

    if (event.type !== 'build.success' || !event.cascade) {
      return new Response(JSON.stringify({ ok: true, action: 'skipped' }));
    }

    const generation = event.generation || 0;
    if (generation >= MAX_GENERATION) {
      return new Response(JSON.stringify({ ok: true, action: 'max_generation' }));
    }

    const pending = await this.state.storage.get('pending_events') || [];
    pending.push({
      repo: event.repo,
      sha: event.sha,
      generation: generation,
      ts: Date.now(),
    });
    await this.state.storage.put('pending_events', pending);

    const currentAlarm = await this.state.storage.getAlarm();
    if (!currentAlarm) {
      await this.state.storage.setAlarm(Date.now() + WINDOW_MS);
    }

    return new Response(JSON.stringify({ ok: true, action: 'queued' }));
  }

  async alarm() {
    const pending = await this.state.storage.get('pending_events') || [];
    if (pending.length === 0) return;

    const graph = await this.state.storage.get('dep_graph') || {};
    const dispatched = await this.state.storage.get('dispatched') || {};

    const children = new Map();
    for (const event of pending) {
      const repoName = event.repo.split('/').pop();
      const generation = event.generation || 0;

      for (const [repo, deps] of Object.entries(graph)) {
        if (deps.includes(repoName) && !children.has(repo)) {
          const ancestryKey = `chain:${repo}`;
          const ancestry = dispatched[ancestryKey] || [];
          if (!ancestry.includes(repo)) {
            children.set(repo, { generation: generation + 1 });
          }
        }
      }
    }

    const org = pending[0]?.repo.split('/')[0] || '';
    const results = [];

    for (const [repo, meta] of children) {
      try {
        const response = await fetch(
          `https://api.github.com/repos/${org}/${repo}/actions/workflows/ci.yml/dispatches`,
          {
            method: 'POST',
            headers: {
              'Authorization': `Bearer ${this.env.GITHUB_TOKEN}`,
              'Accept': 'application/vnd.github.v3+json',
              'User-Agent': 'overunity-dispatch',
            },
            body: JSON.stringify({
              ref: 'main',
              inputs: { generation: String(meta.generation) },
            }),
          }
        );
        results.push({ repo, status: response.status, generation: meta.generation });
        dispatched[`chain:${repo}`] = [...(dispatched[`chain:${repo}`] || []), repo];
      } catch (e) {
        results.push({ repo, error: e.message });
      }
    }

    await this.state.storage.put('pending_events', []);
    await this.state.storage.put('dispatched', dispatched);

    const cutoff = Date.now() - 3600_000;
    for (const key of Object.keys(dispatched)) {
      if (key.startsWith('chain:')) continue;
      const ts = parseInt(key.split(':').pop());
      if (!isNaN(ts) && ts < cutoff) {
        delete dispatched[key];
      }
    }
    await this.state.storage.put('dispatched', dispatched);
  }

  async computeHmac(body) {
    const encoder = new TextEncoder();
    const key = await crypto.subtle.importKey(
      'raw', encoder.encode(this.env.WEBHOOK_SECRET),
      { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']
    );
    const sig = await crypto.subtle.sign('HMAC', key, encoder.encode(body));
    const hex = [...new Uint8Array(sig)].map(b => b.toString(16).padStart(2, '0')).join('');
    return `sha256=${hex}`;
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === '/health') {
      return new Response('ok');
    }

    const id = env.COORDINATOR.idFromName('singleton');
    const stub = env.COORDINATOR.get(id);
    return stub.fetch(request);
  },
};
