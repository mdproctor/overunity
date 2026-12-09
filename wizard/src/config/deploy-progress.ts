import { LitElement, html, css, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import type { DeployStep, DeployStepStatus } from '../shared/deploy-types.js';
import type { RuntimeMode } from '../shared/types.js';

export function statusIcon(status: DeployStepStatus['status']): string {
  switch (status) {
    case 'done': return '✓';
    case 'running': return '●';
    case 'pending': return '○';
    case 'error': return '✗';
    case 'skipped': return '–';
  }
}

export function canRetry(stepStatus: DeployStepStatus): boolean {
  return stepStatus.status === 'error';
}

export function canSkip(stepStatus: DeployStepStatus): boolean {
  return stepStatus.status === 'error' || stepStatus.status === 'pending';
}

export function isShellStep(step: DeployStep, runtimeMode: RuntimeMode): boolean {
  return step.requiresShell && runtimeMode === 'browser';
}

export function deploymentSummary(statuses: DeployStepStatus[]): {
  done: number;
  total: number;
  allDone: boolean;
  hasError: boolean;
} {
  const done = statuses.filter(s => s.status === 'done' || s.status === 'skipped').length;
  const hasError = statuses.some(s => s.status === 'error');
  return { done, total: statuses.length, allDone: done === statuses.length, hasError };
}

@customElement('deploy-progress')
export class DeployProgress extends LitElement {
  @property({ attribute: false }) steps: DeployStep[] = [];
  @property({ attribute: false }) stepStatuses: DeployStepStatus[] = [];
  @property() runtimeMode: RuntimeMode = 'download';

  static override styles = css`
    :host { display: block; margin-top: 12px; }
    h3 { font-size: 12px; margin: 0 0 8px; color: var(--text); }
    .step { display: flex; align-items: flex-start; gap: 8px; padding: 6px 0;
      border-bottom: 1px solid var(--border); font-size: 11px; }
    .step:last-child { border-bottom: none; }
    .icon { width: 16px; text-align: center; flex-shrink: 0; }
    .icon.done { color: var(--green, #3fb950); }
    .icon.running { color: var(--blue, #58a6ff); }
    .icon.error { color: var(--red, #f85149); }
    .icon.pending { color: var(--muted, #8b949e); }
    .icon.skipped { color: var(--muted, #8b949e); }
    .info { flex: 1; }
    .name { font-weight: 600; }
    .desc { font-size: 10px; color: var(--muted); }
    .error-msg { font-size: 10px; color: var(--red, #f85149); margin-top: 2px; }
    .status { font-size: 10px; color: var(--muted); text-align: right; min-width: 60px; }
    .actions { display: flex; gap: 6px; margin-top: 4px; }
    .actions button { font-size: 10px; padding: 2px 8px; cursor: pointer;
      border: 1px solid var(--border); border-radius: 3px;
      background: var(--surface); color: var(--text); }
    .actions button:hover { background: var(--surface2, #1c2128); }
    .shell-box { margin-top: 6px; padding: 8px; background: var(--surface);
      border: 1px solid var(--border); border-radius: 4px; font-family: monospace;
      font-size: 11px; display: flex; align-items: center; gap: 8px; }
    .shell-box code { flex: 1; }
    .shell-box button { font-size: 10px; padding: 2px 8px; cursor: pointer;
      border: 1px solid var(--border); border-radius: 3px;
      background: var(--surface); color: var(--text); }
    .shell-hint { font-size: 10px; color: var(--muted); margin-top: 4px; }
  `;

  private getStatus(stepId: string): DeployStepStatus {
    return this.stepStatuses.find(s => s.id === stepId) ?? { id: stepId, status: 'pending' };
  }

  private emitEvent(name: string, stepId: string) {
    this.dispatchEvent(new CustomEvent(name, {
      detail: { stepId }, bubbles: true, composed: true,
    }));
  }

  private renderStep(step: DeployStep) {
    const status = this.getStatus(step.id);
    const showShell = isShellStep(step, this.runtimeMode) && status.status !== 'done' && status.status !== 'skipped';

    return html`
      <div class="step">
        <span class="icon ${status.status}">${statusIcon(status.status)}</span>
        <div class="info">
          <div class="name">${step.name}</div>
          <div class="desc">${step.description}</div>
          ${status.error ? html`<div class="error-msg">${status.error}</div>` : nothing}
          ${showShell && step.shellCommand ? html`
            <div class="shell-box">
              <code>$ ${step.shellCommand}</code>
              <button @click=${() => navigator.clipboard?.writeText(step.shellCommand!)}>Copy</button>
            </div>
            <div class="shell-hint">Run this command, then click Done</div>
            <div class="actions">
              <button @click=${() => this.emitEvent('step-done', step.id)}>Done</button>
            </div>
          ` : nothing}
          ${canRetry(status) ? html`
            <div class="actions">
              <button @click=${() => this.emitEvent('step-retry', step.id)}>Retry</button>
              <button @click=${() => this.emitEvent('step-skip', step.id)}>Skip</button>
            </div>
          ` : nothing}
        </div>
        <span class="status">${status.status}</span>
      </div>
    `;
  }

  override render() {
    if (this.steps.length === 0) return nothing;
    const summary = deploymentSummary(this.stepStatuses);
    return html`
      <h3>Deployment ${summary.allDone ? '— Complete' : `— ${summary.done}/${summary.total}`}</h3>
      ${this.steps.map(s => this.renderStep(s))}
    `;
  }
}
