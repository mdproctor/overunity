import { LitElement, html, css } from 'lit';
import { customElement, property, state } from 'lit/decorators.js';
import type { PipelineGridModel, LevelDivider, GhostClone } from './pipeline-grid-model.js';

@customElement('pipeline-grid')
export class PipelineGrid extends LitElement {
  @property({ attribute: false }) model!: PipelineGridModel;
  @state() private dragTarget: string | null = null;

  static override styles = css`
    :host { display: block; }
    .level-group { margin-bottom: 4px; }
    .level-header { display: flex; align-items: center; gap: 8px; padding: 4px 0;
      border-bottom: 1px solid var(--border); margin-bottom: 4px; }
    .level-id { font-size: 9px; font-weight: 700; color: var(--muted);
      text-transform: uppercase; min-width: 24px; }
    .level-cells { display: flex; gap: 4px; flex-wrap: wrap; min-height: 36px;
      padding: 4px; border-radius: 4px; transition: background 0.15s; }
    .level-cells.drag-over { background: rgba(59,130,246,0.1); }
    .cell { padding: 6px 10px; background: var(--surface2, #1c2128);
      border: 1px solid var(--border); border-radius: 4px; font-size: 11px;
      cursor: grab; user-select: none; white-space: nowrap; }
    .cell:hover { border-color: var(--blue); }
    .cell.dragging { opacity: 0.4; }
    .cell .slice-badge { font-size: 8px; color: var(--yellow); margin-left: 4px; }
    .cell.ghost { border-style: dashed; opacity: 0.7; }
    .add-level { font-size: 10px; color: var(--blue); cursor: pointer;
      padding: 4px 8px; border: 1px dashed var(--border); border-radius: 4px;
      text-align: center; margin-top: 8px; }
    .add-level:hover { background: rgba(59,130,246,0.1); }
  `;

  private handleDragStart(e: DragEvent, cellId: string) {
    e.dataTransfer?.setData('text/plain', cellId);
    this.dragTarget = cellId;
  }

  private handleDragOver(e: DragEvent) {
    e.preventDefault();
  }

  private handleDragEnter(e: DragEvent) {
    e.preventDefault();
    (e.currentTarget as HTMLElement).classList.add('drag-over');
  }

  private handleDragLeave(e: DragEvent) {
    (e.currentTarget as HTMLElement).classList.remove('drag-over');
  }

  private handleDrop(e: DragEvent, levelId: string) {
    e.preventDefault();
    (e.currentTarget as HTMLElement).classList.remove('drag-over');
    const repoId = e.dataTransfer?.getData('text/plain');
    if (repoId) {
      this.model.moveRepo(repoId, levelId);
      this.dragTarget = null;
      this.requestUpdate();
      this.dispatchEvent(new CustomEvent('grid-changed', { bubbles: true, composed: true }));
    }
  }

  private handleDragEnd() {
    this.dragTarget = null;
  }

  private addLevel() {
    this.model.addLevel();
    this.requestUpdate();
    this.dispatchEvent(new CustomEvent('grid-changed', { bubbles: true, composed: true }));
  }

  private selectCell(cellId: string) {
    this.dispatchEvent(new CustomEvent('cell-select', {
      detail: { id: cellId }, bubbles: true, composed: true,
    }));
  }

  override render() {
    const dividers = this.model.getDividers();
    return html`
      ${dividers.map(d => this.renderLevel(d))}
      <div class="add-level" @click=${this.addLevel}>+ Add Level</div>
    `;
  }

  private renderLevel(divider: LevelDivider) {
    const cells = this.model.getCellsForLevel(divider.levelId);
    return html`
      <div class="level-group">
        <div class="level-header">
          <span class="level-id">${divider.levelId}</span>
        </div>
        <div class="level-cells"
          @dragover=${this.handleDragOver}
          @dragenter=${this.handleDragEnter}
          @dragleave=${this.handleDragLeave}
          @drop=${(e: DragEvent) => this.handleDrop(e, divider.levelId)}>
          ${cells.map(c => html`
            <div class="cell ${c.id === this.dragTarget ? 'dragging' : ''}"
              draggable="true"
              @dragstart=${(e: DragEvent) => this.handleDragStart(e, c.id)}
              @dragend=${this.handleDragEnd}
              @click=${() => this.selectCell(c.id)}>
              ${c.id}
            </div>
          `)}
          ${this.model.getGhostClones()
            .filter(g => g.levelId === divider.levelId)
            .map(g => html`
              <div class="cell ghost" @click=${() => this.selectCell(g.sourceId)}>
                ${g.sourceId}
              </div>
            `)}
        </div>
      </div>
    `;
  }
}
