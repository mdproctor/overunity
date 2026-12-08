/**
 * Dashboard visual invariant tests — Playwright E2E.
 *
 * Loads the REAL dashboard HTML with MOCK data injected via page.evaluate().
 * Tests verify CSS classes on rendered phase elements.
 *
 * These tests FAIL when the dashboard has visual bugs (grey cells where
 * there should be green, brown L0 when L3 is building, etc.).
 *
 * Run: node tests/test-dashboard-visual.mjs [path-to-index.html]
 *
 * Requires: playwright installed (npx playwright install chromium)
 */

import { chromium } from 'playwright';
import { fileURLToPath } from 'url';
import { dirname, resolve } from 'path';
import { readFileSync, existsSync } from 'fs';
import { createServer } from 'http';

const __dirname = dirname(fileURLToPath(import.meta.url));
const DASHBOARD_HTML = process.argv[2] || resolve(__dirname, '../scripts/backends/dashboard/cloudflare/index.html');

if (!existsSync(DASHBOARD_HTML)) {
  console.error(`Dashboard HTML not found: ${DASHBOARD_HTML}`);
  process.exit(1);
}

let passed = 0, failed = 0;
function assert(condition, msg) {
  if (condition) { passed++; console.log(`  PASS  ${msg}`); }
  else { failed++; console.log(`  FAIL  ${msg}`); }
}

// Mock pipeline matching casehub-all topology
const PIPELINE = {
  levels: [
    { id: 'L0', base: 'platform', stacks: [] },
    { id: 'L1', stacks: [['ledger', 'eidos'], ['worker', 'pages'], ['connectors']],
      names: {} },
    { id: 'L2', stacks: [['neocortex'], ['qhorus'], ['work']], names: {} },
    { id: 'L3', stacks: [['engine']], names: {} },
    { id: 'L4', stacks: [['casehub-langchain4j', 'workers'], ['claudony'],
      ['desiredstate'], ['ras'], ['agency']], names: {} },
  ]
};

// Scenario: L3 engine is in_progress, but L1 and L2 phases are still pending
// (phase-updates lost). This is the grey-cell bug.
const MOCK_PROGRESS_GREY_CELLS = {
  current: {
    run_id: 99999,
    run_url: '#',
    commit: 'abc1234',
    started: new Date().toISOString(),
    phases: [
      { name: 'platform', status: 'success', duration_s: 5 },
      { name: 'ledger', status: 'pending' },
      { name: 'eidos', status: 'success', duration_s: 42 },
      { name: 'connectors', status: 'pending' },
      { name: 'worker', status: 'pending' },
      { name: 'pages', status: 'pending' },
      { name: 'neocortex', status: 'pending' },
      { name: 'qhorus', status: 'pending' },
      { name: 'work', status: 'pending' },
      { name: 'engine', status: 'in_progress', started: new Date().toISOString() },
      { name: 'casehub-langchain4j', status: 'pending' },
      { name: 'workers', status: 'pending' },
      { name: 'claudony', status: 'pending' },
      { name: 'desiredstate', status: 'pending' },
      { name: 'ras', status: 'pending' },
      { name: 'agency', status: 'pending' },
    ]
  },
  history: []
};

async function run() {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();

  // Serve dashboard HTML via local HTTP server
  const html = readFileSync(DASHBOARD_HTML, 'utf-8');
  const pipelineYaml = `levels:\n  - id: L0\n    base: platform\n    stacks: []\n  - id: L1\n    stacks:\n      - ["ledger", "eidos"]\n      - ["worker", "pages"]\n      - ["connectors"]\n  - id: L2\n    stacks:\n      - ["neocortex"]\n      - ["qhorus"]\n      - ["work"]\n  - id: L3\n    stacks:\n      - ["engine"]\n  - id: L4\n    stacks:\n      - ["casehub-langchain4j", "workers"]\n      - ["claudony"]\n      - ["desiredstate"]\n      - ["ras"]\n      - ["agency"]\n`;

  const server = createServer((req, res) => {
    if (req.url.includes('progress')) {
      res.writeHead(200, { 'content-type': 'application/json', 'access-control-allow-origin': '*' });
      res.end(JSON.stringify(MOCK_PROGRESS_GREY_CELLS));
    } else if (req.url.includes('pipeline.yaml')) {
      res.writeHead(200, { 'content-type': 'text/yaml' });
      res.end(pipelineYaml);
    } else if (req.url === '/' || req.url.startsWith('/?')) {
      res.writeHead(200, { 'content-type': 'text/html' });
      res.end(html);
    } else {
      res.writeHead(200, { 'content-type': 'application/json', 'access-control-allow-origin': '*' });
      res.end('{}');
    }
  });
  await new Promise(r => server.listen(0, r));
  const port = server.address().port;

  page.on('console', m => { if (m.type() === 'error') console.log('  CONSOLE:', m.text().slice(0, 120)); });

  await page.goto(`http://localhost:${port}/?worker=http://localhost:${port}`, { waitUntil: 'networkidle' });

  // Inject pipeline data (normally loaded from pipeline.yaml)
  await page.evaluate((pipeline) => {
    window._pipeline = pipeline;
    // Re-render if the dashboard has a render function
    if (typeof renderCurrent === 'function' && window._data) {
      renderCurrent(window._data.current, window._data.history);
    }
  }, PIPELINE);

  // Wait for rendering and capture errors
  await page.waitForTimeout(3000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const content = await page.content();
  const hasPhases = content.includes('class="phase');
  if (!hasPhases) {
    console.log('  DEBUG: No phase elements in page HTML');
    console.log('  DEBUG: Page title:', await page.title());
    console.log('  DEBUG: Body length:', content.length);
    const consoleMessages = [];
    page.on('console', m => consoleMessages.push(m.text()));
    await page.waitForTimeout(1000);
    // Take a screenshot for debugging
    await page.screenshot({ path: '/tmp/dashboard-test-debug.png' });
    console.log('  DEBUG: Screenshot saved to /tmp/dashboard-test-debug.png');
  }

  // ── Test: get all phase elements and their CSS classes ──
  console.log('\nScenario: L3 in_progress, L1/L2 phases pending (grey-cell bug)\n');

  const phases = await page.evaluate(() => {
    const els = document.querySelectorAll('.phase');
    return Array.from(els).map(el => ({
      name: el.querySelector('.name')?.textContent?.trim() || '?',
      classes: el.className,
    }));
  });

  if (phases.length === 0) {
    console.log('  FAIL  No phase elements found — dashboard may not have rendered');
    failed++;
  } else {
    console.log(`  Found ${phases.length} phase elements\n`);

    // Invariant 1: L0 platform must NOT be pending (grey) — L3 is running
    const platform = phases.find(p => p.name === 'platform');
    if (platform) {
      assert(!platform.classes.includes('pending'), 'L0 platform is NOT grey/pending');
      assert(platform.classes.includes('success'), 'L0 platform shows green/success');
    }

    // Invariant 2: L1 pending phases must NOT be grey — L3 is running
    for (const name of ['ledger', 'connectors', 'worker', 'pages']) {
      const ph = phases.find(p => p.name === name);
      if (ph) {
        assert(!ph.classes.includes('pending'),
          `L1 ${name} is NOT grey/pending (L3 is running)`);
      }
    }

    // Invariant 3: L2 pending phases must NOT be grey — L3 is running
    for (const name of ['neocortex', 'qhorus', 'work']) {
      const ph = phases.find(p => p.name === name);
      if (ph) {
        assert(!ph.classes.includes('pending'),
          `L2 ${name} is NOT grey/pending (L3 is running)`);
      }
    }

    // Invariant 4: L3 engine should be in_progress (brown) — it's actively running
    const engine = phases.find(p => p.name === 'engine');
    if (engine) {
      assert(engine.classes.includes('in_progress'),
        'L3 engine shows brown/in_progress (actively building)');
    }

    // Invariant 5: L4 phases should stay pending — L4 hasn't started
    for (const name of ['agency', 'claudony', 'ras']) {
      const ph = phases.find(p => p.name === name);
      if (ph) {
        assert(ph.classes.includes('pending'),
          `L4 ${name} stays grey/pending (not started yet)`);
      }
    }

    // Invariant 6: eidos (which DID get its update) should be success
    const eidos = phases.find(p => p.name === 'eidos');
    if (eidos) {
      assert(eidos.classes.includes('success'),
        'L1 eidos shows green/success (had phase-update)');
    }
  }

  await browser.close();
  server.close();

  console.log(`\n${passed + failed} tests: ${passed} passed, ${failed} failed`);
  if (failed > 0) process.exit(1);
}

run().catch(err => {
  console.error('Test error:', err.message);
  process.exit(1);
});
