/**
 * Dashboard rendering invariant tests (TDD).
 *
 * Tests the display-status computation extracted from phaseBox() in index.html.
 * Run: node tests/test-dashboard-invariants.mjs
 */

// ── Extract the core logic from phaseBox() ──────────────────────────
// This mirrors the display-status computation in index.html phaseBox().
// If the HTML logic changes, this must be updated to match.

function highestActiveLevelInPipeline(phases, pipeline) {
  if (!pipeline || !phases) return -1;
  const m = {};
  phases.forEach(p => m[p.name] = p);
  let highest = -1;
  pipeline.levels.forEach((lv, i) => {
    const names = [];
    if (lv.base) names.push(lv.base);
    (lv.stacks || []).forEach(s => {
      const nm = lv.names || {};
      if (Array.isArray(s)) s.forEach(n => names.push(nm[n] || n));
      else names.push(s.name || (s.repos && s.repos[0]));
    });
    if (names.some(n => { const ph = m[n]; return ph && (ph.status === 'in_progress' || ph.status === 'success' || ph.status === 'failure' || ph.status === 'testing'); })) highest = i;
  });
  return highest;
}

function computeDisplayStatus(phase, run, pipeline, allPhases) {
  let displayStatus = phase.status;

  // Concluded build: resolve stale statuses
  if (run && run.conclusion && (displayStatus === 'in_progress' || displayStatus === 'pending')) {
    displayStatus = 'success';
  }

  // Structural inference: if a later level has started, earlier pending phases must be success
  if (!run?.conclusion && pipeline && (displayStatus === 'pending' || displayStatus === 'in_progress')) {
    const myLevel = findPhaseLevelInPipeline(phase.name, pipeline);
    const activeLevel = highestActiveLevelInPipeline(allPhases || run?.phases || [], pipeline);
    if (myLevel >= 0 && activeLevel > myLevel && displayStatus === 'pending') {
      displayStatus = 'success';
    }
  }

  // Resume: prior levels show as verified
  const isResumed = run && run.resume_from;
  if (isResumed && pipeline) {
    const resumeLevelIdx = pipeline.levels.findIndex(lv => lv.id === run.resume_from);
    const phaseLevelIdx = findPhaseLevelInPipeline(phase.name, pipeline);
    const beforeResume = phaseLevelIdx >= 0 && resumeLevelIdx >= 0 && phaseLevelIdx < resumeLevelIdx;
    if (beforeResume && (phase.status === 'pending' || phase.status === 'success')) {
      displayStatus = 'verified';
    }
  }
  if (isResumed && phase.status === 'success' && phase.cached) {
    displayStatus = 'verified';
  }

  // Test status overlay
  if (phase.test_status && displayStatus === 'success') {
    displayStatus = phase.test_status === 'success' ? 'success' : 'failure';
  }

  return displayStatus;
}

function findPhaseLevelInPipeline(name, pipeline) {
  return pipeline.levels.findIndex(lv => {
    if (lv.base === name) return true;
    const nameMap = lv.names || {};
    return (lv.stacks || []).some(s => {
      if (Array.isArray(s)) return s.some(n => (nameMap[n] || n) === name || n === name);
      return (s.name || (s.repos && s.repos[0])) === name;
    });
  });
}

// ── Test infrastructure ─────────────────────────────────────────────

let passed = 0, failed = 0;
function assert(condition, msg) {
  if (condition) { passed++; process.stdout.write(`  PASS  ${msg}\n`); }
  else { failed++; process.stdout.write(`  FAIL  ${msg}\n`); }
}
function eq(actual, expected, msg) {
  assert(actual === expected, `${msg} (expected=${expected}, got=${actual})`);
}

// ── Test fixtures ───────────────────────────────────────────────────

const PIPELINE = {
  levels: [
    { id: 'L0', base: 'platform', stacks: [] },
    { id: 'L1', stacks: [['ledger', 'eidos'], ['worker', 'pages'], ['connectors']] },
    { id: 'L2', stacks: [['neocortex'], ['qhorus'], ['work']] },
    { id: 'L3', stacks: [['engine']] },
    { id: 'L4', stacks: [['langchain4j', 'workers'], ['claudony'], ['desiredstate'], ['ras'], ['agency']] },
    { id: 'L5', stacks: [['ops'], ['mosaic'], ['drafthouse']] },
    { id: 'L6', stacks: [['scaffold', 'fsitrading'], ['chat-app', 'clinical', 'openclaw'], ['iot'], ['quarkmind'], ['life'], ['devtown', 'aml', 'soc']] },
  ]
};

function phase(name, status, extra = {}) {
  return { name, status, ...extra };
}

// ── Invariant 1: L0 must not be brown if later levels are evaluating ──

process.stdout.write('\nInvariant 1: L0 resolved before later levels evaluate\n');

{
  // Scenario: L1 is running but L0 still shows in_progress
  const run = { conclusion: null }; // build still running
  const p = phase('platform', 'in_progress');
  const status = computeDisplayStatus(p, run, PIPELINE);
  // L0 in_progress is ONLY valid if no later level has started.
  // This invariant is checked at the pipeline level, not per-phase.
  // For now: verify in_progress is preserved when build is running (correct).
  eq(status, 'in_progress', 'L0 in_progress during active build is valid');
}

{
  // Scenario: build concluded but L0 never got updated
  const run = { conclusion: 'failure' };
  const p = phase('platform', 'in_progress');
  eq(computeDisplayStatus(p, run, PIPELINE, []),'success',
    'L0 in_progress resolves to success on concluded build');
}

{
  const run = { conclusion: 'failure' };
  const p = phase('platform', 'pending');
  eq(computeDisplayStatus(p, run, PIPELINE, []),'success',
    'L0 pending resolves to success on concluded build');
}

// ── Invariant 2: No brown/grey in a level if later levels evaluating ──

process.stdout.write('\nInvariant 2: Concluded build has no pending/in_progress phases\n');

{
  const run = { conclusion: 'success' };
  for (const st of ['pending', 'in_progress']) {
    const p = phase('connectors', st);
    eq(computeDisplayStatus(p, run, PIPELINE, []),'success',
      `L1 ${st} resolves to success on successful build`);
  }
}

{
  const run = { conclusion: 'failure' };
  const p = phase('qhorus', 'pending');
  eq(computeDisplayStatus(p, run, PIPELINE, []),'success',
    'L2 pending resolves to success on failed build');
}

// ── Invariant 3: Resume — prior levels show blue (verified) ──

process.stdout.write('\nInvariant 3: Resume prior levels show verified\n');

{
  const run = { resume_from: 'L4' };
  // L1 phase that was success in prior build
  const p = phase('connectors', 'success');
  eq(computeDisplayStatus(p, run, PIPELINE, []),'verified',
    'L1 success shows verified when resuming from L4');
}

{
  const run = { resume_from: 'L4' };
  // L0 platform
  const p = phase('platform', 'success');
  eq(computeDisplayStatus(p, run, PIPELINE, []),'verified',
    'L0 success shows verified when resuming from L4');
}

{
  const run = { resume_from: 'L4' };
  // L2 phase that was pending (never ran in prior build — still before resume)
  const p = phase('neocortex', 'pending');
  eq(computeDisplayStatus(p, run, PIPELINE, []),'verified',
    'L2 pending shows verified when resuming from L4');
}

{
  const run = { resume_from: 'L4' };
  // L4 phase — AT the resume level, not before
  const p = phase('agency', 'pending');
  eq(computeDisplayStatus(p, run, PIPELINE, []),'pending',
    'L4 pending stays pending when resuming FROM L4 (not before)');
}

{
  const run = { resume_from: 'L4' };
  // L5 phase — after resume level
  const p = phase('ops', 'pending');
  eq(computeDisplayStatus(p, run, PIPELINE, []),'pending',
    'L5 pending stays pending when resuming from L4');
}

// ── Invariant 4: Resume — cached modules in resume level show blue ──

process.stdout.write('\nInvariant 4: Resume cached modules show verified\n');

{
  const run = { resume_from: 'L5' };
  const p = phase('ops', 'success', { cached: true });
  eq(computeDisplayStatus(p, run, PIPELINE, []),'verified',
    'Cached success at resume level shows verified');
}

{
  const run = { resume_from: 'L5' };
  const p = phase('ops', 'success', { cached: false });
  eq(computeDisplayStatus(p, run, PIPELINE, []),'success',
    'Non-cached success at resume level stays success (freshly built)');
}

// ── Invariant 5: Concluded build — no stale phases ──

process.stdout.write('\nInvariant 5: All phases resolved on concluded build\n');

{
  const run = { conclusion: 'success' };
  const allPhases = [
    phase('platform', 'success'),
    phase('ledger', 'pending'),
    phase('connectors', 'in_progress'),
    phase('engine', 'success'),
    phase('agency', 'pending'),
    phase('quarkmind', 'pending'),
  ];

  const statuses = allPhases.map(p => computeDisplayStatus(p, run, PIPELINE, allPhases));
  const hasStale = statuses.some(s => s === 'pending' || s === 'in_progress');
  assert(!hasStale, 'No pending/in_progress in concluded build');
}

// ── Invariant 6: Test failure doesn't clobber compile success ──

process.stdout.write('\nInvariant 6: Test status overlay\n');

{
  const run = {};
  const p = phase('connectors', 'success', { test_status: 'failure' });
  eq(computeDisplayStatus(p, run, PIPELINE, []),'failure',
    'Test failure on compile success shows failure (correct overlay)');
}

{
  const run = {};
  const p = phase('connectors', 'success', { test_status: 'success' });
  eq(computeDisplayStatus(p, run, PIPELINE, []),'success',
    'Test success on compile success stays success');
}

{
  const run = {};
  const p = phase('connectors', 'failure', { test_status: 'failure' });
  eq(computeDisplayStatus(p, run, PIPELINE, []),'failure',
    'Test failure on compile failure stays failure');
}

{
  const run = {};
  // Compile failure should NOT be overridden by test success
  const p = phase('connectors', 'failure', { test_status: 'success' });
  eq(computeDisplayStatus(p, run, PIPELINE, []),'failure',
    'Test success does NOT override compile failure');
}

// ── Invariant 7: Phase level lookup correctness ──

process.stdout.write('\nInvariant 7: Phase level lookup\n');

eq(findPhaseLevelInPipeline('platform', PIPELINE), 0, 'platform is L0');
eq(findPhaseLevelInPipeline('connectors', PIPELINE), 1, 'connectors is L1');
eq(findPhaseLevelInPipeline('engine', PIPELINE), 3, 'engine is L3');
eq(findPhaseLevelInPipeline('agency', PIPELINE), 4, 'agency is L4');
eq(findPhaseLevelInPipeline('quarkmind', PIPELINE), 6, 'quarkmind is L6');
eq(findPhaseLevelInPipeline('nonexistent', PIPELINE), -1, 'unknown phase returns -1');

// ── Pipeline-level invariant: monotonic resolution ──

process.stdout.write('\nInvariant 8: Monotonic level resolution (no green after unresolved)\n');

{
  // Simulate a mid-build state: L0-L2 success, L3 in_progress, L4 pending
  const run = { conclusion: null };
  const phases = [
    phase('platform', 'success'),
    phase('connectors', 'success'),
    phase('ledger', 'success'),
    phase('engine', 'in_progress'),
    phase('agency', 'pending'),
  ];

  // Check: once we see in_progress, all later phases must be pending or in_progress
  let seenUnresolved = false;
  let monotonic = true;
  for (const p of phases) {
    const ds = computeDisplayStatus(p, run, PIPELINE, phases);
    const level = findPhaseLevelInPipeline(p.name, PIPELINE);
    if (ds === 'in_progress' || ds === 'pending') seenUnresolved = true;
    if (seenUnresolved && ds === 'success') monotonic = false;
  }
  assert(monotonic, 'No success phase after in_progress phase in active build');
}

// ── Invariant 9: Structural inference — pending at level < active level ──

process.stdout.write('\nInvariant 9: Structural inference during active build\n');

{
  // L3 is in_progress, but L1 phases still show pending (missing phase-update)
  const allPhases = [
    phase('platform', 'success'),
    phase('ledger', 'pending'),     // L1 — phase-update lost
    phase('eidos', 'success'),      // L1 — phase-update received
    phase('connectors', 'pending'), // L1 — phase-update lost
    phase('worker', 'pending'),     // L1 — phase-update lost
    phase('pages', 'pending'),      // L1 — phase-update lost
    phase('neocortex', 'pending'),  // L2 — phase-update lost
    phase('qhorus', 'pending'),     // L2 — phase-update lost
    phase('work', 'pending'),       // L2 — phase-update lost
    phase('engine', 'in_progress'), // L3 — currently running
  ];
  const run = { conclusion: null, phases: allPhases };

  eq(computeDisplayStatus(allPhases[1], run, PIPELINE, allPhases), 'success',
    'L1 pending ledger inferred as success when L3 engine is in_progress');

  eq(computeDisplayStatus(allPhases[3], run, PIPELINE, allPhases), 'success',
    'L1 pending connectors inferred as success when L3 is running');

  eq(computeDisplayStatus(allPhases[6], run, PIPELINE, allPhases), 'success',
    'L2 pending neocortex inferred as success when L3 is running');

  // L3 engine itself should NOT be changed
  eq(computeDisplayStatus(allPhases[9], run, PIPELINE, allPhases), 'in_progress',
    'L3 engine stays in_progress (it IS the active level)');
}

{
  // Edge case: L1 has mix of success and pending, L2 not started
  const allPhases = [
    phase('platform', 'success'),
    phase('ledger', 'success'),
    phase('eidos', 'success'),
    phase('connectors', 'pending'), // L1 pending, but L2 not started
  ];
  const run = { conclusion: null, phases: allPhases };

  eq(computeDisplayStatus(allPhases[3], run, PIPELINE, allPhases), 'pending',
    'L1 pending connectors stays pending when only L1 is active (no later level)');
}

// ── Summary ─────────────────────────────────────────────────────────

process.stdout.write(`\n${passed + failed} tests: ${passed} passed, ${failed} failed\n`);
if (failed > 0) process.exit(1);
