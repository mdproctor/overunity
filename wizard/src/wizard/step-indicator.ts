import { LitElement, html, css } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { WizardStep } from './wizard-steps.js';

@customElement('step-indicator')
export class StepIndicator extends LitElement {
  @property({ attribute: false }) steps: WizardStep[] = [];

  static override styles = css`
    :host { display: block; padding: 12px 0; }
    .steps { display: flex; align-items: center; gap: 0; }
    .step { display: flex; align-items: center; gap: 6px; }
    .circle { width: 24px; height: 24px; border-radius: 50%; display: flex;
      align-items: center; justify-content: center; font-size: 10px;
      font-weight: 600; border: 2px solid var(--border); color: var(--muted); }
    .circle.done { background: var(--green); border-color: var(--green); color: white; }
    .circle.current { border-color: var(--blue); color: var(--blue); }
    .label { font-size: 10px; color: var(--muted); }
    .label.current { color: var(--text); font-weight: 600; }
    .label.done { color: var(--green); }
    .connector { width: 24px; height: 2px; background: var(--border); margin: 0 4px; }
    .connector.done { background: var(--green); }
  `;

  override render() {
    return html`
      <div class="steps">
        ${this.steps.map((s, i) => html`
          ${i > 0 ? html`<div class="connector ${s.status === 'done' || this.steps[i - 1].status === 'done' ? 'done' : ''}"></div>` : ''}
          <div class="step">
            <div class="circle ${s.status}">${s.status === 'done' ? '✓' : i + 1}</div>
            <span class="label ${s.status}">${s.label}</span>
          </div>
        `)}
      </div>
    `;
  }
}
