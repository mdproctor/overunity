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

      if (path === '/storage/flush' && request.method === 'POST') {
        return handleFlush(request, env);
      }

      if (path === '/storage/builds' && request.method === 'GET') {
        return handleQueryBuilds(url, env);
      }

      if (path === '/storage/flaky-tests' && request.method === 'GET') {
        return handleQueryFlakyTests(url, env);
      }

      if (path === '/storage/heal-stats' && request.method === 'GET') {
        return handleQueryHealStats(url, env);
      }

      return new Response('Not found', { status: 404, headers: corsHeaders() });
    } catch (e) {
      return jsonResponse({ error: e.message }, 500);
    }
  }
};

async function handleFlush(request, env) {
  const token = request.headers.get('Authorization')?.replace('Bearer ', '');
  if (token !== env.WRITE_TOKEN) {
    return new Response('Unauthorized', { status: 401, headers: corsHeaders() });
  }

  const data = await request.json();
  if (!data.run_id || !data.repo) {
    return jsonResponse({ error: 'schema_mismatch', detail: 'Missing required field: run_id or repo' }, 400);
  }
  await ensureTables(env);

  const stmts = [
    { sql: 'BEGIN' },
    { sql: `DELETE FROM heal_events WHERE run_id = ?`, args: [data.run_id] },
    { sql: `DELETE FROM test_failures WHERE run_id = ?`, args: [data.run_id] },
    { sql: `DELETE FROM phases WHERE run_id = ?`, args: [data.run_id] },
  ];

  stmts.push({
    sql: `INSERT OR REPLACE INTO builds (run_id, repo, commit_sha, branch, started, finished, duration_s, conclusion, build_mode, total_tests, total_failed, total_heals) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    args: [
      data.run_id, data.repo, data.commit, data.branch,
      data.started, data.finished, data.duration_s, data.conclusion,
      data.build_mode,
      (data.phases || []).reduce((s, p) => s + (p.tests_run || 0), 0),
      (data.phases || []).reduce((s, p) => s + (p.tests_failed || 0), 0),
      (data.heal_events || []).length,
    ],
  });

  for (const phase of (data.phases || [])) {
    stmts.push({
      sql: `INSERT INTO phases (run_id, name, status, duration_s, tests_run, tests_failed, tests_skipped) VALUES (?, ?, ?, ?, ?, ?, ?)`,
      args: [data.run_id, phase.name, phase.status, phase.duration_s || 0, phase.tests_run || 0, phase.tests_failed || 0, phase.tests_skipped || 0],
    });

    for (const test of (phase.failed_tests || [])) {
      const isFlaky = (phase.flaky_tests || []).includes(test) ? 1 : 0;
      stmts.push({
        sql: `INSERT INTO test_failures (run_id, phase, test_name, is_flaky) VALUES (?, ?, ?, ?)`,
        args: [data.run_id, phase.name, test, isFlaky],
      });
    }
  }

  for (const he of (data.heal_events || [])) {
    stmts.push({
      sql: `INSERT INTO heal_events (run_id, phase, class, target, result, retry_outcome) VALUES (?, ?, ?, ?, ?, ?)`,
      args: [data.run_id, he.phase, he.class, he.target || '', he.result, he.retry_outcome || ''],
    });
  }

  stmts.push({ sql: 'COMMIT' });
  await tursoExecute(env, stmts);
  return jsonResponse({ ok: true, rows: stmts.length });
}

async function handleQueryBuilds(url, env) {
  const since = url.searchParams.get('since') || '1970-01-01T00:00:00Z';
  const limit = parseInt(url.searchParams.get('limit') || '50');
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT run_id, repo, commit_sha as commit, branch, started, duration_s, conclusion, total_tests, total_failed, total_heals, (SELECT COUNT(*) FROM phases WHERE phases.run_id = builds.run_id) as phase_count FROM builds WHERE started >= ? ORDER BY started DESC LIMIT ?`,
    args: [since, limit],
  });

  return jsonResponse(result);
}

async function handleQueryFlakyTests(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '30');
  const since = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT tf.test_name, tf.phase, COUNT(*) as occurrences, MAX(b.started) as last_seen, CAST(COUNT(*) AS REAL) / (SELECT COUNT(DISTINCT run_id) FROM builds WHERE started >= ?) as failure_rate FROM test_failures tf JOIN builds b ON tf.run_id = b.run_id WHERE b.started >= ? GROUP BY tf.test_name, tf.phase ORDER BY occurrences DESC LIMIT 50`,
    args: [since, since],
  });

  return jsonResponse(result);
}

async function handleQueryHealStats(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '30');
  const since = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT class, COUNT(*) as total, SUM(CASE WHEN result = 'repaired' THEN 1 ELSE 0 END) as repaired, CAST(SUM(CASE WHEN result = 'repaired' THEN 1 ELSE 0 END) AS REAL) / COUNT(*) as repair_rate, SUM(CASE WHEN result = 'repaired' AND retry_outcome = 'success' THEN 1 ELSE 0 END) as retry_success, CASE WHEN SUM(CASE WHEN result = 'repaired' THEN 1 ELSE 0 END) > 0 THEN CAST(SUM(CASE WHEN result = 'repaired' AND retry_outcome = 'success' THEN 1 ELSE 0 END) AS REAL) / SUM(CASE WHEN result = 'repaired' THEN 1 ELSE 0 END) ELSE 0 END as retry_success_rate FROM heal_events he JOIN builds b ON he.run_id = b.run_id WHERE b.started >= ? GROUP BY class ORDER BY total DESC`,
    args: [since],
  });

  return jsonResponse(result);
}

let tablesCreated = false;

async function ensureTables(env) {
  if (tablesCreated) return;
  const stmts = [
    { sql: `CREATE TABLE IF NOT EXISTS builds (run_id INTEGER PRIMARY KEY, repo TEXT NOT NULL, commit_sha TEXT NOT NULL, branch TEXT NOT NULL, started TEXT NOT NULL, finished TEXT NOT NULL, duration_s INTEGER NOT NULL, conclusion TEXT NOT NULL, build_mode TEXT NOT NULL, total_tests INTEGER, total_failed INTEGER, total_heals INTEGER)` },
    { sql: `CREATE TABLE IF NOT EXISTS phases (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES builds(run_id), name TEXT NOT NULL, status TEXT NOT NULL, duration_s INTEGER, tests_run INTEGER, tests_failed INTEGER, tests_skipped INTEGER)` },
    { sql: `CREATE TABLE IF NOT EXISTS test_failures (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES builds(run_id), phase TEXT NOT NULL, test_name TEXT NOT NULL, is_flaky INTEGER NOT NULL DEFAULT 0)` },
    { sql: `CREATE TABLE IF NOT EXISTS heal_events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES builds(run_id), phase TEXT NOT NULL, class TEXT NOT NULL, target TEXT, result TEXT NOT NULL, retry_outcome TEXT)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_builds_started ON builds(started)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_test_failures_test_name ON test_failures(test_name, run_id)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_heal_events_class ON heal_events(class, run_id)` },
  ];
  await tursoExecute(env, stmts);
  tablesCreated = true;
}

async function tursoExecute(env, stmts) {
  const resp = await fetch(`${env.TURSO_URL}/v3/pipeline`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${env.TURSO_AUTH_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      requests: stmts.map(s => ({
        type: 'execute',
        stmt: { sql: s.sql, args: (s.args || []).map(a => ({ type: typeof a === 'number' ? 'integer' : 'text', value: String(a) })) },
      })).concat([{ type: 'close' }]),
    }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Turso error ${resp.status}: ${text}`);
  }

  return resp.json();
}

async function tursoQuery(env, stmt) {
  const resp = await tursoExecute(env, [stmt]);
  const result = resp.results?.[0]?.response?.result;
  if (!result) return [];

  const cols = result.cols.map(c => c.name);
  return result.rows.map(row =>
    Object.fromEntries(cols.map((col, i) => {
      const val = row[i]?.value;
      if (val === null || val === undefined) return [col, null];
      if (['run_id', 'duration_s', 'total_tests', 'total_failed', 'total_heals', 'phase_count', 'occurrences', 'total', 'repaired', 'retry_success', 'tests_run', 'tests_failed', 'tests_skipped', 'is_flaky'].includes(col)) {
        return [col, parseInt(val)];
      }
      if (['failure_rate', 'repair_rate', 'retry_success_rate'].includes(col)) {
        return [col, parseFloat(val)];
      }
      return [col, val];
    }))
  );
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
