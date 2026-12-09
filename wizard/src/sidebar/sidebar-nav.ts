import { LitElement, html, css } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { Topology, InfraConfig } from '../shared/types.js';
import '../config/infra-list.js';

@customElement('sidebar-nav')
export class SidebarNav extends LitElement {
  @property({ attribute: false }) topologies: Topology[] = [];
  @property({ attribute: false }) infrastructure: InfraConfig[] = [];
  @property() activeId = '';

  static override styles = css`
    :host { display: block; padding: 12px; }
    .section { margin-bottom: 16px; }
    .section-title { font-size: 9px; font-weight: 700; text-transform: uppercase;
      letter-spacing: 1px; color: var(--muted); margin-bottom: 8px; padding: 0 8px; }
    .item { padding: 6px 8px; border-radius: 4px; cursor: pointer; font-size: 12px;
      display: flex; align-items: center; gap: 6px; }
    .item:hover { background: var(--surface2, #1c2128); }
    .item.active { background: var(--blue); color: white; }
    .item .count { font-size: 9px; color: var(--muted); margin-left: auto; }
    .add-btn { padding: 6px 8px; border-radius: 4px; cursor: pointer; font-size: 11px;
      color: var(--blue); border: 1px dashed var(--border); text-align: center;
      margin-top: 4px; }
    .add-btn:hover { background: rgba(59,130,246,0.1); }
    .stub { padding: 6px 8px; font-size: 11px; color: var(--muted); font-style: italic; }
    .logo { font-size: 14px; font-weight: 700; padding: 8px; margin-bottom: 12px;
      border-bottom: 1px solid var(--border); }
  `;

  private selectTopology(id: string) {
    this.dispatchEvent(new CustomEvent('topology-select', { detail: { id }, bubbles: true, composed: true }));
  }

  private addTopology() {
    location.hash = '#/wizard';
  }

  override render() {
    return html`
      <div class="logo">overunity</div>

      <div class="section">
        <div class="section-title">Topologies</div>
        ${this.topologies.map(t => html`
          <div class="item ${t.id === this.activeId ? 'active' : ''}"
               @click=${() => this.selectTopology(t.id)}>
            ${t.name}
            <span class="count">${t.repos.length} repos</span>
          </div>
        `)}
        <div class="add-btn" @click=${this.addTopology}>+ Add topology</div>
      </div>

      <div class="section">
        <div class="section-title">Infrastructure</div>
        <infra-list
          .infrastructure=${this.infrastructure}
          @infra-select=${(e: CustomEvent<{ id: string }>) => {
            location.hash = `#/infra/${e.detail.id}`;
          }}
        ></infra-list>
      </div>

      <div class="section">
        <div class="section-title">Dashboards</div>
        <div class="stub">Coming soon</div>
      </div>
    `;
  }
}
