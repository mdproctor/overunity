/**
 * Dashboard compile/test timing split tests (TDD) — issue #118.
 *
 * Tests that the timing split feature in index.html:
 *   - Renders proportional volume bars on stage cards and level labels
 *   - Applies correct border-radius per card position (leftmost vs other)
 *   - Anchors timing-split panels to the card (not the pipeline container)
 *   - Applies service binding proxy for storage reads in dashboard worker
 *
 * Run: node tests/test-dashboard-timing.mjs
 */

import { readFileSync } from 'fs';
import { join, dirname } from 'path';
import { fileURLToPath } from 'url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const html = readFileSync(join(__dirname, '../scripts/backends/dashboard/cloudflare/index.html'), 'utf8');
const workerSrc = readFileSync(join(__dirname, '../scripts/backends/dashboard/cloudflare/worker/src/index.js'), 'utf8');
const workerToml = readFileSync(join(__dirname, '../scripts/backends/dashboard/cloudflare/worker/wrangler.toml'), 'utf8');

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

// ── CSS: timing-split panel ───────────────────────────────────────────────────

console.log('\nCSS: timing-split panel (stage cards):');

test('.timing-split is position:absolute (anchors to card, not pipeline)', () => {
  assert(html.includes('.timing-split {') || html.includes('.timing-split{'), 'timing-split class must exist');
  const idx = html.indexOf('.timing-split ');
  const rule = html.slice(idx, html.indexOf('}', idx));
  assert(rule.includes('position: absolute') || rule.includes('position:absolute'),
    '.timing-split must be position:absolute to anchor within card');
});

test('.phase has position:relative so timing-split anchors to it', () => {
  // Find the base .phase rule (not .phase.success etc.) — it's on its own line starting with .phase {
  const match = html.match(/^\.phase \{[^}]+\}/m);
  assert(match, '.phase base rule must exist');
  assert(
    match[0].includes('position: relative') || match[0].includes('position:relative'),
    '.phase must have position:relative so timing panel anchors to card, not pipeline'
  );
});

test('.phase has overflow:hidden to clip timing panel to card boundary', () => {
  const match = html.match(/^\.phase \{[^}]+\}/m);
  assert(match, '.phase base rule must exist');
  assert(
    match[0].includes('overflow: hidden') || match[0].includes('overflow:hidden'),
    '.phase must have overflow:hidden to prevent timing panel escaping card boundary on hover'
  );
});

test('.timing-split has no border-radius (card clips outer corners)', () => {
  const idx = html.indexOf('.timing-split {') > -1 ? html.indexOf('.timing-split {') : html.indexOf('.timing-split{');
  const rule = html.slice(idx, html.indexOf('}', idx));
  // border-radius should NOT be on .timing-split itself — card's overflow:hidden handles it
  assert(!rule.includes('border-radius'),
    '.timing-split should not set its own border-radius — the card clips it');
});

// ── CSS: level label bar ──────────────────────────────────────────────────────

console.log('\nCSS: level label bar:');

test('.lvl-bar exists for level aggregate bar', () => {
  assert(html.includes('.lvl-bar {') || html.includes('.lvl-bar{'), '.lvl-bar class must exist');
});

test('.lvl-bar has rounded left corners (facing level ID, not pipeline)', () => {
  const idx = html.indexOf('.lvl-bar {') > -1 ? html.indexOf('.lvl-bar {') : html.indexOf('.lvl-bar{');
  const rule = html.slice(idx, html.indexOf('}', idx));
  assert(rule.includes('border-radius'),
    '.lvl-bar must have border-radius for rounded left corners facing the level ID');
  // Must be rounded on LEFT side: first two values in border-radius should be non-zero
  // Format: border-radius: TL TR BR BL — left = TL and BL
  const match = rule.match(/border-radius:\s*([\d.]+)px\s*([\d.]+)px\s*([\d.]+)px\s*([\d.]+)px/);
  if (match) {
    const [, tl, tr, br, bl] = match.map(Number);
    assert(tl > 0 || bl > 0, 'Left corners (TL or BL) of .lvl-bar should be non-zero (rounded)');
    assert(tr === 0 && br === 0, 'Right corners (TR, BR) of .lvl-bar should be 0 (flush with pipeline)');
  }
});

test('.lvl-tag is position:absolute spanning full level height (top:0 bottom:0)', () => {
  const idx = html.indexOf('.lvl-tag {') > -1 ? html.indexOf('.lvl-tag {') : html.indexOf('.lvl-tag{');
  const rule = html.slice(idx, html.indexOf('}', idx));
  assert(rule.includes('top: 0') || rule.includes('top:0'), '.lvl-tag must have top:0 for full-height bar');
  assert(rule.includes('bottom: 0') || rule.includes('bottom:0'), '.lvl-tag must have bottom:0 for full-height bar');
  assert(!(rule.includes('top: 50%') || rule.includes('top:50%')),
    '.lvl-tag must not use top:50% (was for centering; now full-height)');
});

// ── JS: pill state and rendering ─────────────────────────────────────────────

console.log('\nJS: pill state and rendering:');

test('_timingPill global state variable exists', () => {
  assert(html.includes("let _timingPill = 'both'") || html.includes("let _timingPill='both'"),
    '_timingPill global must exist with default value "both"');
});

test('setTimingPill function exists and re-renders current pipeline', () => {
  assert(html.includes('function setTimingPill(pill)'), 'setTimingPill function must exist');
  const fnIdx = html.indexOf('function setTimingPill(pill)');
  const fnBody = html.slice(fnIdx, html.indexOf('\n}', fnIdx) + 2);
  assert(fnBody.includes('renderPipe'), 'setTimingPill must call renderPipe to re-render');
});

test('phaseBox accepts isLeftmost parameter', () => {
  assert(
    html.includes('function phaseBox(p,clickFn,run,isLeftmost=false)') ||
    html.includes('function phaseBox(p, clickFn, run, isLeftmost = false)'),
    'phaseBox must accept isLeftmost parameter with default false'
  );
});

test('leftmost cards get border-radius:0 5px 5px 0 (square left, rounded right)', () => {
  assert(
    html.includes('border-radius:0 5px 5px 0') || html.includes('border-radius: 0 5px 5px 0'),
    'leftmost stage cards must have square left corners (0 5px 5px 0)'
  );
});

test('non-leftmost cards keep normal 5px border-radius', () => {
  // The cardStyle only applies when isLeftmost is true — other cards use default CSS
  assert(
    html.includes("isLeftmost?';border-radius:0 5px 5px 0':''") ||
    html.includes('isLeftmost ? \';border-radius:0 5px 5px 0\' : \'\'') ||
    html.includes("isLeftmost?';border-radius:0 5px 5px 0':\"\""),
    'Non-leftmost cards must not get the square-left border-radius'
  );
});

test('timing panel proportional height: compilePct% and testPct%', () => {
  assert(
    html.includes('compilePct') && html.includes('testPct'),
    'Timing panel must compute proportional heights (compilePct/testPct)'
  );
});

test('timing panel only shows when cs>0 or ts>0 (not null/zero)', () => {
  // cs!=null would show a blue bar for duration_s=0 (pending phases stored as 0)
  assert(
    html.includes('cs>0||ts>0') || html.includes('cs > 0 || ts > 0'),
    'Timing panel must check cs>0 not cs!=null — zero means no data, not zero duration'
  );
  assert(
    html.includes('showC=cs>0') || html.includes('showC = cs > 0'),
    'showC must check cs>0 not cs!=null'
  );
  assert(
    html.includes('showT=ts>0') || html.includes('showT = ts > 0'),
    'showT must check ts>0 not ts!=null'
  );
});

test('timing panel suppresses body dur text when visible', () => {
  assert(
    html.includes("timingPanel?'':dur") || html.includes("timingPanel ? '' : dur"),
    'Body dur text must be suppressed when timing panel is showing'
  );
});

// ── Dashboard worker: storage proxy ─────────────────────────────────────────

console.log('\nDashboard worker: storage proxy:');

test('worker proxies storage/* requests to Turso via service binding', () => {
  assert(
    workerSrc.includes('env.TURSO') || workerSrc.includes('env.TURSO_URL'),
    'Dashboard worker must reference TURSO binding for storage proxy'
  );
  assert(
    workerSrc.includes("key.startsWith('storage/')") || workerSrc.includes("key.includes('storage/')"),
    'Dashboard worker must detect storage/* requests'
  );
});

test('wrangler.toml documents [[services]] binding for Turso', () => {
  assert(
    workerToml.includes('[[services]]') || workerToml.includes('TURSO'),
    'wrangler.toml must document the Turso service binding'
  );
});

// ── Summary ───────────────────────────────────────────────────────────────────

console.log(`\n${passed + failed} tests: ${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
