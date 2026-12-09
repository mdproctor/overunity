import { LitElement, html, css } from 'lit';
import { customElement, property, state } from 'lit/decorators.js';
import type { Topology, Workspace } from '../shared/types.js';
import { SecretsManager, type SecretRequirement, type DistributeResult } from '../github/secrets-manager.js';
import type { GitHubClient } from '../github/github-client.js';

@customElement('secrets-setup')
export class SecretsSetup extends LitElement {
  @property({ attribute: false }) topology!: Topology;
  @property({ attribute: false }) workspace!: Workspace;
  @property({ attribute: false }) client!: GitHubClient;
  @state() private requirements: SecretRequirement[] = [];
  @state() private values: Record<string, string> = {};
  @state() private results: Record<string, DistributeResult> = {};
  @state() private distributing = false;

  static override styles = css`
    :host { display: block; }
    .secret-row { margin-bottom: 16px; padding: 12px; background: var(--surface);
      border: 1px solid var(--border); border-radius: 8px; }
    .secret-name { font-size: 12px; font-weight: 600; margin-bottom: 4px; }
    .secret-desc { font-size: 10px; color: var(--muted); margin-bottom: 8px; }
    .secret-input { width: 100%; padding: 6px; font-size: 11px; font-family: inherit;
      background: var(--surface2, #1c2128); border: 1px solid var(--border);
      border-radius: 4px; color: var(--text); }
    .secret-repos { font-size: 9px; color: var(--muted); margin-top: 4px; }
    .result { font-size: 10px; margin-top: 4px; }
    .result.success { color: var(--green); }
    .result.failure { color: var(--red); }
    .distribute-btn { padding: 8px 16px; border-radius: 4px; font-size: 12px;
      cursor: pointer; border: 1px solid var(--green); background: transparent;
      color: var(--green); margin-top: 12px; }
    .distribute-btn:hover { background: rgba(34,197,94,0.1); }
    .distribute-btn:disabled { opacity: 0.5; cursor: not-allowed; }
  `;

  override willUpdate(changed: Map<string, unknown>) {
    if (changed.has('topology') && this.topology) {
      const mgr = new SecretsManager(this.client);
      this.requirements = mgr.getRequiredSecrets(this.topology, this.workspace);
    }
  }

  private async distribute() {
    this.distributing = true;
    const mgr = new SecretsManager(this.client);
    for (const req of this.requirements) {
      const value = this.values[req.name];
      if (!value) continue;
      const result = await mgr.distributeSecret(this.topology.org, req.repos, req.name, value);
      this.results = { ...this.results, [req.name]: result };
    }
    this.distributing = false;
  }

  override render() {
    return html`
      <p style="font-size: 11px; color: var(--muted); margin-bottom: 12px;">
        These secrets need to be set on your repos for overunity to work.
        Enter values and click Distribute to set them via the GitHub API.
      </p>
      ${this.requirements.map(req => html`
        <div class="secret-row">
          <div class="secret-name">${req.name}</div>
          <div class="secret-desc">${req.description}</div>
          <input class="secret-input" type="password" placeholder="Enter value..."
            .value=${this.values[req.name] ?? ''}
            @input=${(e: InputEvent) => { this.values = { ...this.values, [req.name]: (e.target as HTMLInputElement).value }; }}>
          <div class="secret-repos">Repos: ${req.repos.join(', ')}</div>
          ${this.results[req.name] ? this.renderResult(this.results[req.name]) : ''}
        </div>
      `)}
      <button class="distribute-btn" ?disabled=${this.distributing}
        @click=${this.distribute}>
        ${this.distributing ? 'Distributing...' : 'Distribute Secrets'}
      </button>
    `;
  }

  private renderResult(result: DistributeResult) {
    return html`
      ${result.successes.length > 0 ? html`
        <div class="result success">Set on: ${result.successes.join(', ')}</div>` : ''}
      ${result.failures.map(f => html`
        <div class="result failure">Failed on ${f.repo}: ${f.error}</div>`)}
    `;
  }
}
