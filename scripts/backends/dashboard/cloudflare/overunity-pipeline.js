// <overunity-pipeline> — custom element for CI pipeline visualization.
// Vanilla web component, no build step — loaded as a plain script tag.
// Ported from index.html's pipeline renderer.

class OverunityPipeline extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._phases = [];
    this._pipeline = null;
    this._run = null;
    this._detailName = null;
    this.shadowRoot.innerHTML = '<style>' + OverunityPipeline.CSS + '</style><div id="root"></div>';
    this.shadowRoot.getElementById('root').addEventListener('click', (e) => {
      const phase = e.target.closest('[data-phase]');
      if (!phase) return;
      const name = phase.dataset.phase;
      this._detailName = this._detailName === name ? null : name;
      this._render();
    });
  }

  set phases(v) { this._phases = v || []; this._render(); }
  get phases() { return this._phases; }
  set pipeline(v) { this._pipeline = v; this._render(); }
  get pipeline() { return this._pipeline; }
  set run(v) { this._run = v; this._render(); }
  get run() { return this._run; }

  _fmt(s) {
    if (!s && s !== 0) return '—';
    if (s < 60) return s + 's';
    const m = Math.floor(s / 60), r = s % 60;
    if (m < 60) return r > 0 ? m + 'm' + r + 's' : m + 'm';
    return Math.floor(m / 60) + 'h' + (m % 60) + 'm';
  }

  _ago(t) { return t ? this._fmt(Math.floor((Date.now() - new Date(t).getTime()) / 1000)) : ''; }

  _fmtLoc(n) {
    if (!n) return '';
    if (n >= 1000000) return (n / 1000000).toFixed(1) + 'M';
    if (n >= 1000) return (n / 1000).toFixed(1) + 'k';
    return n + '';
  }

  _findPhaseLevel(name) {
    if (!this._pipeline) return -1;
    return this._pipeline.levels.findIndex(function(lv) {
      if (lv.base === name || lv.convergence === name) return true;
      var nameMap = lv.names || {};
      return lv.stacks.some(function(s) {
        if (Array.isArray(s)) return s.some(function(n) { return (nameMap[n] || n) === name || n === name; });
        return (s.name || (s.repos && s.repos[0])) === name;
      });
    });
  }

  _phaseBox(p) {
    if (!p) return '<div class="phase pending"><div class="name">?</div></div>';
    var ctx = this._run;
    var isResumed = ctx && ctx.resume_from;
    var ds = p.status;
    if (isResumed && this._pipeline) {
      var ri = this._pipeline.levels.findIndex(function(lv) { return lv.id === ctx.resume_from; });
      var pi = this._findPhaseLevel(p.name);
      if (pi >= 0 && ri >= 0 && pi < ri && (p.status === 'pending' || p.status === 'success')) ds = 'verified';
    }
    if (isResumed && p.status === 'success' && p.cached) ds = 'verified';
    var dur = ds === 'in_progress' ? this._ago(p.started) : p.duration_s != null ? this._fmt(p.duration_s) : '';
    var parts = [];
    if (p.modules != null) parts.push(p.modules + ' mod');
    if (p.tests_run != null) parts.push(p.tests_run + ' tests');
    if (p.tests_failed) parts.push('<span style="color:var(--red,#ef4444)">' + p.tests_failed + ' fail</span>');
    if (p.tests_flaky) parts.push('<span style="color:var(--yellow,#f59e0b)">' + p.tests_flaky + ' flaky</span>');
    var locStr = p.loc ? this._fmtLoc(p.loc.total) : '';
    var sh = p.self_healing;
    var healed = sh && (sh.corrupt_jars_deleted || sh.corrupt_jandex_deleted || sh.retries);
    return '<div class="phase ' + ds + '" data-phase="' + p.name + '">' +
      '<div class="name">' + p.name + '</div>' +
      '<div class="info">' + (dur || '—') + '</div>' +
      (parts.length ? '<div class="info">' + parts.join(' · ') + '</div>' : '') +
      (locStr ? '<div class="info loc-info">' + locStr + '</div>' : '') +
      (p.status === 'failure' && p.tests_failed ? '<div class="fail-detail">' + p.tests_failed + ' test failure' + (p.tests_failed > 1 ? 's' : '') + '</div>' : '') +
      (p.status === 'failure' && p.timeouts ? '<div class="fail-detail">⏱ timeout</div>' : '') +
      (healed ? '<div class="info" style="color:var(--yellow,#f59e0b)">🔧</div>' : '') +
      '</div>';
  }

  _renderPipe() {
    if (!this._pipeline || !this._phases.length) return '';
    var m = {};
    var self = this;
    this._phases.forEach(function(p) { m[p.name] = p; });
    var tall = function(groups) { return groups.slice().sort(function(a, b) { return b.length - a.length; }); };
    var conn = '<div class="pipe-connector"></div>';
    var fan = '<div class="pipe-fan"></div>';
    var grp = function(g) { return '<div style="flex:1;display:flex;flex-direction:column;gap:2px">' + g.map(function(r) { return self._phaseBox(r); }).join('') + '</div>'; };
    var lvl = function(label, content, cls) { return '<div class="pipe-level"><span class="lvl-tag">' + label + '</span><div class="pipe-row ' + (cls || 'pipe-full') + '">' + content + '</div></div>'; };

    var h = '<div class="pipe">';
    this._pipeline.levels.forEach(function(level, i) {
      if (i > 0) h += conn;
      var nameMap = level.names || {};
      var stacks = level.stacks.map(function(s) {
        return Array.isArray(s) ? s.map(function(n) { return m[nameMap[n] || n]; }) : [m[s.name] || m[(s.repos && s.repos[0])]].filter(Boolean);
      });
      var sorted = stacks.length > 1 ? tall(stacks) : stacks;
      if (level.base) {
        h += lvl(level.id, self._phaseBox(m[level.base]));
        h += fan;
        h += '<div class="pipe-row pipe-parallel">' + sorted.map(function(s) { return s.length > 1 ? grp(s) : self._phaseBox(s[0]); }).join('') + '</div>';
        h += fan;
        if (level.convergence) h += '<div class="pipe-row pipe-full">' + self._phaseBox(m[level.convergence]) + '</div>';
      } else if (stacks.length >= 2) {
        h += lvl(level.id, sorted.map(function(s) { return grp(s); }).join(''), 'pipe-parallel');
      } else {
        h += lvl(level.id, grp(sorted[0]));
      }
    });
    return h + '</div>';
  }

  _renderDetail() {
    if (!this._detailName) return '';
    var p = this._phases.find(function(ph) { return ph.name === this._detailName; }.bind(this));
    if (!p) return '';
    var h = '<div class="detail-panel"><h3>' + p.name + '</h3><div class="detail-grid">';
    h += '<div class="detail-item"><div class="dlabel">Duration</div>' + (p.duration_s != null ? this._fmt(p.duration_s) : '—') + '</div>';
    h += '<div class="detail-item"><div class="dlabel">Modules</div>' + (p.modules || '—') + '</div>';
    h += '<div class="detail-item"><div class="dlabel">Tests</div>' + (p.tests_run || 0) + ' run · ' + (p.tests_failed || 0) + ' fail · ' + (p.tests_skipped || 0) + ' skip</div>';
    var sh = p.self_healing;
    if (sh) h += '<div class="detail-item"><div class="dlabel">Self-healing</div>🔧 ' + (sh.corrupt_jars_deleted || 0) + ' JARs · ' + (sh.corrupt_jandex_deleted || 0) + ' Jandex · ' + (sh.retries || 0) + ' retries</div>';
    h += '</div></div>';
    return h;
  }

  _render() {
    var root = this.shadowRoot.getElementById('root');
    if (root) root.innerHTML = this._renderPipe() + this._renderDetail();
  }
}

OverunityPipeline.CSS = [
  ':host { display: block; }',
  '.pipe { margin: 8px 0; padding-left: 28px; position: relative; }',
  '.pipe-level { position: relative; }',
  '.pipe-level > .pipe-row { width: 100%; }',
  '.lvl-tag { position: absolute; left: -28px; top: 50%; transform: translateY(-50%); width: 22px; font-size: 8px; font-weight: 700; color: var(--muted, #7d8590); text-align: right; letter-spacing: -0.3px; }',
  '.pipe-row { margin-bottom: 2px; }',
  '.pipe-full { display: flex; }',
  '.pipe-full .phase { flex: 1; }',
  '.pipe-parallel { display: grid; grid-template-columns: repeat(auto-fit, minmax(80px, 1fr)); gap: 3px; }',
  '.pipe-connector { display: flex; justify-content: center; padding: 2px 0; }',
  '.pipe-connector::after { content: ""; display: block; width: 1px; height: 8px; background: var(--dim, #484f58); }',
  '.pipe-fan { position: relative; height: 10px; margin: 0 12%; }',
  '.pipe-fan::before { content: ""; position: absolute; top: 50%; left: 0; right: 0; border-top: 1px solid var(--dim, #484f58); }',
  '.pipe-fan::after { content: ""; position: absolute; top: 0; left: 50%; width: 1px; height: 100%; background: var(--dim, #484f58); }',
  '.phase { padding: 5px 4px; border-radius: 5px; text-align: center; font-size: 10px; cursor: pointer; transition: transform 0.1s; font-family: inherit; color: var(--text, #e6edf3); }',
  '.phase:hover { transform: scale(1.02); }',
  '.phase .name { font-weight: 600; margin-bottom: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 9px; }',
  '.phase .info { color: var(--muted, #7d8590); font-size: 9px; line-height: 1.3; }',
  '.phase.success { background: rgba(34,197,94,0.12); border: 1px solid rgba(34,197,94,0.25); }',
  '.phase.failure { background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.35); }',
  '.phase.failure .name { color: var(--red, #ef4444); }',
  '.phase.in_progress { background: rgba(245,158,11,0.12); border: 1px solid rgba(245,158,11,0.25); animation: pulse 2s ease-in-out infinite; }',
  '.phase.pending { background: rgba(107,114,128,0.06); border: 1px solid rgba(107,114,128,0.12); color: var(--muted, #7d8590); }',
  '.phase.verified { background: rgba(59,130,246,0.12); border: 1px solid rgba(59,130,246,0.25); }',
  '.phase.verified .name { color: var(--blue, #3b82f6); }',
  '.phase.skipped { background: rgba(107,114,128,0.03); border: 1px dashed rgba(107,114,128,0.12); color: var(--dim, #484f58); }',
  '@keyframes pulse { 0%,100%{opacity:1}50%{opacity:0.5} }',
  '.fail-detail { color: var(--red, #ef4444); font-size: 8px; font-weight: 600; margin-top: 1px; }',
  '.loc-info { font-size: 8px; color: var(--muted, #7d8590); opacity: 0.7; }',
  '.detail-panel { background: var(--surface2, #1c2128); border: 1px solid var(--border, #30363d); border-radius: 6px; padding: 12px; margin-top: 8px; color: var(--text, #e6edf3); font-family: inherit; }',
  '.detail-panel h3 { font-size: 12px; font-weight: 600; margin-bottom: 8px; }',
  '.detail-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: 6px; }',
  '.detail-item { font-size: 11px; }',
  '.detail-item .dlabel { color: var(--muted, #7d8590); font-size: 9px; text-transform: uppercase; margin-bottom: 1px; }',
  '.detail-list { list-style: none; font-size: 11px; padding: 0; margin: 0; }',
  '.detail-list li { padding: 1px 0; display: flex; justify-content: space-between; gap: 8px; }',
  '.detail-list .val { color: var(--muted, #7d8590); white-space: nowrap; }',
  '@media (max-width: 768px) { .pipe-parallel { grid-template-columns: repeat(2, 1fr); } .pipe-fan { display: none; } }',
].join('\n');

customElements.define('overunity-pipeline', OverunityPipeline);
