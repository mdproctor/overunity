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

      if (path === '/storage/health-score' && request.method === 'GET') {
        return handleQueryHealthScore(url, env);
      }

      if (path === '/storage/dora-metrics' && request.method === 'GET') {
        return handleQueryDoraMetrics(url, env);
      }

      const buildDetailMatch = path.match(/^\/storage\/build\/(\d+)$/);
      if (buildDetailMatch && request.method === 'GET') {
        return handleQueryBuildDetail(url, env);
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

  const core = [
    { sql: 'BEGIN' },
    { sql: 'DELETE FROM test_results WHERE run_id = ?', args: [data.run_id] },
    { sql: 'DELETE FROM heal_events WHERE run_id = ?', args: [data.run_id] },
    { sql: 'DELETE FROM phases WHERE run_id = ?', args: [data.run_id] },
    { sql: 'DELETE FROM builds WHERE run_id = ?', args: [data.run_id] },
    {
      sql: `INSERT INTO builds (run_id, repo, "commit", branch, started, finished, duration_s, conclusion, build_mode, failure_class, total_tests, total_failed, total_flaky, total_heals, health_score, queue_time, setup_time, build_time, test_time, artifact_time) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      args: [
        data.run_id, data.repo, data.commit, data.branch,
        data.started, data.finished, data.duration_s, data.conclusion,
        data.build_mode || null, data.failure_class || null,
        data.total_tests || 0, data.total_failed || 0,
        data.total_flaky || 0, data.total_heals || 0,
        data.health_score ?? null, data.queue_time ?? null,
        data.setup_time ?? null, data.build_time ?? null,
        data.test_time ?? null, data.artifact_time ?? null,
      ],
    },
  ];

  for (const phase of (data.phases || [])) {
    core.push({
      sql: `INSERT INTO phases (run_id, name, level, status, duration_s, failure_class, tests_run, tests_failed, tests_flaky, build_time, test_time) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      args: [
        data.run_id, phase.name, phase.level ?? null,
        phase.status, phase.duration_s || 0,
        phase.failure_class || null,
        phase.tests_run || 0, phase.tests_failed || 0,
        phase.tests_flaky || 0,
        phase.build_time ?? null, phase.test_time ?? null,
      ],
    });
  }

  core.push({ sql: 'COMMIT' });
  await tursoExecute(env, core);

  const testStmts = [];
  for (const phase of (data.phases || [])) {
    for (const tr of (phase.test_results || [])) {
      testStmts.push({
        sql: `INSERT INTO test_results (run_id, phase, test_name, test_class, status, duration_ms, is_flaky, failure_message) VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
        args: [
          data.run_id, phase.name, tr.test_name,
          tr.test_class || null, tr.status,
          tr.duration_ms ?? null,
          tr.status === 'flaky' ? 1 : (tr.is_flaky ? 1 : 0),
          tr.failure_message || null,
        ],
      });
    }
  }

  for (let i = 0; i < testStmts.length; i += 900) {
    const batch = testStmts.slice(i, i + 900);
    await tursoExecute(env, batch);
  }

  const healStmts = [];
  for (const he of (data.heal_events || [])) {
    healStmts.push({
      sql: `INSERT INTO heal_events (run_id, phase, error_class, detected, pattern_matched, remedy, remedy_attempted, remedy_succeeded, detect_time_ms, repair_time_ms, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      args: [
        data.run_id, he.phase, he.error_class,
        he.detected ?? 1, he.pattern_matched || null,
        he.remedy || null, he.remedy_attempted ?? 0,
        he.remedy_succeeded ?? 0,
        he.detect_time_ms ?? null, he.repair_time_ms ?? null,
        he.ts || null,
      ],
    });
  }

  for (const phase of (data.phases || [])) {
    for (const tr of (phase.test_results || [])) {
      if (tr.status === 'flaky' || tr.is_flaky) {
        healStmts.push({
          sql: `INSERT INTO flaky_tests (test_name, test_class, flake_count, last_seen) VALUES (?, ?, 1, ?) ON CONFLICT(test_name) DO UPDATE SET flake_count = flake_count + 1, last_seen = ?, test_class = COALESCE(?, test_class)`,
          args: [tr.test_name, tr.test_class || null, data.started, data.started, tr.test_class || null],
        });
      }
    }
  }

  if (healStmts.length > 0) {
    await tursoExecute(env, healStmts);
  }

  return jsonResponse({ ok: true, phases: (data.phases || []).length });
}

async function handleQueryBuilds(url, env) {
  const since = url.searchParams.get('since') || '1970-01-01T00:00:00Z';
  const limit = parseInt(url.searchParams.get('limit') || '50');
  await ensureTables(env);

  const result = await tursoQuery(env, {
    sql: `SELECT run_id, repo, "commit", branch, started, duration_s, conclusion, failure_class, health_score, total_tests, total_failed, total_flaky, total_heals, build_time, test_time, (SELECT COUNT(*) FROM phases WHERE phases.run_id = builds.run_id) as phase_count FROM builds WHERE started >= ? ORDER BY started DESC LIMIT ?`,
    args: [since, limit],
  });

  return jsonResponse(result);
}

async function handleQueryBuildDetail(url, env) {
  const pathParts = url.pathname.split('/');
  const runId = parseInt(pathParts[pathParts.length - 1]);
  if (isNaN(runId)) {
    return jsonResponse({ error: 'Invalid run_id' }, 400);
  }
  await ensureTables(env);

  const buildResult = await tursoQuery(env, {
    sql: `SELECT run_id, repo, "commit", branch, started, finished, duration_s, conclusion, build_mode, total_tests, total_failed, total_flaky, total_heals, build_time, test_time FROM builds WHERE run_id = ?`,
    args: [runId],
  });
  if (!buildResult.length) {
    return new Response('Not found', { status: 404, headers: corsHeaders() });
  }
  const build = buildResult[0];

  const phasesResult = await tursoQuery(env, {
    sql: `SELECT name, level, status, duration_s, tests_run, tests_failed, tests_flaky, build_time, test_time FROM phases WHERE run_id = ? ORDER BY level ASC, name ASC`,
    args: [runId],
  });

  const failedResult = await tursoQuery(env, {
    sql: `SELECT phase, test_name FROM test_results WHERE run_id = ? AND status = 'failed'`,
    args: [runId],
  });

  const flakyResult = await tursoQuery(env, {
    sql: `SELECT phase, test_name FROM test_results WHERE run_id = ? AND is_flaky = 1`,
    args: [runId],
  });

  const healResult = await tursoQuery(env, {
    sql: `SELECT phase, error_class, remedy_attempted, remedy_succeeded FROM heal_events WHERE run_id = ?`,
    args: [runId],
  });

  const failedByPhase = {};
  for (const r of failedResult) {
    if (!failedByPhase[r.phase]) failedByPhase[r.phase] = [];
    failedByPhase[r.phase].push(r.test_name);
  }
  const flakyByPhase = {};
  for (const r of flakyResult) {
    if (!flakyByPhase[r.phase]) flakyByPhase[r.phase] = [];
    flakyByPhase[r.phase].push(r.test_name);
  }

  const phases = phasesResult.map(p => ({
    ...p,
    failed_tests: failedByPhase[p.name] || [],
    flaky_tests: flakyByPhase[p.name] || [],
  }));

  return jsonResponse({ ...build, phases, heal_events: healResult });
}

async function handleQueryFlakyTests(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '30');
  const since = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const flakyResult = await tursoQuery(env, {
    sql: `SELECT ft.test_name, ft.test_class, ft.flake_count, ft.last_seen, COUNT(DISTINCT tr.run_id) as appearances FROM flaky_tests ft LEFT JOIN test_results tr ON ft.test_name = tr.test_name AND tr.run_id IN (SELECT run_id FROM builds WHERE started >= ?) WHERE ft.last_seen >= ? GROUP BY ft.test_name ORDER BY ft.flake_count DESC LIMIT 50`,
    args: [since, since],
  });

  if (!flakyResult.length) {
    return jsonResponse([]);
  }

  const testNames = flakyResult.map(r => r.test_name);
  const placeholders = testNames.map(() => '?').join(',');
  const historyResult = await tursoQuery(env, {
    sql: `SELECT tr.test_name, b.run_id, b.started, tr.is_flaky FROM test_results tr JOIN builds b ON tr.run_id = b.run_id WHERE tr.test_name IN (${placeholders}) AND b.started >= ? ORDER BY b.started ASC`,
    args: [...testNames, since],
  });

  const historyByTest = {};
  for (const row of historyResult) {
    if (!historyByTest[row.test_name]) historyByTest[row.test_name] = [];
    historyByTest[row.test_name].push(row.is_flaky ? 1 : 0);
  }

  const enriched = flakyResult.map(ft => {
    const appearances = ft.appearances || 0;
    const flakeRate = appearances > 0
      ? Math.round((ft.flake_count / appearances) * 1000) / 1000
      : ft.flake_count;
    const flakiness_score = Math.round(flakeRate * appearances * 10) / 10;
    const history = (historyByTest[ft.test_name] || []).slice(-20);

    return {
      test_name: ft.test_name,
      test_class: ft.test_class,
      flake_count: ft.flake_count,
      appearances,
      flake_rate: flakeRate,
      flakiness_score,
      last_seen: ft.last_seen,
      quarantine: flakeRate > 0.20,
      history,
    };
  });

  enriched.sort((a, b) => b.flakiness_score - a.flakiness_score);
  return jsonResponse(enriched);
}

const ESCALATION_SUGGESTIONS = {
  corrupt_jar: 'Consider clearing your local Maven/Gradle cache',
  cdn_resolution: 'CDN may be down — check Maven Central status',
  network: 'Check GitHub Actions runner connectivity',
  oom: 'Consider increasing runner memory or reducing parallel forks',
  disk_full: 'Consider clearing build output directories or using a larger runner',
  lock_contention: 'Check for concurrent builds sharing the same workspace',
  tls_certificate: 'Check corporate proxy or runner TLS configuration',
  rate_limited: 'Reduce build concurrency or add API token rotation',
  docker_failure: 'Check Docker daemon health and available disk space',
  git_corruption: 'Consider a fresh clone of the repository',
  corrupt_jandex: 'Consider clearing Jandex indexes from your local cache',
};

async function handleQueryHealStats(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '30');
  const threshold = parseFloat(url.searchParams.get('threshold') || '0.7');
  const consec = parseInt(url.searchParams.get('consec') || '3');
  const since = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const rateResult = await tursoQuery(env, {
    sql: `SELECT error_class, COUNT(*) as total, SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) as repaired, CAST(SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) AS REAL) / COUNT(*) as repair_rate, SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) as retry_success, CASE WHEN SUM(CASE WHEN remedy_attempted = 1 THEN 1 ELSE 0 END) > 0 THEN CAST(SUM(CASE WHEN remedy_succeeded = 1 THEN 1 ELSE 0 END) AS REAL) / SUM(CASE WHEN remedy_attempted = 1 THEN 1 ELSE 0 END) ELSE 0 END as retry_success_rate FROM heal_events WHERE remedy_attempted = 1 AND run_id IN (SELECT run_id FROM builds WHERE started >= ?) GROUP BY error_class ORDER BY total DESC`,
    args: [since],
  });

  const results = [];
  for (const row of rateResult) {
    let consecutiveFailures = 0;
    if (row.total > 0) {
      const streakResult = await tursoQuery(env, {
        sql: `SELECT COUNT(*) as streak FROM heal_events WHERE error_class = ? AND remedy_attempted = 1 AND remedy_succeeded = 0 AND run_id IN (SELECT run_id FROM builds WHERE started >= ?) AND id > COALESCE((SELECT MAX(id) FROM heal_events WHERE error_class = ? AND remedy_attempted = 1 AND remedy_succeeded = 1 AND run_id IN (SELECT run_id FROM builds WHERE started >= ?)), 0)`,
        args: [row.error_class, since, row.error_class, since],
      });
      consecutiveFailures = streakResult[0]?.streak || 0;
    }

    let warning = null;
    if (row.repair_rate < threshold) {
      warning = { trigger: 'rate', suggestion: ESCALATION_SUGGESTIONS[row.error_class] || null };
    } else if (consecutiveFailures >= consec) {
      warning = { trigger: 'consecutive', suggestion: ESCALATION_SUGGESTIONS[row.error_class] || null };
    }

    results.push({
      error_class: row.error_class,
      total: row.total,
      repaired: row.repaired,
      repair_rate: row.repair_rate,
      retry_success: row.retry_success,
      retry_success_rate: row.retry_success_rate,
      consecutive_failures: consecutiveFailures,
      warning,
    });
  }

  const dailyResult = await tursoQuery(env, {
    sql: `SELECT he.error_class, SUBSTR(b.started, 1, 10) as date, COUNT(*) as total, SUM(CASE WHEN he.remedy_succeeded = 1 THEN 1 ELSE 0 END) as repaired FROM heal_events he JOIN builds b ON he.run_id = b.run_id WHERE he.remedy_attempted = 1 AND b.started >= ? GROUP BY he.error_class, SUBSTR(b.started, 1, 10) ORDER BY he.error_class, date`,
    args: [since],
  });

  const dailyMap = {};
  for (const row of dailyResult) {
    if (!dailyMap[row.error_class]) dailyMap[row.error_class] = [];
    dailyMap[row.error_class].push({
      date: row.date,
      total: row.total,
      repaired: row.repaired,
      repair_rate: row.total > 0 ? Math.round((row.repaired / row.total) * 1000) / 1000 : 0,
    });
  }

  for (const r of results) {
    r.daily = dailyMap[r.error_class] || [];
  }

  return jsonResponse(results);
}

async function handleQueryHealthScore(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '7');
  const doubleWindow = windowDays * 2;
  const since = new Date(Date.now() - doubleWindow * 86400000).toISOString();
  const midpoint = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const DEFAULT_WEIGHTS = {
    pass_rate: 0.4, heal_effectiveness: 0.25,
    time_stability: 0.2, flaky_rate: 0.15
  };
  let weights = DEFAULT_WEIGHTS;
  const wParam = url.searchParams.get('weights');
  if (wParam) {
    try { weights = JSON.parse(wParam); } catch (_) {}
  }

  const buildsResult = await tursoQuery(env, {
    sql: `SELECT run_id, conclusion, total_tests, total_failed, total_flaky, duration_s, started FROM builds WHERE started >= ? AND conclusion != 'cancelled' ORDER BY started ASC`,
    args: [since],
  });

  const healResult = await tursoQuery(env, {
    sql: `SELECT run_id, remedy_succeeded FROM heal_events WHERE run_id IN (SELECT run_id FROM builds WHERE started >= ? AND conclusion != 'cancelled')`,
    args: [since],
  });

  if (!buildsResult.length) {
    return jsonResponse({
      score: null, components: {}, weights, build_count: 0,
      daily: [], thresholds: { green: 80, yellow: 60 }
    });
  }

  const currentBuilds = buildsResult.filter(b => b.started >= midpoint);

  function computeScore(builds, heals) {
    const totalTests = builds.reduce((s, b) => s + (b.total_tests || 0), 0);
    const totalFailed = builds.reduce((s, b) => s + (b.total_failed || 0), 0);
    const totalFlaky = builds.reduce((s, b) => s + (b.total_flaky || 0), 0);
    const durations = builds.map(b => b.duration_s).filter(d => d != null && d > 0);

    const passRate = totalTests === 0 ? 1.0 : 1.0 - (totalFailed / totalTests);
    const flakyRate = totalTests === 0 ? 0.0 : totalFlaky / totalTests;

    let healEff = null;
    if (heals.length > 0) {
      const succeeded = heals.filter(h => h.remedy_succeeded === 1).length;
      healEff = succeeded / heals.length;
    }

    let timeStab = 1.0;
    if (durations.length >= 2) {
      const mean = durations.reduce((a, b) => a + b, 0) / durations.length;
      const variance = durations.reduce((s, d) => s + (d - mean) ** 2, 0) / durations.length;
      const cv = mean > 0 ? Math.sqrt(variance) / mean : 0;
      timeStab = 1.0 - Math.min(cv, 1.0);
    }

    const activeWeights = { ...weights };
    if (healEff === null) {
      const redistribute = activeWeights.heal_effectiveness || 0;
      delete activeWeights.heal_effectiveness;
      const totalRemaining = Object.values(activeWeights).reduce((a, b) => a + b, 0);
      if (totalRemaining > 0) {
        for (const k of Object.keys(activeWeights)) {
          activeWeights[k] *= (1.0 + redistribute / totalRemaining);
        }
      }
      healEff = 1.0;
    }

    const components = {
      pass_rate: Math.round(passRate * 10000) / 10000,
      heal_effectiveness: Math.round(healEff * 10000) / 10000,
      time_stability: Math.round(timeStab * 10000) / 10000,
      flaky_rate: Math.round(flakyRate * 10000) / 10000,
    };

    const raw = (activeWeights.pass_rate || 0) * passRate
      + (activeWeights.heal_effectiveness || 0) * healEff
      + (activeWeights.time_stability || 0) * timeStab
      + (activeWeights.flaky_rate || 0) * (1 - flakyRate);
    const score = Math.max(0, Math.min(100, Math.round(100 * raw)));

    return { score, components, build_count: builds.length };
  }

  const overall = computeScore(currentBuilds.length > 0 ? currentBuilds : buildsResult, healResult);

  const byDate = {};
  for (const b of buildsResult) {
    const date = b.started.slice(0, 10);
    if (!byDate[date]) byDate[date] = [];
    byDate[date].push(b);
  }
  const daily = Object.entries(byDate)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, builds]) => {
      const runIds = new Set(builds.map(b => b.run_id));
      const dayHeals = healResult.filter(h => runIds.has(h.run_id));
      const { score } = computeScore(builds, dayHeals);
      return { date, score, build_count: builds.length };
    });

  return jsonResponse({
    score: overall.score,
    components: overall.components,
    weights,
    build_count: overall.build_count,
    daily,
    thresholds: { green: 80, yellow: 60 },
  });
}

async function handleQueryDoraMetrics(url, env) {
  const windowDays = parseInt(url.searchParams.get('window_days') || '7');
  const doubleWindow = windowDays * 2;
  const since = new Date(Date.now() - doubleWindow * 86400000).toISOString();
  const midpoint = new Date(Date.now() - windowDays * 86400000).toISOString();
  await ensureTables(env);

  const buildsResult = await tursoQuery(env, {
    sql: `SELECT run_id, started, finished, duration_s, conclusion FROM builds WHERE started >= ? AND conclusion != 'cancelled' ORDER BY started ASC`,
    args: [since],
  });

  const emptyMetrics = { window_days: windowDays, build_frequency: 0, lead_time_s: null, failure_rate: 0, mttr_s: null, build_count: 0, failure_count: 0, recovery_count: 0 };
  if (!buildsResult.length) {
    return jsonResponse({ current: emptyMetrics, previous: { ...emptyMetrics }, daily: [] });
  }

  function computeMetrics(builds, days) {
    if (!builds.length) {
      return { window_days: days, build_frequency: 0, lead_time_s: null, failure_rate: 0, mttr_s: null, build_count: 0, failure_count: 0, recovery_count: 0 };
    }
    const freq = Math.round((builds.length / days) * 10) / 10;
    const successes = builds.filter(b => b.conclusion === 'success');
    const leadTime = successes.length > 0
      ? Math.round(successes.reduce((s, b) => s + (b.duration_s || 0), 0) / successes.length)
      : null;
    const failures = builds.filter(b => b.conclusion === 'failure');
    const failRate = builds.length > 0
      ? Math.round((failures.length / builds.length) * 100) / 100
      : 0;

    let mttrPairs = [];
    let inFailure = false;
    let failureStart = null;
    for (const b of builds) {
      if (b.conclusion === 'failure' && !inFailure) {
        inFailure = true;
        failureStart = b.started;
      } else if (b.conclusion === 'success' && inFailure) {
        inFailure = false;
        const fs = new Date(failureStart).getTime();
        const fe = new Date(b.finished).getTime();
        mttrPairs.push(Math.round((fe - fs) / 1000));
      }
    }
    const mttr = mttrPairs.length > 0
      ? Math.round(mttrPairs.reduce((a, b) => a + b, 0) / mttrPairs.length)
      : null;

    return {
      window_days: days, build_frequency: freq, lead_time_s: leadTime,
      failure_rate: failRate, mttr_s: mttr, build_count: builds.length,
      failure_count: failures.length, recovery_count: mttrPairs.length,
    };
  }

  const currentBuilds = buildsResult.filter(b => b.started >= midpoint);
  const previousBuilds = buildsResult.filter(b => b.started < midpoint);

  const byDate = {};
  for (const b of buildsResult) {
    const date = b.started.slice(0, 10);
    if (!byDate[date]) byDate[date] = { date, builds: 0, avg_duration_s: 0, failures: 0, _durations: [] };
    byDate[date].builds++;
    byDate[date]._durations.push(b.duration_s || 0);
    if (b.conclusion === 'failure') byDate[date].failures++;
  }
  const daily = Object.values(byDate)
    .sort((a, b) => a.date.localeCompare(b.date))
    .map(d => {
      d.avg_duration_s = Math.round(d._durations.reduce((a, b) => a + b, 0) / d._durations.length);
      delete d._durations;
      return d;
    });

  return jsonResponse({
    current: computeMetrics(currentBuilds, windowDays),
    previous: computeMetrics(previousBuilds, windowDays),
    daily,
  });
}

let tablesCreated = false;

async function ensureTables(env) {
  if (tablesCreated) return;

  const checkResult = await tursoExecute(env, [
    { sql: "SELECT name FROM sqlite_master WHERE type='table' AND name='test_failures'" },
  ]);
  const hasOldTable = checkResult.results?.[0]?.response?.result?.rows?.length > 0;

  const ddl = [];
  if (hasOldTable) {
    ddl.push({ sql: 'DROP TABLE IF EXISTS test_failures' });
  }
  ddl.push(
    { sql: `CREATE TABLE IF NOT EXISTS builds (run_id INTEGER PRIMARY KEY, repo TEXT NOT NULL, "commit" TEXT NOT NULL, branch TEXT NOT NULL, started TEXT NOT NULL, finished TEXT NOT NULL, duration_s REAL, conclusion TEXT NOT NULL, build_mode TEXT, failure_class TEXT, total_tests INTEGER, total_failed INTEGER, total_flaky INTEGER, total_heals INTEGER, health_score REAL, queue_time REAL, setup_time REAL, build_time REAL, test_time REAL, artifact_time REAL)` },
    { sql: `CREATE TABLE IF NOT EXISTS phases (run_id INTEGER NOT NULL REFERENCES builds(run_id), name TEXT NOT NULL, level INTEGER, status TEXT NOT NULL, duration_s REAL, failure_class TEXT, tests_run INTEGER, tests_failed INTEGER, tests_flaky INTEGER, build_time REAL, test_time REAL, PRIMARY KEY (run_id, name))` },
    { sql: `CREATE TABLE IF NOT EXISTS test_results (run_id INTEGER NOT NULL, phase TEXT NOT NULL, test_name TEXT NOT NULL, test_class TEXT, status TEXT NOT NULL, duration_ms INTEGER, is_flaky INTEGER NOT NULL DEFAULT 0, failure_message TEXT, PRIMARY KEY (run_id, phase, test_name))` },
    { sql: `CREATE TABLE IF NOT EXISTS heal_events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, phase TEXT NOT NULL, error_class TEXT NOT NULL, detected INTEGER NOT NULL DEFAULT 1, pattern_matched TEXT, remedy TEXT, remedy_attempted INTEGER NOT NULL DEFAULT 0, remedy_succeeded INTEGER NOT NULL DEFAULT 0, detect_time_ms INTEGER, repair_time_ms INTEGER, ts TEXT)` },
    { sql: `CREATE TABLE IF NOT EXISTS flaky_tests (test_name TEXT PRIMARY KEY, test_class TEXT, flake_count INTEGER NOT NULL DEFAULT 0, last_seen TEXT)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_builds_started ON builds(started)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_builds_repo ON builds(repo)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_phases_run_id ON phases(run_id)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_test_results_run_phase ON test_results(run_id, phase)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_test_results_name ON test_results(test_name)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_heal_events_run_id ON heal_events(run_id)` },
    { sql: `CREATE INDEX IF NOT EXISTS idx_heal_events_class ON heal_events(error_class)` },
  );
  await tursoExecute(env, ddl);
  tablesCreated = true;
}

async function tursoExecute(env, stmts) {
  try {
    return await tursoExecuteRaw(env, stmts);
  } catch (e) {
    if (e.message && (e.message.includes('archived') || e.message.includes('ARCHIVED'))) {
      await unarchiveDatabase(env);
      return await tursoExecuteRaw(env, stmts);
    }
    throw e;
  }
}

async function unarchiveDatabase(env) {
  const resp = await fetch(
    `https://api.turso.tech/v1/organizations/${env.TURSO_ORG}/databases/${env.TURSO_DB_NAME}/unarchive`,
    {
      method: 'POST',
      headers: { 'Authorization': `Bearer ${env.TURSO_PLATFORM_TOKEN}` },
    }
  );
  if (!resp.ok) {
    throw new Error(`Unarchive failed: ${resp.status}`);
  }
  for (let i = 0; i < 4; i++) {
    await new Promise(r => setTimeout(r, 2000 * Math.pow(2, i)));
    try {
      await tursoExecuteRaw(env, [{ sql: 'SELECT 1' }]);
      return;
    } catch (_) {}
  }
  throw new Error('Database did not become available after unarchive');
}

async function tursoExecuteRaw(env, stmts) {
  const resp = await fetch(`${env.TURSO_URL}/v3/pipeline`, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${env.TURSO_AUTH_TOKEN}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      requests: stmts.map(s => ({
        type: 'execute',
        stmt: {
          sql: s.sql,
          args: (s.args || []).map(a => ({
            type: a === null || a === undefined ? 'null'
                : typeof a === 'number' ? (Number.isInteger(a) ? 'integer' : 'float')
                : 'text',
            value: a === null || a === undefined ? null : String(a),
          })),
        },
      })).concat([{ type: 'close' }]),
    }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`Turso error ${resp.status}: ${text}`);
  }

  return resp.json();
}

const COMPUTED_INT_COLS = new Set([
  'phase_count', 'total', 'repaired', 'retry_success', 'streak',
]);
const COMPUTED_FLOAT_COLS = new Set([
  'repair_rate', 'retry_success_rate', 'flake_rate',
]);

async function tursoQuery(env, stmt) {
  const resp = await tursoExecute(env, [stmt]);
  const result = resp.results?.[0]?.response?.result;
  if (!result) return [];

  const cols = result.cols.map(c => ({ name: c.name, type: c.decltype }));
  return result.rows.map(row =>
    Object.fromEntries(cols.map((col, i) => {
      const val = row[i]?.value;
      if (val === null || val === undefined) return [col.name, null];
      if (col.type === 'INTEGER') return [col.name, parseInt(val)];
      if (col.type === 'REAL') return [col.name, parseFloat(val)];
      if (COMPUTED_INT_COLS.has(col.name)) return [col.name, parseInt(val)];
      if (COMPUTED_FLOAT_COLS.has(col.name)) return [col.name, parseFloat(val)];
      return [col.name, val];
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
