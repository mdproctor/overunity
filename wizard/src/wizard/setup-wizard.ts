import { LitElement, html, css, nothing } from 'lit';
import { customElement, state } from 'lit/decorators.js';
import { WIZARD_STEPS, CONFIG_SUB_STEPS, advanceStep, type WizardStep, type ConfigSubStep } from './wizard-steps.js';
import { createTopology, createRepoEntry, createWorkspace, type Topology, type RepoEntry, type Workspace, type InfraConfig, type BackendCategory } from '../shared/types.js';
import { v4 as uuid } from 'uuid';
import { autoSuggest, type DepEdge } from '../topology/auto-suggest.js';
import { detectRuntime } from '../shared/capability-detect.js';
import { GitHubClient } from '../github/github-client.js';
import { OrgScanner, type ScannedRepo } from '../github/org-scanner.js';
import './step-indicator.js';
import './repo-selector.js';
import './secrets-setup.js';
import '../topology/topology-builder.js';
import '../topology/topology-review.js';
import '../config/build-config.js';
import '../config/backend-config.js';
import '../apply/file-output.js';

/** Returns an updated set of BOM candidates the user has explicitly removed.
 *  Compares prev and next base-modules; any candidate present in prev but absent
 *  in next is added to the returned removed set. */
export function updateRemovedBomCandidates(
  prev: string[],
  next: string[],
  candidates: Set<string>,
  removed: Set<string>,
): Set<string> {
  const nextSet = new Set(next);
  const added = prev.filter(m => candidates.has(m) && !nextSet.has(m));
  if (added.length === 0) return removed;
  const updated = new Set(removed);
  for (const m of added) updated.add(m);
  return updated;
}

interface ExtensionManifest {
  backends: Record<string, { composedSchema: any; implementations: any[] }>;
  providers: { composedSchema: any; baseSchema: any; implementations: any[] };
}

const DISCRIMINATOR_KEYS: Record<string, string> = {
  dashboard: 'backend', publish: 'target',
  events: 'backend', storage: 'backend', counter: 'backend',
};

@customElement('setup-wizard')
export class SetupWizard extends LitElement {
  @state() private steps: WizardStep[] = [...WIZARD_STEPS];
  @state() private currentStep = 'connect';
  @state() private configSubStep: ConfigSubStep = 'build';
  @state() private topology: Topology = createTopology({ name: '', org: '' });
  @state() private orgName = '';
  @state() private token = '';
  @state() private tokenValid = false;
  @state() private tokenLogin = '';
  @state() private tokenError = '';
  @state() private repoInput = '';
  @state() private repos: RepoEntry[] = [];
  @state() private scannedRepos: ScannedRepo[] = [];
  @state() private scanning = false;
  @state() private bomCandidates: string[] = [];
  private removedBomCandidates: Set<string> = new Set();
  @state() private depEdges: DepEdge[] = [];
  @state() private workspace: Workspace = createWorkspace('Default');
  @state() private manifest: ExtensionManifest | null = null;
  private client: GitHubClient | null = null;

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
    .sub-steps { display: flex; gap: 4px; margin-bottom: 16px; flex-wrap: wrap; }
    .sub-step { padding: 4px 10px; border-radius: 12px; font-size: 10px; cursor: pointer;
      border: 1px solid var(--border); background: var(--surface); color: var(--muted); }
    .sub-step:hover { background: var(--surface2, #1c2128); }
    .sub-step.active { background: var(--blue); border-color: var(--blue); color: white; }
    .sub-step.done { color: var(--green, #3fb950); border-color: var(--green, #3fb950); }
  `;

  override connectedCallback() {
    super.connectedCallback();
    fetch('extensions-manifest.json')
      .then(r => r.ok ? r.json() : null)
      .then(m => { if (m) this.manifest = m; })
      .catch(() => {});
  }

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

  private async validateToken() {
    this.tokenError = '';
    if (!this.token) { this.tokenError = 'Token is required'; return; }
    this.client = new GitHubClient(this.token);
    try {
      const info = await this.client.validateToken();
      this.tokenLogin = info.login;
      const hasRepo = info.scopes.includes('repo');
      if (!hasRepo) { this.tokenError = 'Token needs repo scope'; this.tokenValid = false; return; }
      this.tokenValid = true;
    } catch (err) {
      this.tokenError = err instanceof Error ? err.message : 'Invalid token';
      this.tokenValid = false;
      this.client = null;
    }
  }

  private async scanRepos() {
    if (!this.client) return;
    this.scanning = true;
    try {
      const scanner = new OrgScanner(this.client);
      this.scannedRepos = await scanner.scanOrg(this.orgName);
      this.depEdges = await scanner.scanDependencies(this.scannedRepos.filter(r => r.selected));
      this.bomCandidates = await scanner.detectBomModules(this.scannedRepos);
    } catch (err) {
      this.scannedRepos = [];
    }
    this.scanning = false;
  }

  private handleReposChanged(e: CustomEvent<{ repos: ScannedRepo[] }>) {
    this.scannedRepos = e.detail.repos;
  }

  private applyScannedRepos() {
    const selected = this.scannedRepos.filter(r => r.selected);
    this.repos = selected.map(r => createRepoEntry({ name: r.name, provider: r.provider }));
    this.topology = { ...this.topology, repos: this.repos, org: this.orgName, name: this.orgName };
    const levels = autoSuggest(this.repos, this.depEdges);
    this.topology = { ...this.topology, levels };
    if (this.bomCandidates.length > 0) {
      const existing: string[] = (this.topology.buildConfig['base-modules'] as string[] | undefined) ?? [];
      const toAdd = this.bomCandidates.filter(c => !this.removedBomCandidates.has(c));
      const merged = [...new Set([...existing, ...toAdd])];
      this.topology = {
        ...this.topology,
        buildConfig: { ...this.topology.buildConfig, 'base-modules': merged },
      };
    }
  }

  private parseRepos() {
    const lines = this.repoInput.split('\n').map(l => l.trim()).filter(Boolean);
    this.repos = lines.map(name => createRepoEntry({ name, provider: 'maven' }));
    this.topology = { ...this.topology, repos: this.repos, org: this.orgName, name: this.orgName };
  }

  private handleAutoSuggest() {
    const levels = autoSuggest(this.repos, this.depEdges);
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
        <input type="text" placeholder="e.g. myorg"
          .value=${this.orgName}
          @input=${(e: InputEvent) => { this.orgName = (e.target as HTMLInputElement).value; }}>
      </div>
      <div class="form-group">
        <label>Personal Access Token</label>
        <input type="password" placeholder="ghp_..."
          .value=${this.token}
          @input=${(e: InputEvent) => { this.token = (e.target as HTMLInputElement).value; this.tokenValid = false; }}>
        <div class="hint">Classic PAT with <code>repo</code> scope. Used for scanning and secrets setup.</div>
        ${this.tokenError ? html`<div class="hint" style="color: var(--red);">${this.tokenError}</div>` : ''}
        ${this.tokenValid ? html`<div class="hint" style="color: var(--green);">Authenticated as ${this.tokenLogin}</div>` : ''}
      </div>
      <div class="nav-buttons">
        <div></div>
        <div class="btn primary" @click=${async () => { await this.validateToken(); if (this.tokenValid) { this.topology.org = this.orgName; this.advance(); } }}>
          ${this.tokenValid ? 'Next' : 'Validate & Continue'}
        </div>
      </div>
    `;
  }

  private renderRepos() {
    const hasToken = this.tokenValid && this.client;
    return html`
      ${hasToken ? html`
        <div style="margin-bottom: 12px;">
          <div class="btn" style="display: inline-block;" @click=${this.scanRepos}>
            ${this.scanning ? 'Scanning...' : 'Scan GitHub Org'}
          </div>
          <div class="hint">Scans ${this.orgName} repos, detects build tools, parses dependencies.</div>
        </div>
        <repo-selector
          .repos=${this.scannedRepos}
          .loading=${this.scanning}
          @repos-changed=${this.handleReposChanged}
        ></repo-selector>
      ` : html`
        <div class="form-group">
          <label>Repository names (one per line)</label>
          <textarea placeholder="platform\nengine\nwork\n..."
            .value=${this.repoInput}
            @input=${(e: InputEvent) => { this.repoInput = (e.target as HTMLTextAreaElement).value; }}>
          </textarea>
          <div class="hint">No token provided — enter repo names manually.</div>
        </div>
      `}
      <div class="nav-buttons">
        <div class="btn" @click=${this.back}>Back</div>
        <div class="btn primary" @click=${() => {
          if (hasToken && this.scannedRepos.length > 0) { this.applyScannedRepos(); }
          else { this.parseRepos(); this.handleAutoSuggest(); }
          this.advance();
        }}>
          ${hasToken ? 'Continue' : 'Detect & Continue'}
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

  private getOrCreateInfra(category: BackendCategory): InfraConfig {
    const existing = this.workspace.infrastructure.find(i => i.type === category);
    if (existing) return existing;
    const discKey = DISCRIMINATOR_KEYS[category] ?? 'backend';
    const infra: InfraConfig = {
      id: uuid(), type: category, implementation: 'none',
      name: `${category}: none`, config: { [discKey]: 'none' },
      status: 'configured',
    };
    this.workspace = {
      ...this.workspace,
      infrastructure: [...this.workspace.infrastructure, infra],
    };
    this.topology = {
      ...this.topology,
      backendRefs: [...this.topology.backendRefs, { type: category, infraId: infra.id }],
    };
    return infra;
  }

  private handleBackendConfigChanged(category: BackendCategory, config: Record<string, unknown>) {
    const discKey = DISCRIMINATOR_KEYS[category] ?? 'backend';
    const impl = (config[discKey] as string) ?? 'none';
    const infra = this.getOrCreateInfra(category);
    infra.config = config;
    infra.implementation = impl;
    infra.name = `${category}: ${impl}`;
    this.workspace = { ...this.workspace };
  }

  private advanceSubStep() {
    const idx = CONFIG_SUB_STEPS.findIndex(s => s.id === this.configSubStep);
    if (idx < CONFIG_SUB_STEPS.length - 1) {
      this.configSubStep = CONFIG_SUB_STEPS[idx + 1].id;
    } else {
      this.advance();
    }
  }

  private backSubStep() {
    const idx = CONFIG_SUB_STEPS.findIndex(s => s.id === this.configSubStep);
    if (idx > 0) {
      this.configSubStep = CONFIG_SUB_STEPS[idx - 1].id;
    } else {
      this.back();
    }
  }

  private renderConfig() {
    const runtime = detectRuntime();
    return html`
      <div class="sub-steps">
        ${CONFIG_SUB_STEPS.map(s => html`
          <div class="sub-step ${s.id === this.configSubStep ? 'active' : ''}"
               @click=${() => { this.configSubStep = s.id; }}>
            ${s.label}
          </div>
        `)}
      </div>

      ${this.renderConfigSubStep(runtime)}

      <div class="nav-buttons">
        <div class="btn" @click=${() => this.backSubStep()}>Back</div>
        <div class="btn primary" @click=${() => this.advanceSubStep()}>
          ${this.configSubStep === 'secrets' ? 'Next' : 'Continue'}
        </div>
      </div>
    `;
  }

  private renderConfigSubStep(runtime: string) {
    switch (this.configSubStep) {
      case 'build':
        return html`
          ${this.bomCandidates.length > 0 ? html`
            <div class="hint" style="color: var(--yellow, #d29922); margin-bottom: 8px;">
              ${this.bomCandidates.length} BOM/parent module(s) detected and added to base-modules.
              Review the list below before continuing.
            </div>
          ` : nothing}
          <build-config-editor
            .config=${this.topology.buildConfig}
            .providerSchema=${this.manifest?.providers.composedSchema ?? {}}
            .baseSchema=${this.manifest?.providers.baseSchema ?? {}}
            @config-changed=${(e: CustomEvent) => {
              const prevModules: string[] = (this.topology.buildConfig['base-modules'] as string[] | undefined) ?? [];
              const nextModules: string[] = (e.detail['base-modules'] as string[] | undefined) ?? [];
              this.removedBomCandidates = updateRemovedBomCandidates(
                prevModules, nextModules, new Set(this.bomCandidates), this.removedBomCandidates,
              );
              this.topology = { ...this.topology, buildConfig: e.detail };
            }}
          ></build-config-editor>`;

      case 'dashboard':
      case 'publish':
      case 'events':
      case 'storage':
      case 'counter': {
        const category = this.configSubStep as BackendCategory;
        const catManifest = this.manifest?.backends[category];
        const infra = this.getOrCreateInfra(category);
        return html`<backend-config
          .category=${category}
          .schema=${catManifest?.composedSchema ?? {}}
          .config=${infra.config as Record<string, unknown>}
          .discriminatorKey=${DISCRIMINATOR_KEYS[category] ?? 'backend'}
          .runtimeMode=${runtime}
          .deploySteps=${[]}
          .deployStatuses=${[]}
          @config-changed=${(e: CustomEvent) => this.handleBackendConfigChanged(category, e.detail)}
        ></backend-config>`;
      }

      case 'secrets':
        return this.client ? html`
          <secrets-setup .topology=${this.topology} .workspace=${this.workspace} .client=${this.client}></secrets-setup>
        ` : html`<div class="hint">Connect a GitHub token to manage secrets.</div>`;

      default:
        return nothing;
    }
  }

  private renderApply(runtime: string) {
    return html`
      <file-output
        .topology=${this.topology}
        .workspace=${this.workspace}
        .runtimeMode=${runtime as any}
      ></file-output>
      ${this.client ? html`
        <h3 style="font-size: 12px; margin: 16px 0 8px; color: var(--text);">Secrets</h3>
        <secrets-setup .topology=${this.topology} .workspace=${this.workspace} .client=${this.client}></secrets-setup>
      ` : ''}
      <div class="nav-buttons" style="margin-top: 16px;">
        <div class="btn" @click=${this.back}>Back</div>
        <div class="btn primary" @click=${this.complete}>Finish</div>
      </div>
    `;
  }
}
