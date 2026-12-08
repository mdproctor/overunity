import { LitElement, html, css } from 'lit';
import { customElement, property, state } from 'lit/decorators.js';
import { PipelineGridModel } from './pipeline-grid-model.js';
import type { Topology, RepoEntry } from '../shared/types.js';
import { generatePipelineYaml } from '../shared/yaml-generator.js';
import { autoSuggest } from './auto-suggest.js';
import './pipeline-grid.js';
import './repo-palette.js';

@customElement('topology-builder')
export class TopologyBuilder extends LitElement {
  @property({ attribute: false }) topology!: Topology;
  @state() private model = new PipelineGridModel();
  @state() private selectedCellId: string | null = null;
  @state() private previewYaml = '';

  static override styles = css`
    :host { display: flex; height: 100%; gap: 12px; }
    .palette { width: 180px; min-width: 180px; border-right: 1px solid var(--border);
      overflow-y: auto; }
    .builder { flex: 1; display: flex; flex-direction: column; gap: 12px;
      overflow-y: auto; }
    .grid-area { flex: 1; }
    .preview { background: var(--surface); border: 1px solid var(--border);
      border-radius: 8px; padding: 12px; max-height: 200px; overflow-y: auto; }
    .preview-title { font-size: 9px; font-weight: 700; text-transform: uppercase;
      color: var(--muted); margin-bottom: 8px; }
    .preview pre { font-size: 10px; color: var(--text); white-space: pre-wrap; }
    .props { width: 220px; min-width: 220px; border-left: 1px solid var(--border);
      padding: 12px; overflow-y: auto; }
    .props-title { font-size: 9px; font-weight: 700; text-transform: uppercase;
      color: var(--muted); margin-bottom: 8px; }
    .props-empty { font-size: 11px; color: var(--muted); font-style: italic; }
    .auto-btn { font-size: 10px; color: var(--green); cursor: pointer;
      padding: 4px 8px; border: 1px solid var(--green); border-radius: 4px;
      text-align: center; margin-bottom: 8px; background: transparent; }
    .auto-btn:hover { background: rgba(34,197,94,0.1); }
  `;

  override willUpdate(changed: Map<string, unknown>) {
    if (changed.has('topology') && this.topology) {
      this.initFromTopology();
    }
  }

  private initFromTopology() {
    this.model = new PipelineGridModel();
    for (const level of this.topology.levels) {
      this.model.addLevel(level.id);
      for (const stack of level.stacks) {
        for (const repo of stack.repos) {
          this.model.addRepo(repo, level.id);
        }
      }
    }
    this.updatePreview();
  }

  private handleRepoAdd(e: CustomEvent<{ repo: RepoEntry }>) {
    const dividers = this.model.getDividers();
    const targetLevel = dividers.length > 0 ? dividers[dividers.length - 1].levelId : undefined;
    if (!targetLevel) {
      this.model.addLevel('L0');
    }
    this.model.addRepo(e.detail.repo.name, targetLevel ?? 'L0');
    this.requestUpdate();
    this.updatePreview();
  }

  private handleGridChanged() {
    this.requestUpdate();
    this.updatePreview();
  }

  private handleCellSelect(e: CustomEvent<{ id: string }>) {
    this.selectedCellId = e.detail.id;
  }

  private handleAutoSuggest() {
    const levels = autoSuggest(this.topology.repos, []);
    this.model = new PipelineGridModel();
    for (const level of levels) {
      this.model.addLevel(level.id);
      for (const stack of level.stacks) {
        for (const repo of stack.repos) {
          this.model.addRepo(repo, level.id);
        }
      }
    }
    this.updatePreview();
  }

  private updatePreview() {
    const levels = this.model.toLevels();
    const previewTopology = { ...this.topology, levels };
    this.previewYaml = generatePipelineYaml(previewTopology);
  }

  private getPlacedRepoNames(): Set<string> {
    return new Set(this.model.getCells().map(c => c.id));
  }

  override render() {
    return html`
      <div class="palette">
        <repo-palette
          .repos=${this.topology?.repos ?? []}
          .placedRepoNames=${this.getPlacedRepoNames()}
          @repo-add=${this.handleRepoAdd}
        ></repo-palette>
      </div>
      <div class="builder">
        <div class="grid-area">
          <button class="auto-btn" @click=${this.handleAutoSuggest}>Auto-assign levels</button>
          <pipeline-grid
            .model=${this.model}
            @grid-changed=${this.handleGridChanged}
            @cell-select=${this.handleCellSelect}
          ></pipeline-grid>
        </div>
        <div class="preview">
          <div class="preview-title">Pipeline Preview</div>
          <pre>${this.previewYaml}</pre>
        </div>
      </div>
      <div class="props">
        <div class="props-title">Properties</div>
        ${this.selectedCellId
          ? html`<div>Selected: ${this.selectedCellId}</div>`
          : html`<div class="props-empty">Select a repo</div>`}
      </div>
    `;
  }
}
