import { LitElement, html, css, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { BackendCategory, RuntimeMode } from '../shared/types.js';
import type { DeployProvider, DeployStep, DeployStepStatus } from '../shared/deploy-types.js';
import type { JSONSchema } from './schema-form.js';
import './schema-form.js';
import './deploy-progress.js';

@customElement('backend-config')
export class BackendConfig extends LitElement {
  @property({ attribute: false }) category!: BackendCategory;
  @property({ attribute: false }) schema: JSONSchema = {};
  @property({ attribute: false }) config: Record<string, unknown> = {};
  @property({ attribute: false }) deployProvider?: DeployProvider;
  @property({ attribute: false }) deploySteps: DeployStep[] = [];
  @property({ attribute: false }) deployStatuses: DeployStepStatus[] = [];
  @property() discriminatorKey = 'backend';
  @property() runtimeMode: RuntimeMode = 'download';

  static override styles = css`
    :host { display: block; padding: 12px; }
    .section-title { font-size: 10px; font-weight: 600; text-transform: uppercase;
      color: var(--muted); margin-bottom: 8px; letter-spacing: 0.5px; }
    .deploy-section { margin-top: 16px; padding-top: 12px;
      border-top: 1px solid var(--border); }
    .deploy-btn { padding: 6px 12px; font-size: 11px; cursor: pointer;
      border: 1px solid var(--blue, #58a6ff); border-radius: 4px;
      background: rgba(59,130,246,0.1); color: var(--blue, #58a6ff);
      margin-top: 8px; }
    .deploy-btn:hover { background: rgba(59,130,246,0.2); }
  `;

  private handleConfigChanged(e: CustomEvent<Record<string, unknown>>) {
    e.stopPropagation();
    this.dispatchEvent(new CustomEvent('config-changed', {
      detail: e.detail, bubbles: true, composed: true,
    }));
  }

  private requestDeploy() {
    this.dispatchEvent(new CustomEvent('deploy-requested', {
      detail: { category: this.category, config: this.config },
      bubbles: true, composed: true,
    }));
  }

  override render() {
    return html`
      <div class="section-title">${this.category} Configuration</div>
      <schema-form
        .schema=${this.schema}
        .config=${this.config}
        .discriminatorKey=${this.discriminatorKey}
        @config-changed=${this.handleConfigChanged}
      ></schema-form>

      ${this.deployProvider ? html`
        <div class="deploy-section">
          ${this.deploySteps.length > 0 ? html`
            <deploy-progress
              .steps=${this.deploySteps}
              .stepStatuses=${this.deployStatuses}
              .runtimeMode=${this.runtimeMode}
            ></deploy-progress>
          ` : html`
            <button class="deploy-btn" @click=${this.requestDeploy}>
              Deploy ${this.category}
            </button>
          `}
        </div>
      ` : nothing}
    `;
  }
}
