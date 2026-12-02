const CHECKPOINT_INTERVAL = 5;

async function readCurrentState(url, env) {
  const cache = caches.default;
  const cacheKey = new Request(new URL('/_/current', url.origin).toString());
  const cached = await cache.match(cacheKey);
  if (cached) return JSON.parse(await cached.text());
  const raw = await env.KV.get('current');
  return raw ? JSON.parse(raw) : null;
}

async function cacheCurrentState(url, current) {
  const cache = caches.default;
  const cacheKey = new Request(new URL('/_/current', url.origin).toString());
  await cache.put(cacheKey, new Response(JSON.stringify(current), {
    headers: { 'content-type': 'application/json', 'cache-control': 'max-age=3600' }
  }));
}

async function refreshDashboardCache(url, env, current, historyData) {
  const cache = caches.default;
  let history, _archives;
  if (historyData !== undefined) {
    history = Array.isArray(historyData) ? historyData : (historyData.entries || []);
    _archives = Array.isArray(historyData) ? [] : (historyData._archives || []);
  } else {
    const h = await readHistory(env);
    history = h.entries;
    _archives = h._archives;
  }
  const data = JSON.stringify({ current, history, _archives });
  const cacheKey = new Request(new URL('/progress', url.origin).toString());
  await cache.put(cacheKey, new Response(data, {
    headers: { ...corsHeaders(), 'content-type': 'application/json', 'cache-control': 'max-age=25' }
  }));
}

async function clearInternalCache(url) {
  const cache = caches.default;
  await cache.delete(new Request(new URL('/_/current', url.origin).toString()));
}

async function readHistory(env) {
  const obj = await env.R2.get('history');
  if (!obj) return { entries: [], _archives: [] };
  const parsed = JSON.parse(await obj.text());
  return {
    entries: Array.isArray(parsed) ? parsed : (parsed.entries || []),
    _archives: Array.isArray(parsed) ? [] : (parsed._archives || []),
  };
}

function mergePhase(current, phase) {
  const match = current.phases.find(
    pp => pp.name.toLowerCase() === phase.name.toLowerCase()
  );
  if (!match) return 0;
  const prevStatus = match.status;
  const isTransition = phase.status && phase.status !== prevStatus;
  Object.assign(match, { ...phase, name: match.name });
  if (isTransition) {
    if (!current.events) current.events = [];
    let eventType = null;
    if (phase.status === 'in_progress') eventType = 'phase.started';
    else if (phase.status === 'success') eventType = 'phase.success';
    else if (phase.status === 'failure') eventType = 'phase.failure';
    if (eventType) {
      current.events.push({ type: eventType, phase: phase.name, run_id: current.run_id, ts: Date.now() });
      if (current.events.length > 200) current.events = current.events.slice(-200);
    }
  }
  return isTransition ? 1 : 0;
}

function shouldCheckpoint(current, transitionCount) {
  current._transitionsSinceFlush = (current._transitionsSinceFlush || 0) + transitionCount;
  if (current._transitionsSinceFlush >= CHECKPOINT_INTERVAL) {
    current._transitionsSinceFlush = 0;
    current._writeCount = (current._writeCount || 0) + 1;
    if (current._writeCount >= 800) {
      console.log(`KV write budget warning: ${current._writeCount}/1000 writes today`);
    }
    return true;
  }
  return false;
}

export default {
  async fetch(request, env) {
    try {
    const url = new URL(request.url);
    const key = url.pathname.slice(1) || 'progress';

    if (request.method === 'OPTIONS') {
      return new Response(null, { headers: corsHeaders() });
    }

    if (request.method === 'GET') {
      if (key === 'progress') {
        const cache = caches.default;
        const cacheKey = new Request(url.toString(), { method: 'GET' });
        const cached = await cache.match(cacheKey);
        if (cached) return cached;

        const [currentRaw, historyResult] = await Promise.all([
          env.KV.get('current'),
          readHistory(env),
        ]);
        const current = currentRaw ? JSON.parse(currentRaw) : null;
        const history = historyResult.entries;
        const _archives = historyResult._archives;
        const data = JSON.stringify({ current, history, _archives });

        const response = new Response(data, {
          headers: { ...corsHeaders(), 'content-type': 'application/json', 'cache-control': 'max-age=25' }
        });
        await cache.put(cacheKey, response.clone());
        return response;
      }

      if (key === 'events') {
        const since = parseInt(url.searchParams.get('since') || '0');
        const filter = url.searchParams.get('filter') || '*';
        const current = await readCurrentState(url, env) || {};
        const events = current.events || [];
        const filtered = events.filter(e => {
          if (e.ts <= since) return false;
          return matchFilter(e.type + (e.phase ? ':' + e.phase : ''), filter);
        });
        return new Response(JSON.stringify(filtered), {
          headers: { ...corsHeaders(), 'content-type': 'application/json' }
        });
      }

      const value = await env.KV.get(key);
      if (!value) return new Response('{}', { headers: { ...corsHeaders(), 'content-type': 'application/json' } });
      return new Response(value, { headers: { ...corsHeaders(), 'content-type': 'application/json' } });
    }

    if (request.method === 'PUT') {
      const token = request.headers.get('Authorization')?.replace('Bearer ', '');
      if (token !== env.WRITE_TOKEN) {
        return new Response('Unauthorized', { status: 401 });
      }

      const runId = request.headers.get('X-Run-Id');
      const isInit = request.headers.get('X-Init') === 'true';
      const body = await request.text();

      // Server-side run_id ownership enforcement.
      // Init writes (X-Init: true) establish new ownership — always accepted.
      // All other writes with X-Run-Id must match the current owner.
      // This prevents cancelled/stale builds from corrupting the current build's data.
      if (runId && !isInit) {
        const raw = await env.KV.get('current');
        if (raw) {
          const current = JSON.parse(raw);
          const ownerRunId = current?.run_id || null;
          if (ownerRunId && parseInt(runId) !== ownerRunId) {
            return new Response(
              JSON.stringify({ error: 'stale_run', owner: ownerRunId, rejected: parseInt(runId) }),
              { status: 409, headers: { ...corsHeaders(), 'content-type': 'application/json' } }
            );
          }
        }
      }

      // Cache-first writes: phase updates write to Cache API on every update
      // (dashboard stays responsive). KV flush only at checkpoints — init,
      // finalize, and every CHECKPOINT_INTERVAL transitions.
      // Budget: 1 (init) + ~7 (36 transitions / 5) + 1 (finalize to KV) + 1 (history to R2) ≈ 9 KV writes/build.
      if (key === 'phases') {
        const phases = JSON.parse(body);
        const current = await readCurrentState(url, env);
        if (current?.phases) {
          let transitionCount = 0;
          for (const phase of phases) {
            transitionCount += mergePhase(current, phase);
          }
          await cacheCurrentState(url, current);
          if (shouldCheckpoint(current, transitionCount)) {
            await env.KV.put('current', JSON.stringify(current));
          }
          if (transitionCount > 0) {
            await refreshDashboardCache(url, env, current);
          }
        }
      } else if (key.startsWith('phase-') && body) {
        try {
          const phase = JSON.parse(body);
          if (phase.name) {
            const current = await readCurrentState(url, env);
            if (current?.phases) {
              const transitionCount = mergePhase(current, phase);
              await cacheCurrentState(url, current);
              if (transitionCount > 0 && shouldCheckpoint(current, transitionCount)) {
                await env.KV.put('current', JSON.stringify(current));
              }
              if (transitionCount > 0) {
                await refreshDashboardCache(url, env, current);
              }
            }
          }
        } catch (e) {}
      } else if (key === 'progress') {
        const data = JSON.parse(body);
        const current = data.current || {};

        if (data.current === null) {
          // Finalize — read latest state from cache (has all transitions since
          // last KV checkpoint), emit completion event, flush everything to KV.
          const conclusion = request.headers.get('X-Conclusion') || 'unknown';
          const existing = await readCurrentState(url, env);
          if (existing) {
            if (!existing.events) existing.events = [];
            existing.events.push({
              type: conclusion === 'success' ? 'build.success' : conclusion === 'cancelled' ? 'build.cancelled' : 'build.failure',
              run_id: existing.run_id, ts: Date.now()
            });
            await env.KV.put('current', JSON.stringify(existing));
          }
          const historyPayload = { entries: data.history || [], _archives: data._archives || [] };
          await env.R2.put('history', JSON.stringify(historyPayload));
          await clearInternalCache(url);
          await refreshDashboardCache(url, env, existing, historyPayload);
        } else if (isInit) {
          if (!current.events) current.events = [];
          current.events.push({ type: 'build.started', run_id: current.run_id, ts: Date.now() });
          current._transitionsSinceFlush = 0;
          await env.KV.put('current', JSON.stringify(current));
          await cacheCurrentState(url, current);
          await refreshDashboardCache(url, env, current);
        } else {
          await env.KV.put('current', JSON.stringify(current));
          await cacheCurrentState(url, current);
          await refreshDashboardCache(url, env, current);
        }
      } else {
        await env.KV.put(key, body);
      }

      return new Response('ok', { headers: corsHeaders() });
    }

    // DELETE endpoint removed — phase files self-expire via KV TTL.
    // No client needs explicit deletes. This avoids the free-tier
    // 1,000 delete/day limit that caused 429 errors.

    if (request.method === 'POST' && key.startsWith('github/')) {
      const ghToken = request.headers.get('X-GitHub-Token');
      if (!ghToken) return new Response('Missing X-GitHub-Token', { status: 401, headers: corsHeaders() });

      const action = key.slice(7);
      const body = await request.json();
      const repo = body.repo || env.GITHUB_REPO;

      let ghUrl, ghMethod, ghBody;
      if (action === 'dispatch') {
        const workflow = body.workflow || env.WORKFLOW_NAME || 'reactor.yml';
        ghUrl = `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`;
        ghMethod = 'POST';
        ghBody = JSON.stringify({ ref: 'main', inputs: body });
      } else if (action === 'cancel') {
        ghUrl = `https://api.github.com/repos/${repo}/actions/runs/${body.run_id}/cancel`;
        ghMethod = 'POST';
        ghBody = null;
      } else {
        return new Response('Unknown action', { status: 400, headers: corsHeaders() });
      }

      const ghResp = await fetch(ghUrl, {
        method: ghMethod,
        headers: { 'Authorization': `Bearer ${ghToken}`, 'Accept': 'application/vnd.github+json', 'User-Agent': 'overunity-ci', 'X-GitHub-Api-Version': '2022-11-28' },
        body: ghBody
      });
      return new Response(await ghResp.text(), { status: ghResp.status, headers: { ...corsHeaders(), 'content-type': 'application/json' } });
    }

    return new Response('Method not allowed', { status: 405 });
    } catch (e) {
      return new Response(JSON.stringify({ error: e.message, stack: e.stack }), {
        status: 500,
        headers: { ...corsHeaders(), 'content-type': 'application/json' }
      });
    }
  }
};

function matchFilter(eventKey, filter) {
  return filter.split(',').some(pattern => {
    const re = new RegExp('^' + pattern.trim().replace(/\./g, '\\.').replace(/\*/g, '.*') + '$');
    return re.test(eventKey);
  });
}


function corsHeaders() {
  return {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'GET, PUT, POST, DELETE, OPTIONS',
    'access-control-allow-headers': 'Content-Type, Authorization, X-Run-Id, X-Init, X-Conclusion, X-Commit, X-Resume-From, X-Test-Mode, X-GitHub-Token, If-None-Match',
  };
}
