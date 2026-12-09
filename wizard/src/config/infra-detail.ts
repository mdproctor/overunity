import { LitElement, html, css } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { InfraConfig, RuntimeMode } from '../shared/types.js';
import './backend-config.js';

@customElement('infra-detail')
export class InfraDetail extends LitElement {
  @property({ attribute: false }) infra!: InfraConfig;
  @property({ attribute: false }) schema: import('./schema-form.js').JSONSchema = {};
  @property() discriminatorKey = 'backend';
  @property() runtimeMode: RuntimeMode = 'download';

  static override styles = css`
    :host { display: block; max-width: 600px; }
    .header { display: flex; align-items: center; gap: 8px; margin-bottom: 16px; }
    .title { font-size: 14px; font-weight: 600; }
    .badge { font-size: 10px; padding: 2px 6px; border-radius: 8px; }
    .badge.configured { background: rgba(59,130,246,0.15); color: var(--blue, #58a6ff); }
    .badge.deployed { background: rgba(63,185,80,0.15); color: var(--green, #3fb950); }
    .badge.deploying { background: rgba(210,153,34,0.15); color: var(--yellow, #d2992a); }
    .badge.error { background: rgba(248,81,73,0.15); color: var(--red, #f85149); }
  `;

  private handleConfigChanged(e: CustomEvent<Record<string, unknown>>) {
    e.stopPropagation();
    this.dispatchEvent(new CustomEvent('infra-config-changed', {
      detail: { id: this.infra.id, config: e.detail },
      bubbles: true, composed: true,
    }));
  }

  override render() {
    if (!this.infra) return html``;
    return html`
      <div class="header">
        <span class="title">${this.infra.name}</span>
        <span class="badge ${this.infra.status}">${this.infra.status}</span>
      </div>
      <backend-config
        .category=${this.infra.type}
        .schema=${this.schema}
        .config=${this.infra.config as Record<string, unknown>}
        .discriminatorKey=${this.discriminatorKey}
        .runtimeMode=${this.runtimeMode}
        .deploySteps=${[]}
        .deployStatuses=${this.infra.deployState?.steps ?? []}
        @config-changed=${this.handleConfigChanged}
      ></backend-config>
    `;
  }
}
