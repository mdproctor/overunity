import { LitElement, html } from 'lit';
import { customElement } from 'lit/decorators.js';

@customElement('overunity-console')
export class OverunityConsole extends LitElement {
  override render() {
    return html`<div>Overunity Console</div>`;
  }
}
