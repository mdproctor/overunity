/**
 * Turso worker SQL schema and query tests (TDD).
 *
 * Verifies that all SQL statements in the Turso worker are syntactically valid
 * and that reserved words (like 'commit') are properly quoted.
 *
 * Run: node tests/test-turso-worker.mjs
 */

import { readFileSync } from 'fs';
import { join, dirname } from 'path';
import { fileURLToPath } from 'url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const src = readFileSync(join(__dirname, '../scripts/backends/turso/worker/src/index.js'), 'utf8');

let passed = 0;
let failed = 0;

function test(name, fn) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (e) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${e.message}`);
    failed++;
  }
}

function assert(condition, msg) {
  if (!condition) throw new Error(msg || 'assertion failed');
}

// ── Reserved word quoting ────────────────────────────────────────────────────

console.log('\nReserved word quoting:');

test('"commit" is always double-quoted in SQL — not bare unquoted', () => {
  // Extract all SQL strings from the source
  const sqlStrings = [...src.matchAll(/`([^`]+)`/g)].map(m => m[1])
    .filter(s => s.trim().toUpperCase().startsWith('SELECT') ||
                 s.trim().toUpperCase().startsWith('INSERT') ||
                 s.trim().toUpperCase().startsWith('CREATE') ||
                 s.trim().toUpperCase().startsWith('UPDATE') ||
                 s.trim().toUpperCase().startsWith('DELETE'));

  for (const sql of sqlStrings) {
    // A bare unquoted 'commit' as a column name (not at start of statement,
    // not inside quotes) is a bug. Look for ', commit,' or '(commit,' etc.
    const bareCommitPattern = /(?:,|\()\s*commit\s*(?:,|\)|TEXT|INTEGER)/i;
    assert(
      !bareCommitPattern.test(sql),
      `Found unquoted 'commit' column in SQL: ${sql.slice(0, 100)}`
    );
  }
});

test('"commit" column uses double-quotes in CREATE TABLE builds', () => {
  assert(
    src.includes('"commit" TEXT NOT NULL'),
    'builds table schema must quote "commit" column'
  );
});

test('"commit" column uses double-quotes in INSERT INTO builds', () => {
  assert(
    src.includes('"commit", branch'),
    'INSERT INTO builds must quote "commit" column'
  );
});

test('"commit" column uses double-quotes in SELECT from builds', () => {
  const selectBuildsCount = (src.match(/"commit", branch/g) || []).length;
  assert(selectBuildsCount >= 2, `Expected at least 2 occurrences of quoted "commit" in SELECT, got ${selectBuildsCount}`);
});

// ── Schema consistency ───────────────────────────────────────────────────────

console.log('\nSchema consistency:');

test('builds table is created before phases (FK dependency order)', () => {
  const buildsIdx = src.indexOf('CREATE TABLE IF NOT EXISTS builds');
  const phasesIdx = src.indexOf('CREATE TABLE IF NOT EXISTS phases');
  assert(buildsIdx < phasesIdx, 'builds must be created before phases');
});

test('ensureTables creates all required tables', () => {
  const requiredTables = ['builds', 'phases', 'test_results', 'heal_events', 'flaky_tests'];
  for (const table of requiredTables) {
    assert(
      src.includes(`CREATE TABLE IF NOT EXISTS ${table}`),
      `Missing CREATE TABLE for ${table}`
    );
  }
});

test('handleFlush uses a transaction (BEGIN...COMMIT)', () => {
  assert(src.includes("{ sql: 'BEGIN' }"), 'handleFlush must BEGIN a transaction');
  assert(src.includes("{ sql: 'COMMIT' }"), 'handleFlush must COMMIT the transaction');
});

// ── Auth ─────────────────────────────────────────────────────────────────────

console.log('\nAuth:');

test('handleFlush checks WRITE_TOKEN before processing', () => {
  const flushFn = src.slice(src.indexOf('async function handleFlush'), src.indexOf('async function handleQueryBuilds'));
  const tokenCheckIdx = flushFn.indexOf('WRITE_TOKEN');
  const dataProcessIdx = flushFn.indexOf('data.run_id');
  assert(tokenCheckIdx < dataProcessIdx, 'Token check must come before data processing');
});

test('read endpoints do not require auth', () => {
  // handleQueryBuilds, handleQueryFlakyTests, etc. should not reference WRITE_TOKEN
  for (const fn of ['handleQueryBuilds', 'handleQueryFlakyTests', 'handleQueryHealStats', 'handleQueryHealthScore', 'handleQueryDoraMetrics']) {
    const start = src.indexOf(`async function ${fn}`);
    const end = src.indexOf('async function ', start + 1);
    const fnBody = src.slice(start, end > start ? end : undefined);
    assert(
      !fnBody.includes('WRITE_TOKEN'),
      `${fn} should not check WRITE_TOKEN (read endpoints are unauthenticated)`
    );
  }
});

// ── Pipeline format ──────────────────────────────────────────────────────────

console.log('\nPipeline format:');

test('tursoExecuteRaw appends {type: close} to every pipeline call', () => {
  assert(
    src.includes("{ type: 'close' }"),
    'Pipeline must end with {type: "close"}'
  );
});

test('tursoExecuteRaw throws on HTTP non-OK response', () => {
  assert(
    src.includes('throw new Error(`Turso error ${resp.status}'),
    'tursoExecuteRaw must throw on non-OK HTTP response'
  );
});

// ── Summary ──────────────────────────────────────────────────────────────────

console.log(`\n${passed + failed} tests: ${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
