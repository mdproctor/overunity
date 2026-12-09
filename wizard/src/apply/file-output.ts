import { LitElement, html, css, nothing } from 'lit';
import { customElement, property, state } from 'lit/decorators.js';
import type { Topology, Workspace, RuntimeMode } from '../shared/types.js';
import {
  generatePipelineYaml, generateOverunityYaml, generateWorkflowYaml,
} from '../shared/yaml-generator.js';

export interface GeneratedFile {
  path: string;
  content: string;
}

export function generateFiles(topology: Topology, workspace?: Workspace): GeneratedFile[] {
  return [
    { path: 'pipeline.yaml', content: generatePipelineYaml(topology) },
    { path: 'overunity.yaml', content: generateOverunityYaml(topology, workspace) },
    { path: '.github/workflows/ci.yml', content: generateWorkflowYaml(topology) },
  ];
}

export function generateReadme(files: GeneratedFile[]): string {
  const listing = files.map(f => `  ${f.path}`).join('\n');
  return `# Overunity Configuration

Extract this archive into the root of your repository.

## Files included

${listing}

## Setup

1. Extract the zip into your project root
2. Commit and push the files
3. The CI workflow will trigger on push to main

For more information, see https://github.com/mdproctor/overunity
`;
}

type WriteStatus = 'pending' | 'writing' | 'done' | 'error';

interface FileState {
  path: string;
  content: string;
  existingContent: string | null;
  writeStatus: WriteStatus;
  error?: string;
}

export function statusIcon(status: WriteStatus): string {
  switch (status) {
    case 'done': return '✓';
    case 'writing': return '●';
    case 'pending': return '○';
    case 'error': return '✗';
  }
}

export function statusLabel(status: WriteStatus): string {
  switch (status) {
    case 'done': return 'written';
    case 'writing': return 'writing…';
    case 'pending': return 'pending';
    case 'error': return 'error';
  }
}

export function allWritten(states: FileState[]): boolean {
  return states.length > 0 && states.every(s => s.writeStatus === 'done');
}

export function hasErrors(states: FileState[]): boolean {
  return states.some(s => s.writeStatus === 'error');
}

async function getSubdirectory(
  root: FileSystemDirectoryHandle,
  segments: string[],
): Promise<FileSystemDirectoryHandle> {
  let dir = root;
  for (const seg of segments) {
    dir = await dir.getDirectoryHandle(seg, { create: true });
  }
  return dir;
}

async function writeFileToDirectory(
  root: FileSystemDirectoryHandle,
  filePath: string,
  content: string,
): Promise<void> {
  const parts = filePath.split('/');
  const fileName = parts.pop()!;
  const dir = parts.length > 0 ? await getSubdirectory(root, parts) : root;
  const fileHandle = await dir.getFileHandle(fileName, { create: true });
  const writable = await fileHandle.createWritable();
  try {
    await writable.write(content);
  } finally {
    await writable.close();
  }
}

async function readExistingFile(
  root: FileSystemDirectoryHandle,
  filePath: string,
): Promise<string | null> {
  try {
    const parts = filePath.split('/');
    const fileName = parts.pop()!;
    let dir = root;
    for (const seg of parts) {
      dir = await dir.getDirectoryHandle(seg);
    }
    const fileHandle = await dir.getFileHandle(fileName);
    const file = await fileHandle.getFile();
    return await file.text();
  } catch {
    return null;
  }
}

@customElement('file-output')
export class FileOutput extends LitElement {
  @property({ attribute: false }) topology!: Topology;
  @property({ attribute: false }) workspace?: Workspace;
  @property() runtimeMode: RuntimeMode = 'download';

  @state() private dirHandle: FileSystemDirectoryHandle | null = null;
  @state() private dirName = '';
  @state() private fileStates: FileState[] = [];
  @state() private expandedDiff: string | null = null;
  @state() private showCopyPaste = false;
  @state() private copiedPath: string | null = null;

  static override styles = css`
    :host { display: block; }
    .section-title { font-size: 12px; font-weight: 600; margin-bottom: 8px; color: var(--text); }
    .dir-select { display: flex; align-items: center; gap: 8px; margin-bottom: 16px; }
    .dir-name { font-size: 11px; color: var(--muted); font-family: monospace; }
    .file-list { display: flex; flex-direction: column; gap: 4px; margin-bottom: 16px; }
    .file-row { display: flex; align-items: center; gap: 8px; padding: 6px 10px;
      background: var(--surface); border: 1px solid var(--border); border-radius: 4px;
      font-size: 11px; }
    .file-path { flex: 1; font-family: monospace; color: var(--text); }
    .file-badge { font-size: 9px; padding: 1px 5px; border-radius: 6px; font-weight: 600; }
    .badge-new { background: rgba(59,130,246,0.15); color: var(--blue); }
    .badge-exists { background: rgba(240,185,11,0.15); color: var(--yellow, #f0b90b); }
    .file-status { font-size: 10px; color: var(--muted); min-width: 60px; text-align: right; }
    .file-status.done { color: var(--green, #3fb950); }
    .file-status.error { color: var(--red, #f85149); }
    .diff-toggle { font-size: 10px; color: var(--blue); cursor: pointer; text-decoration: underline; }
    .diff-block { margin: 4px 0 8px 0; padding: 8px; background: var(--surface2, #1c2128);
      border: 1px solid var(--border); border-radius: 4px; font-size: 10px;
      font-family: monospace; white-space: pre-wrap; overflow-x: auto; max-height: 300px;
      overflow-y: auto; }
    .diff-line-add { color: var(--green, #3fb950); }
    .diff-line-remove { color: var(--red, #f85149); }
    .diff-line-context { color: var(--muted); }
    .actions { display: flex; gap: 8px; margin-top: 12px; }
    .btn { padding: 6px 12px; border-radius: 4px; font-size: 11px; cursor: pointer;
      border: 1px solid var(--border); background: var(--surface); color: var(--text); }
    .btn:hover { background: var(--surface2, #1c2128); }
    .btn.primary { background: var(--blue); border-color: var(--blue); color: white; }
    .btn.primary:hover { opacity: 0.9; }
    .btn:disabled, .btn[disabled] { opacity: 0.5; cursor: default; }
    .success-msg { font-size: 11px; color: var(--green, #3fb950); margin-top: 8px; }
    .error-msg { font-size: 11px; color: var(--red, #f85149); margin-top: 4px; }
    .copy-section { margin-top: 16px; border-top: 1px solid var(--border); padding-top: 12px; }
    .copy-toggle { font-size: 11px; color: var(--blue); cursor: pointer; }
    .copy-file { margin-bottom: 12px; }
    .copy-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
    .copy-path { font-size: 11px; font-family: monospace; color: var(--text); font-weight: 600; }
    .copy-btn { font-size: 10px; padding: 2px 8px; border-radius: 4px; cursor: pointer;
      border: 1px solid var(--border); background: var(--surface); color: var(--muted); }
    .copy-btn.copied { border-color: var(--green, #3fb950); color: var(--green, #3fb950); }
    .code-block { padding: 8px; background: var(--surface2, #1c2128);
      border: 1px solid var(--border); border-radius: 4px; font-size: 10px;
      font-family: monospace; white-space: pre-wrap; overflow-x: auto; max-height: 200px;
      overflow-y: auto; color: var(--text); }
    .hint { font-size: 10px; color: var(--muted); margin-top: 4px; }
    .runtime-badge { font-size: 10px; padding: 2px 6px; border-radius: 8px;
      background: rgba(59,130,246,0.15); color: var(--blue); }
  `;

  private getFiles(): GeneratedFile[] {
    return generateFiles(this.topology, this.workspace);
  }

  private async selectDirectory() {
    try {
      const handle = await window.showDirectoryPicker({ mode: 'readwrite' });
      this.dirHandle = handle;
      this.dirName = handle.name;
      await this.scanExistingFiles();
    } catch {
      // User cancelled the picker
    }
  }

  private async scanExistingFiles() {
    if (!this.dirHandle) return;
    const files = this.getFiles();
    const states: FileState[] = [];
    for (const f of files) {
      const existing = await readExistingFile(this.dirHandle, f.path);
      states.push({
        path: f.path,
        content: f.content,
        existingContent: existing,
        writeStatus: 'pending',
      });
    }
    this.fileStates = states;
  }

  private async writeAllFiles() {
    if (!this.dirHandle) return;
    const updated = [...this.fileStates];
    for (let i = 0; i < updated.length; i++) {
      updated[i] = { ...updated[i], writeStatus: 'writing' };
      this.fileStates = [...updated];
      try {
        await writeFileToDirectory(this.dirHandle, updated[i].path, updated[i].content);
        updated[i] = { ...updated[i], writeStatus: 'done' };
      } catch (err) {
        updated[i] = {
          ...updated[i],
          writeStatus: 'error',
          error: err instanceof Error ? err.message : 'Write failed',
        };
      }
      this.fileStates = [...updated];
    }
  }

  private async downloadZip() {
    const JSZip = (await import('jszip')).default;
    const zip = new JSZip();
    const files = this.getFiles();
    for (const f of files) {
      zip.file(f.path, f.content);
    }
    zip.file('README.md', generateReadme(files));
    const blob = await zip.generateAsync({ type: 'blob' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `overunity-config-${this.topology.name || 'project'}.zip`;
    a.click();
    URL.revokeObjectURL(url);
  }

  private async copyFile(path: string, content: string) {
    await navigator.clipboard.writeText(content);
    this.copiedPath = path;
    setTimeout(() => { if (this.copiedPath === path) this.copiedPath = null; }, 2000);
  }

  private toggleDiff(path: string) {
    this.expandedDiff = this.expandedDiff === path ? null : path;
  }

  override render() {
    return html`
      ${this.runtimeMode === 'browser' ? this.renderFsAccess() : this.renderDownload()}
      ${this.renderCopyPaste()}
    `;
  }

  private renderFsAccess() {
    return html`
      <div class="section-title">Write to project directory <span class="runtime-badge">File System Access</span></div>
      <div class="dir-select">
        <div class="btn primary" @click=${this.selectDirectory}>
          ${this.dirHandle ? 'Change Directory' : 'Select Project Directory'}
        </div>
        ${this.dirName ? html`<span class="dir-name">${this.dirName}/</span>` : nothing}
      </div>

      ${this.dirHandle ? html`
        <div class="file-list">
          ${this.fileStates.map(fs => this.renderFileRow(fs))}
        </div>
        <div class="actions">
          <div class="btn primary"
            @click=${this.writeAllFiles}
            ?disabled=${allWritten(this.fileStates)}>
            ${allWritten(this.fileStates) ? 'Files Written' : 'Write Files'}
          </div>
        </div>
        ${allWritten(this.fileStates)
          ? html`<div class="success-msg">All files written to ${this.dirName}/</div>`
          : nothing}
      ` : html`
        <div class="hint">Select the root directory of your project to write configuration files directly.</div>
      `}
    `;
  }

  private renderFileRow(fs: FileState) {
    const hasExisting = fs.existingContent !== null;
    const changed = hasExisting && fs.existingContent !== fs.content;
    return html`
      <div class="file-row">
        <span class="file-path">${fs.path}</span>
        ${hasExisting
          ? html`<span class="file-badge badge-exists">exists</span>`
          : html`<span class="file-badge badge-new">new</span>`}
        ${changed
          ? html`<span class="diff-toggle" @click=${() => this.toggleDiff(fs.path)}>
              ${this.expandedDiff === fs.path ? 'Hide diff' : 'Compare'}
            </span>`
          : nothing}
        <span class="file-status ${fs.writeStatus}">
          ${statusIcon(fs.writeStatus)} ${statusLabel(fs.writeStatus)}
        </span>
      </div>
      ${this.expandedDiff === fs.path && fs.existingContent !== null
        ? html`<div class="diff-block">${this.renderDiff(fs.existingContent, fs.content)}</div>`
        : nothing}
      ${fs.writeStatus === 'error' && fs.error
        ? html`<div class="error-msg">${fs.error}</div>`
        : nothing}
    `;
  }

  private renderDiff(existing: string, generated: string) {
    const oldLines = existing.split('\n');
    const newLines = generated.split('\n');
    const maxLen = Math.max(oldLines.length, newLines.length);
    const result: unknown[] = [];
    for (let i = 0; i < maxLen; i++) {
      const oldLine = i < oldLines.length ? oldLines[i] : undefined;
      const newLine = i < newLines.length ? newLines[i] : undefined;
      if (oldLine === newLine) {
        result.push(html`<div class="diff-line-context">  ${oldLine}</div>`);
      } else {
        if (oldLine !== undefined) {
          result.push(html`<div class="diff-line-remove">- ${oldLine}</div>`);
        }
        if (newLine !== undefined) {
          result.push(html`<div class="diff-line-add">+ ${newLine}</div>`);
        }
      }
    }
    return result;
  }

  private renderDownload() {
    if (this.runtimeMode === 'browser') return nothing;
    const files = this.getFiles();
    return html`
      <div class="section-title">Download configuration</div>
      <div class="hint" style="margin-bottom: 12px;">
        Download a zip file containing all configuration files. Extract into your project root.
      </div>
      <div class="file-list">
        ${files.map(f => html`
          <div class="file-row">
            <span class="file-path">${f.path}</span>
            <span class="file-status" style="color: var(--muted);">${f.content.length} bytes</span>
          </div>
        `)}
      </div>
      <div class="actions">
        <div class="btn primary" @click=${this.downloadZip}>Download ZIP</div>
      </div>
    `;
  }

  private renderCopyPaste() {
    const files = this.getFiles();
    return html`
      <div class="copy-section">
        <span class="copy-toggle" @click=${() => { this.showCopyPaste = !this.showCopyPaste; }}>
          ${this.showCopyPaste ? 'Hide' : 'Or copy files manually'}
        </span>
        ${this.showCopyPaste ? html`
          ${files.map(f => html`
            <div class="copy-file">
              <div class="copy-header">
                <span class="copy-path">${f.path}</span>
                <div class="copy-btn ${this.copiedPath === f.path ? 'copied' : ''}"
                  @click=${() => this.copyFile(f.path, f.content)}>
                  ${this.copiedPath === f.path ? 'Copied!' : 'Copy'}
                </div>
              </div>
              <div class="code-block">${f.content}</div>
            </div>
          `)}
        ` : nothing}
      </div>
    `;
  }
}
