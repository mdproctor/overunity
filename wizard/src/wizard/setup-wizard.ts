import { LitElement, html, css } from 'lit';
import { customElement, state } from 'lit/decorators.js';
import { WIZARD_STEPS, advanceStep, type WizardStep } from './wizard-steps.js';
import { createTopology, createRepoEntry, type Topology, type RepoEntry } from '../shared/types.js';
import { autoSuggest } from '../topology/auto-suggest.js';
import { detectRuntime } from '../shared/capability-detect.js';
import './step-indicator.js';
import '../topology/topology-builder.js';
import '../topology/topology-review.js';

@customElement('setup-wizard')
export class SetupWizard extends LitElement {
  @state() private steps: WizardStep[] = [...WIZARD_STEPS];
  @state() private currentStep = 'connect';
  @state() private topology: Topology = createTopology({ name: '', org: '' });
  @state() private orgName = '';
  @state() private repoInput = '';
  @state() private repos: RepoEntry[] = [];

  static override styles = css`
    :host { display: block; max-width: 900px; margin: 0 auto; padding: 20px; }
    .step-content { margin-top: 20px; }
    .form-group { margin-bottom: 12px; }
    .form-group label { display: block; font-size: 10px; font-weight: 600;
      text-transform: uppercase; color: var(--muted); margin-bottom: 4px; }
    .form-group input, .form-group textarea { width: 100%; padding: 8px;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 4px; color: var(--text); font-family: inherit;
      font-size: 12px; }
    .form-group textarea { height: 100px; resize: vertical; }
    .nav-buttons { display: flex; justify-content: space-between; margin-top: 20px; }
    .btn { padding: 8px 16px; border-radius: 4px; font-size: 12px; cursor: pointer;
      border: 1px solid var(--border); background: var(--surface); color: var(--text); }
    .btn:hover { background: var(--surface2, #1c2128); }
    .btn.primary { background: var(--blue); border-color: var(--blue); color: white; }
    .hint { font-size: 10px; color: var(--muted); margin-top: 4px; }
    .runtime-badge { font-size: 10px; padding: 2px 6px; border-radius: 8px;
      background: rgba(59,130,246,0.15); color: var(--blue); }
  `;

  private advance() {
    this.steps = advanceStep(this.steps, this.currentStep);
    const idx = this.steps.findIndex(s => s.status === 'current');
    if (idx >= 0) this.currentStep = this.steps[idx].id;
  }

  private back() {
    const idx = this.steps.findIndex(s => s.id === this.currentStep);
    if (idx > 0) {
      this.steps = this.steps.map((s, i) => ({
        ...s,
        status: i < idx - 1 ? 'done' as const : i === idx - 1 ? 'current' as const : 'upcoming' as const,
      }));
      this.currentStep = this.steps[idx - 1].id;
    }
  }

  private parseRepos() {
    const lines = this.repoInput.split('\n').map(l => l.trim()).filter(Boolean);
    this.repos = lines.map(name => createRepoEntry({ name, provider: 'maven' }));
    this.topology = { ...this.topology, repos: this.repos, org: this.orgName, name: this.orgName };
  }

  private handleAutoSuggest() {
    const levels = autoSuggest(this.repos, []);
    this.topology = { ...this.topology, levels };
  }

  private complete() {
    this.dispatchEvent(new CustomEvent('wizard-complete', {
      detail: { topology: this.topology }, bubbles: true, composed: true,
    }));
  }

  override render() {
    const runtime = detectRuntime();
    return html`
      <step-indicator .steps=${this.steps}></step-indicator>
      <div class="step-content">
        ${this.renderCurrentStep(runtime)}
      </div>
    `;
  }

  private renderCurrentStep(runtime: string) {
    switch (this.currentStep) {
      case 'connect': return this.renderConnect();
      case 'repos': return this.renderRepos();
      case 'topology': return this.renderTopology();
      case 'config': return this.renderConfig();
      case 'review': return html`<topology-review .topology=${this.topology}></topology-review>
        <div class="nav-buttons">
          <div class="btn" @click=${this.back}>Back</div>
          <div class="btn primary" @click=${this.advance}>Next</div>
        </div>`;
      case 'apply': return this.renderApply(runtime);
      default: return html``;
    }
  }

  private renderConnect() {
    return html`
      <div class="form-group">
        <label>GitHub Organization</label>
        <input type="text" placeholder="e.g. casehubio"
          .value=${this.orgName}
          @input=${(e: InputEvent) => { this.orgName = (e.target as HTMLInputElement).value; }}>
        <div class="hint">Your GitHub org name. OAuth scanning comes in a future update.</div>
      </div>
      <div class="nav-buttons">
        <div></div>
        <div class="btn primary" @click=${() => { this.topology.org = this.orgName; this.advance(); }}>Next</div>
      </div>
    `;
  }

  private renderRepos() {
    return html`
      <div class="form-group">
        <label>Repository names (one per line)</label>
        <textarea placeholder="platform\nengine\nwork\n..."
          .value=${this.repoInput}
          @input=${(e: InputEvent) => { this.repoInput = (e.target as HTMLTextAreaElement).value; }}>
        </textarea>
        <div class="hint">Enter repo directory names. Auto-scanning from GitHub comes later.</div>
      </div>
      <div class="nav-buttons">
        <div class="btn" @click=${this.back}>Back</div>
        <div class="btn primary" @click=${() => { this.parseRepos(); this.handleAutoSuggest(); this.advance(); }}>
          Detect & Continue
        </div>
      </div>
    `;
  }

  private renderTopology() {
    return html`
      <topology-builder .topology=${this.topology}></topology-builder>
      <div class="nav-buttons">
        <div class="btn" @click=${this.back}>Back</div>
        <div class="btn primary" @click=${this.advance}>Next</div>
      </div>
    `;
  }

  private renderConfig() {
    return html`
      <div class="form-group">
        <label>Build Provider</label>
        <input type="text" .value=${this.topology.buildConfig.provider}
          @input=${(e: InputEvent) => {
            this.topology = {
              ...this.topology,
              buildConfig: { ...this.topology.buildConfig, provider: (e.target as HTMLInputElement).value },
            };
          }}>
      </div>
      <div class="nav-buttons">
        <div class="btn" @click=${this.back}>Back</div>
        <div class="btn primary" @click=${this.advance}>Next</div>
      </div>
    `;
  }

  private renderApply(runtime: string) {
    return html`
      <p>Runtime mode: <span class="runtime-badge">${runtime}</span></p>
      <div class="hint" style="margin-bottom: 12px;">
        ${runtime === 'download'
          ? 'Download the generated files and place them in your repo root.'
          : runtime === 'browser'
            ? 'File System Access API available — direct write coming soon.'
            : 'Electron native write coming soon.'}
      </div>
      <div class="nav-buttons">
        <div class="btn" @click=${this.back}>Back</div>
        <div class="btn primary" @click=${this.complete}>Finish</div>
      </div>
    `;
  }
}
