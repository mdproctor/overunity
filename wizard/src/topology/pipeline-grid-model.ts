import type { Level, Stack, SliceConfig } from '../shared/types.js';

export interface IdRect {
  id: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface LevelDivider {
  levelId: string;
  y: number;
  resume: boolean;
  timeout: number;
}

interface CellEntry {
  id: string;
  repoName: string;
  levelId: string;
  x: number;
}

export interface GhostClone {
  sourceId: string;
  levelId: string;
  x: number;
}

export class PipelineGridModel {
  private dividers: LevelDivider[] = [];
  private cells: CellEntry[] = [];
  private sliceConfigs = new Map<string, SliceConfig>();
  private ghostClones: GhostClone[] = [];

  addLevel(id?: string): LevelDivider {
    const levelId = id ?? `L${this.dividers.length}`;
    const y = this.dividers.length;
    const divider: LevelDivider = { levelId, y, resume: false, timeout: 30 };
    this.dividers.push(divider);
    return divider;
  }

  removeLevel(levelId: string): void {
    this.cells = this.cells.filter(c => c.levelId !== levelId);
    this.dividers = this.dividers.filter(d => d.levelId !== levelId);
    this.reindexDividers();
  }

  addRepo(name: string, levelId: string): void {
    const existing = this.cells.filter(c => c.levelId === levelId);
    const x = existing.length;
    this.cells.push({ id: name, repoName: name, levelId, x });
  }

  removeRepo(id: string): void {
    const cell = this.cells.find(c => c.id === id);
    if (!cell) return;
    const levelId = cell.levelId;
    this.cells = this.cells.filter(c => c.id !== id);
    this.sliceConfigs.delete(id);
    this.ghostClones = this.ghostClones.filter(g => g.sourceId !== id);
    this.compactLevel(levelId);
  }

  moveRepo(repoId: string, targetLevelId: string): void {
    const cell = this.cells.find(c => c.id === repoId);
    if (!cell) return;
    const srcLevel = cell.levelId;
    const targetCells = this.cells.filter(c => c.levelId === targetLevelId);
    cell.levelId = targetLevelId;
    cell.x = targetCells.length;
    this.compactLevel(srcLevel);
  }

  getCells(): IdRect[] {
    return this.cells.map(c => {
      const divider = this.dividers.find(d => d.levelId === c.levelId);
      return { id: c.id, x: c.x, y: divider?.y ?? 0, w: 1, h: 1 };
    });
  }

  getCellsForLevel(levelId: string): IdRect[] {
    return this.getCells().filter(c => {
      const cell = this.cells.find(ce => ce.id === c.id);
      return cell?.levelId === levelId;
    });
  }

  getDividers(): LevelDivider[] {
    return [...this.dividers];
  }

  setSliceConfig(repoId: string, config: SliceConfig | undefined): void {
    if (config) {
      this.sliceConfigs.set(repoId, config);
    } else {
      this.sliceConfigs.delete(repoId);
    }
  }

  addSplice(repoId: string, targetLevelId: string): void {
    const existing = this.ghostClones.filter(g => g.levelId === targetLevelId);
    this.ghostClones.push({ sourceId: repoId, levelId: targetLevelId, x: existing.length });
  }

  removeSplice(repoId: string, levelId: string): void {
    this.ghostClones = this.ghostClones.filter(g => !(g.sourceId === repoId && g.levelId === levelId));
  }

  getGhostClones(): GhostClone[] {
    return [...this.ghostClones];
  }

  toLevels(): Level[] {
    return this.dividers.map(d => {
      const levelCells = this.cells
        .filter(c => c.levelId === d.levelId)
        .sort((a, b) => a.x - b.x);
      const stacks: Stack[] = levelCells.map(c => {
        const slice = this.sliceConfigs.get(c.repoName);
        return slice ? { repos: [c.repoName], testSlices: slice } : { repos: [c.repoName] };
      });
      const ghostsAtLevel = this.ghostClones.filter(g => g.levelId === d.levelId);
      for (const ghost of ghostsAtLevel) {
        const slice = this.sliceConfigs.get(ghost.sourceId);
        stacks.push(slice ? { repos: [ghost.sourceId], testSlices: slice } : { repos: [ghost.sourceId] });
      }
      return {
        id: d.levelId,
        stacks,
        resume: d.resume,
        timeout: d.timeout,
      };
    });
  }

  private compactLevel(levelId: string): void {
    const levelCells = this.cells
      .filter(c => c.levelId === levelId)
      .sort((a, b) => a.x - b.x);
    levelCells.forEach((c, i) => { c.x = i; });
  }

  private reindexDividers(): void {
    this.dividers.forEach((d, i) => { d.y = i; });
  }
}
