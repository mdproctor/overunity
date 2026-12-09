import { LitElement, html, css } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { ScannedRepo } from '../github/org-scanner.js';

@customElement('repo-selector')
export class RepoSelector extends LitElement {
  @property({ attribute: false }) repos: ScannedRepo[] = [];
  @property({ type: Boolean }) loading = false;

  static override styles = css`
    :host { display: block; }
    .repo-list { margin-top: 8px; }
    .repo-row { display: flex; align-items: center; gap: 8px; padding: 6px 8px;
      border-radius: 4px; margin-bottom: 2px; }
    .repo-row:hover { background: var(--surface2, #1c2128); }
    .repo-name { flex: 1; font-size: 12px; }
    .provider-badge { font-size: 9px; padding: 2px 6px; border-radius: 8px;
      background: rgba(59,130,246,0.15); color: var(--blue); text-transform: uppercase; }
    .language { font-size: 10px; color: var(--muted); }
    .loading { text-align: center; padding: 20px; color: var(--muted); font-size: 12px; }
    input[type="checkbox"] { accent-color: var(--blue); }
  `;

  private toggle(index: number) {
    const updated = [...this.repos];
    updated[index] = { ...updated[index], selected: !updated[index].selected };
    this.repos = updated;
    this.dispatchEvent(new CustomEvent('repos-changed', {
      detail: { repos: updated }, bubbles: true, composed: true,
    }));
  }

  override render() {
    if (this.loading) return html`<div class="loading">Scanning repos...</div>`;
    if (this.repos.length === 0) return html`<div class="loading">No repos found</div>`;
    return html`
      <div class="repo-list">
        ${this.repos.map((r, i) => html`
          <div class="repo-row">
            <input type="checkbox" ?checked=${r.selected} @change=${() => this.toggle(i)}>
            <span class="repo-name">${r.name}</span>
            <span class="provider-badge">${r.provider}</span>
            ${r.language ? html`<span class="language">${r.language}</span>` : ''}
          </div>
        `)}
      </div>
    `;
  }
}
