import { LitElement, html, css } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { InfraConfig } from '../shared/types.js';

@customElement('infra-list')
export class InfraList extends LitElement {
  @property({ attribute: false }) infrastructure: InfraConfig[] = [];

  static override styles = css`
    :host { display: block; }
    .item { padding: 6px 8px; border-radius: 4px; cursor: pointer; font-size: 12px;
      display: flex; align-items: center; gap: 6px; }
    .item:hover { background: var(--surface2, #1c2128); }
    .label { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .badge { font-size: 9px; padding: 1px 5px; border-radius: 8px; }
    .badge.configured { background: rgba(59,130,246,0.15); color: var(--blue, #58a6ff); }
    .badge.deployed { background: rgba(63,185,80,0.15); color: var(--green, #3fb950); }
    .badge.deploying { background: rgba(210,153,34,0.15); color: var(--yellow, #d2992a); }
    .badge.error { background: rgba(248,81,73,0.15); color: var(--red, #f85149); }
    .add-btn { padding: 6px 8px; border-radius: 4px; cursor: pointer; font-size: 11px;
      color: var(--blue, #58a6ff); border: 1px dashed var(--border); text-align: center;
      margin-top: 4px; }
    .add-btn:hover { background: rgba(59,130,246,0.1); }
  `;

  private selectInfra(id: string) {
    this.dispatchEvent(new CustomEvent('infra-select', {
      detail: { id }, bubbles: true, composed: true,
    }));
  }

  override render() {
    return html`
      ${this.infrastructure.map(infra => html`
        <div class="item" @click=${() => this.selectInfra(infra.id)}>
          <span class="label">${infra.type}: ${infra.implementation}</span>
          <span class="badge ${infra.status}">${infra.status}</span>
        </div>
      `)}
      <div class="add-btn" @click=${() => this.dispatchEvent(new CustomEvent('infra-add', { bubbles: true, composed: true }))}>
        + Add backend
      </div>
    `;
  }
}
