import { LitElement, html, css } from 'lit';
import { customElement, state } from 'lit/decorators.js';
import { WorkspaceStore } from './shared/state.js';
import type { Workspace } from './shared/types.js';
import './sidebar/sidebar-nav.js';
import './topology/topology-builder.js';
import './topology/topology-review.js';
import './wizard/setup-wizard.js';
import './config/build-config.js';
import './config/infra-detail.js';

export interface Route {
  view: 'home' | 'topology' | 'topology-review' | 'topology-config' | 'wizard' | 'infra' | 'dashboard';
  id?: string;
}

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#\/?/, '');
  if (!path) return { view: 'home' };

  const parts = path.split('/');
  if (parts[0] === 'wizard') return { view: 'wizard' };
  if (parts[0] === 'topology' && parts[1]) {
    if (parts[2] === 'review') return { view: 'topology-review', id: parts[1] };
    if (parts[2] === 'config') return { view: 'topology-config', id: parts[1] };
    return { view: 'topology', id: parts[1] };
  }
  if (parts[0] === 'infra' && parts[1]) return { view: 'infra', id: parts[1] };
  if (parts[0] === 'dashboard' && parts[1]) return { view: 'dashboard', id: parts[1] };
  return { view: 'home' };
}

interface ExtensionManifest {
  backends: Record<string, { composedSchema: any; implementations: any[] }>;
  providers: { composedSchema: any; baseSchema: any; implementations: any[] };
}

const DISCRIMINATOR_KEYS: Record<string, string> = {
  dashboard: 'backend', publish: 'target',
  events: 'backend', storage: 'backend', counter: 'backend',
};

@customElement('overunity-console')
export class OverunityConsole extends LitElement {
  @state() private route: Route = { view: 'home' };
  @state() private workspace: Workspace | null = null;
  @state() private manifest: ExtensionManifest | null = null;
  private store = new WorkspaceStore();

  static override styles = css`
    :host { display: flex; height: 100vh; width: 100vw; }
    .sidebar { width: 240px; min-width: 240px; border-right: 1px solid var(--border);
      background: var(--surface); overflow-y: auto; }
    .main { flex: 1; overflow-y: auto; padding: 20px; }
    .placeholder { color: var(--muted); text-align: center; margin-top: 40vh;
      font-size: 14px; }
  `;

  override connectedCallback() {
    super.connectedCallback();
    this.route = parseRoute(location.hash);
    window.addEventListener('hashchange', () => {
      this.route = parseRoute(location.hash);
    });
    this.loadWorkspace();
  }

  private async loadWorkspace() {
    this.workspace = await this.store.load();
    if (this.workspace.topologies.length === 0 && this.route.view === 'home') {
      location.hash = '#/wizard';
    }
    try {
      const res = await fetch('extensions-manifest.json');
      if (res.ok) this.manifest = await res.json();
    } catch { /* manifest unavailable in test */ }
  }

  private async handleWizardComplete(e: CustomEvent<{ topology: import('./shared/types.js').Topology }>) {
    const topology = e.detail.topology;
    await this.store.addTopology(topology);
    this.workspace = await this.store.load();
    location.hash = `#/topology/${topology.id}`;
  }

  private handleTopologySelect(e: CustomEvent<{ id: string }>) {
    location.hash = `#/topology/${e.detail.id}`;
  }

  override render() {
    return html`
      <div class="sidebar">
        <sidebar-nav
          .topologies=${this.workspace?.topologies ?? []}
          .infrastructure=${this.workspace?.infrastructure ?? []}
          .activeId=${this.route.id ?? ''}
          @topology-select=${this.handleTopologySelect}
        ></sidebar-nav>
      </div>
      <div class="main">
        ${this.renderContent()}
      </div>
    `;
  }

  private renderContent() {
    switch (this.route.view) {
      case 'wizard':
        return html`<setup-wizard @wizard-complete=${this.handleWizardComplete}></setup-wizard>`;
      case 'topology': {
        const topo = this.workspace?.topologies.find(t => t.id === this.route.id);
        if (!topo) return html`<div class="placeholder">Topology not found</div>`;
        return html`<topology-builder .topology=${topo}></topology-builder>`;
      }
      case 'topology-review': {
        const reviewTopo = this.workspace?.topologies.find(t => t.id === this.route.id);
        if (!reviewTopo) return html`<div class="placeholder">Topology not found</div>`;
        return html`<topology-review .topology=${reviewTopo}></topology-review>`;
      }
      case 'topology-config': {
        const configTopo = this.workspace?.topologies.find(t => t.id === this.route.id);
        if (!configTopo) return html`<div class="placeholder">Topology not found</div>`;
        return html`<build-config-editor
          .config=${configTopo.buildConfig}
          .providerSchema=${this.manifest?.providers.composedSchema ?? {}}
          .baseSchema=${this.manifest?.providers.baseSchema ?? {}}
          @config-changed=${(e: CustomEvent) => { configTopo.buildConfig = e.detail; this.store.save(this.workspace!); }}
        ></build-config-editor>`;
      }
      case 'infra': {
        const infra = this.workspace?.infrastructure.find(i => i.id === this.route.id);
        if (!infra) return html`<div class="placeholder">Infrastructure not found</div>`;
        const catManifest = this.manifest?.backends[infra.type];
        return html`<infra-detail
          .infra=${infra}
          .schema=${catManifest?.composedSchema ?? {}}
          .discriminatorKey=${DISCRIMINATOR_KEYS[infra.type] ?? 'backend'}
          @infra-config-changed=${(e: CustomEvent<{ id: string; config: Record<string, unknown> }>) => {
            infra.config = e.detail.config;
            this.store.save(this.workspace!);
          }}
        ></infra-detail>`;
      }
      case 'dashboard':
        return html`<div class="placeholder">Dashboard Config (future issue)</div>`;
      default:
        return html`<div class="placeholder">Select a topology or create a new one</div>`;
    }
  }
}
