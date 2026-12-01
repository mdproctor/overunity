export default {
  async fetch(request, env) {
    try {
      const url = new URL(request.url);
      const path = url.pathname;

      if (request.method === 'OPTIONS') {
        return new Response(null, { headers: corsHeaders() });
      }

      if (path === '/health') {
        return jsonResponse({ ok: true });
      }

      if (request.method === 'POST') {
        const token = request.headers.get('Authorization')?.replace('Bearer ', '');
        if (token !== env.WRITE_TOKEN) {
          return new Response('Unauthorized', { status: 401, headers: corsHeaders() });
        }

        if (path === '/counter/build') return handleRecordBuild(request, env);
        if (path === '/counter/heal') return handleRecordHeal(request, env);
        if (path === '/counter/tests') return handleRecordTests(request, env);
      }

      if (request.method === 'GET') {
        if (path === '/counter/sparkline') return handleSparkline(url, env);
        if (path === '/counter/rates') return handleRates(url, env);
      }

      return new Response('Not found', { status: 404, headers: corsHeaders() });
    } catch (e) {
      return jsonResponse({ error: e.message }, 500);
    }
  }
};

const WINDOW_MS = 7 * 86400 * 1000;

async function handleRecordBuild(request, env) {
  const data = await request.json();
  const ts = new Date(data.started || Date.now()).getTime();
  const runId = data.run_id;
  const now = Date.now();
  const cutoff = now - WINDOW_MS;

  const commands = [
    ['ZADD', 'build:duration:7d', ts, `${runId}:${data.duration_s || 0}`],
    ['ZADD', 'build:conclusion:7d', ts, `${runId}:${data.conclusion || 'unknown'}`],
    ['ZADD', 'build:health_score:7d', ts, `${runId}:${data.health_score ?? 1.0}`],
    ['ZREMRANGEBYSCORE', 'build:duration:7d', 0, cutoff],
    ['ZREMRANGEBYSCORE', 'build:conclusion:7d', 0, cutoff],
    ['ZREMRANGEBYSCORE', 'build:health_score:7d', 0, cutoff],
  ];

  const tt = data.total_tests || 0;
  const tf = data.total_failed || 0;
  const passRate = tt === 0 ? 1.0 : Math.round((1.0 - tf / tt) * 10000) / 10000;
  commands.push(['ZADD', 'build:test_pass_rate:7d', ts, `${runId}:${passRate}`]);
  commands.push(['ZREMRANGEBYSCORE', 'build:test_pass_rate:7d', 0, cutoff]);

  if (data.queue_time != null) {
    commands.push(['ZADD', 'build:queue_time:7d', ts, `${runId}:${data.queue_time}`]);
    commands.push(['ZREMRANGEBYSCORE', 'build:queue_time:7d', 0, cutoff]);
  }

  await redisPipeline(env, commands);
  return jsonResponse({ ok: true });
}

async function handleRecordHeal(request, env) {
  const data = await request.json();
  const ts = new Date(data.started || Date.now()).getTime();
  const cutoff = Date.now() - WINDOW_MS;
  const commands = [];

  for (const he of (data.heal_events || [])) {
    const cls = he.error_class;
    commands.push(['INCR', `heal:total:${cls}`]);
    if (he.remedy_succeeded) {
      commands.push(['INCR', `heal:success:${cls}`]);
    }
    const result = he.remedy_succeeded ? 'success' : 'fail';
    commands.push(['ZADD', 'heal:events:7d', ts, `${data.run_id}:${cls}:${result}`]);
  }

  if (commands.length > 0) {
    commands.push(['ZREMRANGEBYSCORE', 'heal:events:7d', 0, cutoff]);
    await redisPipeline(env, commands);
  }
  return jsonResponse({ ok: true });
}

async function handleRecordTests(request, env) {
  const data = await request.json();
  const ts = new Date(data.started || Date.now()).getTime();
  const cutoff = Date.now() - WINDOW_MS;

  const commands = [
    ['ZADD', 'test:total:7d', ts, `${data.run_id}:${data.total_tests || 0}`],
    ['ZADD', 'test:flaky_rate:7d', ts, `${data.run_id}:${data.flaky_rate || 0}`],
    ['ZREMRANGEBYSCORE', 'test:total:7d', 0, cutoff],
    ['ZREMRANGEBYSCORE', 'test:flaky_rate:7d', 0, cutoff],
  ];

  await redisPipeline(env, commands);
  return jsonResponse({ ok: true });
}

const METRIC_KEYS = {
  build_duration: 'build:duration:7d',
  test_pass_rate: 'build:test_pass_rate:7d',
  health_score: 'build:health_score:7d',
  queue_time: 'build:queue_time:7d',
  flaky_rate: 'test:flaky_rate:7d',
  heal_rate: 'heal:events:7d',
};

async function handleSparkline(url, env) {
  const metric = url.searchParams.get('metric') || 'build_duration';
  const windowDays = parseInt(url.searchParams.get('window') || '7');
  const key = METRIC_KEYS[metric];
  if (!key) return jsonResponse({ error: `Unknown metric: ${metric}` }, 400);

  const cutoff = Date.now() - windowDays * 86400 * 1000;
  const members = await redisCommand(env, 'ZRANGEBYSCORE', key, cutoff, '+inf', 'WITHSCORES');

  const points = [];
  for (let i = 0; i < (members || []).length; i += 2) {
    const member = members[i];
    const score = parseInt(members[i + 1]);
    const parts = member.split(':');
    const runId = parseInt(parts[0]);
    const value = parseFloat(parts.slice(1).join(':'));
    points.push({ ts: new Date(score).toISOString(), value, run_id: runId });
  }

  return jsonResponse(points);
}

async function handleRates(url, env) {
  const metric = url.searchParams.get('metric') || 'heal_rate';
  const windowDays = parseInt(url.searchParams.get('window') || '7');

  if (metric === 'heal_rate') {
    const cutoff = Date.now() - windowDays * 86400 * 1000;
    const events = await redisCommand(env, 'ZRANGEBYSCORE', 'heal:events:7d', cutoff, '+inf');

    const breakdown = {};
    let total = 0;
    let succeeded = 0;
    for (const member of (events || [])) {
      const parts = member.split(':');
      const cls = parts[1];
      const result = parts[2];
      if (!breakdown[cls]) breakdown[cls] = { total: 0, succeeded: 0, rate: 0 };
      breakdown[cls].total++;
      total++;
      if (result === 'success') {
        breakdown[cls].succeeded++;
        succeeded++;
      }
    }
    for (const cls of Object.keys(breakdown)) {
      breakdown[cls].rate = breakdown[cls].total > 0
        ? Math.round(breakdown[cls].succeeded / breakdown[cls].total * 1000) / 1000
        : 0;
    }

    return jsonResponse({
      metric: 'heal_rate',
      window_days: windowDays,
      total,
      succeeded,
      rate: total > 0 ? Math.round(succeeded / total * 1000) / 1000 : 0,
      breakdown,
    });
  }

  return jsonResponse({ error: `Rates not implemented for: ${metric}` }, 400);
}

async function redisPipeline(env, commands) {
  const resp = await fetch(`${env.UPSTASH_REDIS_URL}/pipeline`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${env.UPSTASH_REDIS_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(commands),
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Redis pipeline error ${resp.status}: ${text}`);
  }
  return resp.json();
}

async function redisCommand(env, ...args) {
  const resp = await fetch(
    `${env.UPSTASH_REDIS_URL}/${args.map(encodeURIComponent).join('/')}`,
    { headers: { 'Authorization': `Bearer ${env.UPSTASH_REDIS_TOKEN}` } }
  );
  if (!resp.ok) throw new Error(`Redis error: ${resp.status}`);
  const data = await resp.json();
  return data.result;
}

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...corsHeaders(), 'content-type': 'application/json' },
  });
}

function corsHeaders() {
  return {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'GET, POST, OPTIONS',
    'access-control-allow-headers': 'Content-Type, Authorization',
  };
}
