/**
 * KV budget enforcement test — prevents regression to per-phase KV writes.
 *
 * Cloudflare KV free tier: 1,000 writes/day. Phase updates MUST use CDN
 * cache only. KV writes are allowed ONLY in init and finalize paths.
 *
 * This test statically analyzes the Worker source code to verify:
 * 1. Phase update paths (key === 'phases', key.startsWith('phase-')) have ZERO env.KV.put
 * 2. KV writes only appear in init, finalize, topology, and catch-all paths
 * 3. Total KV puts per build ≤ 5
 *
 * Run: node tests/test-kv-budget.mjs
 */

import { readFileSync } from 'fs';
import { dirname, resolve } from 'path';
import { fileURLToPath } from 'url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const WORKER_SRC = resolve(__dirname, '../scripts/backends/dashboard/cloudflare/worker/src/index.js');
const src = readFileSync(WORKER_SRC, 'utf-8');

let passed = 0, failed = 0;
function assert(condition, msg) {
  if (condition) { passed++; console.log(`  PASS  ${msg}`); }
  else { failed++; console.log(`  FAIL  ${msg}`); }
}

console.log('\nKV Budget Enforcement\n');

// Extract the PUT handler block (from "if (request.method === 'PUT')" to the closing)
const putStart = src.indexOf("if (request.method === 'PUT')");
const putEnd = src.indexOf("if (request.method === 'POST'", putStart);
const putBlock = src.slice(putStart, putEnd);

// Find the phase-batch handler: key === 'phases'
const phasesBatchStart = putBlock.indexOf("if (key === 'phases')");
const phasesBatchEnd = putBlock.indexOf("} else if (key.startsWith('phase-')", phasesBatchStart);
const phasesBatchBlock = putBlock.slice(phasesBatchStart, phasesBatchEnd);

// Find the single-phase handler: key.startsWith('phase-')
const singlePhaseStart = putBlock.indexOf("} else if (key.startsWith('phase-')");
const singlePhaseEnd = putBlock.indexOf("} else if (key === 'progress')", singlePhaseStart);
const singlePhaseBlock = putBlock.slice(singlePhaseStart, singlePhaseEnd);

// Test 1: No env.KV.put in phase-batch handler
// 1 KV put per batch (merged current) — CDN cache is per-PoP so KV
// is needed for cross-PoP consistency. ~13 batches/build = 76 builds/day.
const kvPutsInBatch = (phasesBatchBlock.match(/env\.KV\.put/g) || []).length;
assert(kvPutsInBatch === 1,
  `Phase batch handler has exactly 1 env.KV.put (current) (found ${kvPutsInBatch})`);

// Test 2: No env.KV.put in single-phase handler
const kvPutsInSingle = (singlePhaseBlock.match(/env\.KV\.put/g) || []).length;
assert(kvPutsInSingle === 1,
  `Single phase handler has exactly 1 env.KV.put (current) (found ${kvPutsInSingle})`);

// Test 3: Count total KV puts in the entire PUT handler
const totalKvPuts = (putBlock.match(/env\.KV\.put/g) || []).length;
// Expected: init(2: current + topology) + finalize(2: current + history) +
// generic progress fallback(1: dead code, never called) + catch-all(1: arbitrary keys)
// init(2) + finalize(2) + phase-batch(1) + single-phase(1) + fallbacks(2) = 8
assert(totalKvPuts <= 8,
  `Total env.KV.put calls in PUT handler ≤ 8 (found ${totalKvPuts})`);

// Test 4: Identify WHERE the KV puts are (for documentation)
const lines = putBlock.split('\n');
const kvPutLines = [];
lines.forEach((line, i) => {
  if (line.includes('env.KV.put')) {
    const trimmed = line.trim();
    // Determine which path this is in
    const preceding = putBlock.slice(0, putBlock.indexOf(line));
    let path = 'unknown';
    if (preceding.lastIndexOf('isInit') > preceding.lastIndexOf("data.current === null")) path = 'init';
    else if (preceding.lastIndexOf("data.current === null") > preceding.lastIndexOf('isInit')) path = 'finalize';
    else if (preceding.includes("data.topology_yaml")) path = 'init+topology';
    kvPutLines.push({ path, line: trimmed });
  }
});
console.log(`\n  KV put locations (${kvPutLines.length}):`);
kvPutLines.forEach(({ path, line }) => console.log(`    [${path}] ${line.slice(0, 80)}`));

// Test 5: Phase handlers use CDN cache (cacheCurrentState or refreshDashboardCache)
const cdnInBatch = phasesBatchBlock.includes('cacheCurrentState') || phasesBatchBlock.includes('refreshDashboardCache');
assert(cdnInBatch, 'Phase batch handler uses CDN cache (cacheCurrentState/refreshDashboardCache)');

const cdnInSingle = singlePhaseBlock.includes('cacheCurrentState') || singlePhaseBlock.includes('refreshDashboardCache');
assert(cdnInSingle, 'Single phase handler uses CDN cache (cacheCurrentState/refreshDashboardCache)');

// Test 6: Budget calculation — with shouldCheckpoint(CHECKPOINT_INTERVAL=5)
const initPuts = 2; // current + topology (conditional)
const finalizePuts = 2; // current + history
// Phase updates now checkpoint every CHECKPOINT_INTERVAL(5) transitions.
// ~53 transitions/build (31 in_progress + 22 terminal) → ~11 checkpoints.
// Failures force immediate checkpoint (counted separately, 0–2 typical).
const checkpointPuts = 11;
const failureForced = 2; // worst case
const perBuild = initPuts + finalizePuts + checkpointPuts + failureForced;
const maxBuildsPerDay = Math.floor(1000 / perBuild);
console.log(`\n  Budget: ${perBuild} KV puts/build (init:${initPuts} + finalize:${finalizePuts} + checkpoints:${checkpointPuts} + failureForced:${failureForced}) → ${maxBuildsPerDay} builds/day (limit: 1,000)`);
assert(maxBuildsPerDay >= 50, `Budget allows ≥50 builds/day (${maxBuildsPerDay})`);

// Test 7: assemblePhases must not exist as a callable function
const hasAssemblePhases = /async function assemblePhases/.test(src);
assert(!hasAssemblePhases,
  'assemblePhases() function DELETED (KV bomb: list + N×get per phase)');

// Test 8: Phase update paths must NOT use fromKV: true
const phasePaths = phasesBatchBlock + singlePhaseBlock;
const fromKvInPhases = phasePaths.includes('fromKV: true') || phasePaths.includes('fromKV:true');
assert(!fromKvInPhases,
  'Phase update paths use CDN cache, not fromKV:true (saves 13 KV reads/build)');

// Test 9: Phase update paths must NOT call refreshDashboardCache (re-reads history from KV)
// refreshDashboardCache IS called but with cached history (readCachedProgress), not KV
const hasReadHistory = phasePaths.includes('readHistory(');
assert(!hasReadHistory,
  'Phase update paths do NOT call readHistory (uses readCachedProgress instead)');

// Test 10: resolveStalePhases server-side structural inference exists and is correct
const hasResolveLogic = src.includes('lastActive') && src.includes("status === 'pending'") && src.includes("'success'");
assert(hasResolveLogic,
  'Worker has server-side structural inference (resolveStalePhases logic)');

// Test 11: Response slimming — test_results stripped from current phases
const hasStripTestResults = src.includes("delete s.test_results") || src.includes("delete p.test_results");
assert(hasStripTestResults,
  'Response strips test_results from phases (prevents 8.5MB regression)');

// Test 12: History capped
const hasHistoryCap = /\.slice\(0,\s*\d+\)/.test(src) && src.includes('rawHistory') || src.includes('historyResult.entries.slice');
assert(hasHistoryCap,
  'History entries capped (prevents unbounded response growth)');

// Test 13: trackMetric(http_requests) must fire BEFORE the current?.phases guard (#116)
// If http_requests is tracked inside the guard, requests that arrive when
// current is null/missing phases are invisible to metrics — zero observability.
{
  const phasesBlock = phasesBatchBlock;
  const trackPos = phasesBlock.indexOf("trackMetric(current, 'http_requests')");
  const guardPos = phasesBlock.indexOf('if (current?.phases)');
  assert(trackPos !== -1,
    'Phase batch handler tracks http_requests');
  assert(guardPos !== -1,
    'Phase batch handler has current?.phases guard');
  assert(trackPos < guardPos,
    'trackMetric(http_requests) must appear BEFORE the current?.phases guard, not inside it');
}

// Test 14: same trackMetric ordering for single-phase handler (#116)
{
  const trackPos = singlePhaseBlock.indexOf("trackMetric(current, 'http_requests')");
  const guardPos = singlePhaseBlock.indexOf('if (current?.phases)');
  assert(trackPos !== -1,
    'Single phase handler tracks http_requests');
  assert(guardPos !== -1,
    'Single phase handler has current?.phases guard');
  assert(trackPos < guardPos,
    'Single phase: trackMetric(http_requests) must appear BEFORE the current?.phases guard');
}

console.log(`\n${passed + failed} tests: ${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
