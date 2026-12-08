import { LitElement, html, css } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { BuildConfig } from '../shared/types.js';

@customElement('build-config-editor')
export class BuildConfigEditor extends LitElement {
  @property({ attribute: false }) config!: BuildConfig;

  static override styles = css`
    :host { display: block; padding: 12px; }
    .field { margin-bottom: 10px; }
    .field label { display: block; font-size: 10px; font-weight: 600;
      text-transform: uppercase; color: var(--muted); margin-bottom: 2px; }
    .field input, .field select { width: 100%; padding: 6px; font-size: 11px;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 4px; color: var(--text); font-family: inherit; }
  `;

  private emit(partial: Partial<BuildConfig>) {
    this.dispatchEvent(new CustomEvent('config-changed', {
      detail: { ...this.config, ...partial },
      bubbles: true, composed: true,
    }));
  }

  override render() {
    if (!this.config) return html``;
    return html`
      <div class="field">
        <label>Provider</label>
        <select .value=${this.config.provider}
          @change=${(e: Event) => this.emit({ provider: (e.target as HTMLSelectElement).value })}>
          ${['maven', 'npm', 'gradle', 'rust', 'dotnet', 'custom'].map(p =>
            html`<option value=${p} ?selected=${this.config.provider === p}>${p}</option>`
          )}
        </select>
      </div>
      <div class="field">
        <label>Java Version</label>
        <input type="text" .value=${this.config.javaVersion ?? ''}
          @input=${(e: InputEvent) => this.emit({ javaVersion: (e.target as HTMLInputElement).value || undefined })}>
      </div>
      <div class="field">
        <label>Node Version</label>
        <input type="text" .value=${this.config.nodeVersion ?? ''}
          @input=${(e: InputEvent) => this.emit({ nodeVersion: (e.target as HTMLInputElement).value || undefined })}>
      </div>
      <div class="field">
        <label>Base Modules (comma-separated)</label>
        <input type="text" .value=${this.config.baseModules.join(', ')}
          @input=${(e: InputEvent) => this.emit({
            baseModules: (e.target as HTMLInputElement).value.split(',').map(s => s.trim()).filter(Boolean),
          })}>
      </div>
      <div class="field">
        <label>Artifact Group</label>
        <input type="text" .value=${this.config.artifactGroup}
          @input=${(e: InputEvent) => this.emit({ artifactGroup: (e.target as HTMLInputElement).value })}>
      </div>
      <div class="field">
        <label>Test Timing</label>
        <select .value=${this.config.testTiming}
          @change=${(e: Event) => this.emit({ testTiming: (e.target as HTMLSelectElement).value as BuildConfig['testTiming'] })}>
          ${['skip', 'per-level', 'after-pipeline'].map(t =>
            html`<option value=${t} ?selected=${this.config.testTiming === t}>${t}</option>`
          )}
        </select>
      </div>
    `;
  }
}
