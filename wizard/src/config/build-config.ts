import { LitElement, html, css, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { JSONSchema } from './schema-form.js';
import './schema-form.js';

@customElement('build-config-editor')
export class BuildConfigEditor extends LitElement {
  @property({ attribute: false }) config: Record<string, unknown> = {};
  @property({ attribute: false }) baseSchema: JSONSchema = {};
  @property({ attribute: false }) providerSchema: JSONSchema = {};

  static override styles = css`
    :host { display: block; padding: 12px; }
    .section { margin-bottom: 16px; }
    .section-title { font-size: 10px; font-weight: 600; text-transform: uppercase;
      color: var(--muted); margin-bottom: 8px; letter-spacing: 0.5px; }
    .divider { border-top: 1px solid var(--border); margin: 12px 0; }
  `;

  private handleConfigChanged(e: CustomEvent<Record<string, unknown>>) {
    e.stopPropagation();
    const merged = { ...this.config, ...e.detail };
    this.dispatchEvent(new CustomEvent('config-changed', {
      detail: merged, bubbles: true, composed: true,
    }));
  }

  override render() {
    return html`
      <div class="section">
        <div class="section-title">Build Provider</div>
        <schema-form
          .schema=${this.providerSchema}
          .config=${this.config}
          discriminatorKey="provider"
          @config-changed=${this.handleConfigChanged}
        ></schema-form>
      </div>

      ${Object.keys(this.baseSchema.properties ?? {}).length > 0 ? html`
        <div class="divider"></div>
        <div class="section">
          <div class="section-title">Build Settings</div>
          <schema-form
            .schema=${this.baseSchema}
            .config=${this.config}
            @config-changed=${this.handleConfigChanged}
          ></schema-form>
        </div>
      ` : nothing}
    `;
  }
}
