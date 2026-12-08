import { LitElement, html, css } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { RepoEntry } from '../shared/types.js';

@customElement('repo-palette')
export class RepoPalette extends LitElement {
  @property({ attribute: false }) repos: RepoEntry[] = [];
  @property({ attribute: false }) placedRepoNames: Set<string> = new Set();

  static override styles = css`
    :host { display: block; padding: 8px; }
    .title { font-size: 9px; font-weight: 700; text-transform: uppercase;
      letter-spacing: 1px; color: var(--muted); margin-bottom: 8px; }
    .group { margin-bottom: 12px; }
    .group-name { font-size: 10px; font-weight: 600; color: var(--muted);
      margin-bottom: 4px; padding: 2px 0; }
    .repo { padding: 4px 8px; border-radius: 4px; font-size: 11px; cursor: pointer;
      margin-bottom: 2px; }
    .repo:hover { background: var(--surface2, #1c2128); }
    .repo.placed { color: var(--muted); text-decoration: line-through; cursor: default; }
  `;

  private addRepo(repo: RepoEntry) {
    if (this.placedRepoNames.has(repo.name)) return;
    this.dispatchEvent(new CustomEvent('repo-add', {
      detail: { repo }, bubbles: true, composed: true,
    }));
  }

  override render() {
    const groups = new Map<string, RepoEntry[]>();
    for (const r of this.repos) {
      const key = r.provider;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(r);
    }

    return html`
      <div class="title">Repos</div>
      ${[...groups.entries()].map(([provider, repos]) => html`
        <div class="group">
          <div class="group-name">${provider}</div>
          ${repos.map(r => html`
            <div class="repo ${this.placedRepoNames.has(r.name) ? 'placed' : ''}"
              @click=${() => this.addRepo(r)}>
              ${r.name}
            </div>
          `)}
        </div>
      `)}
    `;
  }
}
