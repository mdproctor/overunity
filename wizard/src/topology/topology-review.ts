import { LitElement, html, css } from 'lit';
import { customElement, property, state } from 'lit/decorators.js';
import type { Topology } from '../shared/types.js';
import {
  generatePipelineYaml, generateOverunityYaml, generateWorkflowYaml,
} from '../shared/yaml-generator.js';

type TabName = 'pipeline' | 'overunity' | 'workflow';

const TAB_FILENAMES: Record<TabName, string> = {
  pipeline: 'pipeline.yaml',
  overunity: 'overunity.yaml',
  workflow: '.github/workflows/ci.yml',
};

@customElement('topology-review')
export class TopologyReview extends LitElement {
  @property({ attribute: false }) topology!: Topology;
  @state() private activeTab: TabName = 'pipeline';

  static override styles = css`
    :host { display: block; padding: 12px; }
    .tabs { display: flex; gap: 2px; margin-bottom: 12px; }
    .tab { padding: 6px 12px; font-size: 11px; cursor: pointer;
      border-radius: 4px 4px 0 0; background: var(--surface);
      border: 1px solid var(--border); border-bottom: none; color: var(--muted); }
    .tab.active { background: var(--surface2, #1c2128); color: var(--text);
      font-weight: 600; }
    .content { background: var(--surface2, #1c2128); border: 1px solid var(--border);
      border-radius: 0 8px 8px 8px; padding: 16px; }
    pre { font-size: 11px; line-height: 1.5; overflow-x: auto; white-space: pre-wrap; }
    .actions { display: flex; gap: 8px; margin-top: 12px; }
    .btn { padding: 6px 12px; border-radius: 4px; font-size: 11px; cursor: pointer;
      border: 1px solid var(--border); background: var(--surface); color: var(--text); }
    .btn:hover { background: var(--surface2, #1c2128); }
    .btn.primary { background: var(--blue); border-color: var(--blue); color: white; }
  `;

  private getYaml(): string {
    switch (this.activeTab) {
      case 'pipeline': return generatePipelineYaml(this.topology);
      case 'overunity': return generateOverunityYaml(this.topology);
      case 'workflow': return generateWorkflowYaml(this.topology);
    }
  }

  private async copyToClipboard() {
    await navigator.clipboard.writeText(this.getYaml());
  }

  private download() {
    const blob = new Blob([this.getYaml()], { type: 'text/yaml' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = TAB_FILENAMES[this.activeTab].replace(/\//g, '-');
    a.click();
    URL.revokeObjectURL(url);
  }

  private downloadAll() {
    const files = [
      { name: 'pipeline.yaml', content: generatePipelineYaml(this.topology) },
      { name: 'overunity.yaml', content: generateOverunityYaml(this.topology) },
      { name: 'ci.yml', content: generateWorkflowYaml(this.topology) },
    ];
    for (const f of files) {
      const blob = new Blob([f.content], { type: 'text/yaml' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = f.name;
      a.click();
      URL.revokeObjectURL(url);
    }
  }

  override render() {
    const tabs: TabName[] = ['pipeline', 'overunity', 'workflow'];
    return html`
      <div class="tabs">
        ${tabs.map(tab => html`
          <div class="tab ${this.activeTab === tab ? 'active' : ''}"
            @click=${() => { this.activeTab = tab; }}>
            ${TAB_FILENAMES[tab]}
          </div>
        `)}
      </div>
      <div class="content">
        <pre>${this.getYaml()}</pre>
      </div>
      <div class="actions">
        <div class="btn" @click=${this.copyToClipboard}>Copy</div>
        <div class="btn" @click=${this.download}>Download</div>
        <div class="btn primary" @click=${this.downloadAll}>Download All</div>
      </div>
    `;
  }
}
