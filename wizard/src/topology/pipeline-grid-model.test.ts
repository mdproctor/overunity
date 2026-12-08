import { describe, it, expect } from 'vitest';
import { PipelineGridModel } from './pipeline-grid-model.js';

describe('PipelineGridModel', () => {
  it('starts with no levels or cells', () => {
    const model = new PipelineGridModel();
    expect(model.getCells()).toEqual([]);
    expect(model.getDividers()).toEqual([]);
  });

  it('adds a level with divider', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addLevel('L1');
    expect(model.getDividers()).toHaveLength(2);
    expect(model.getDividers()[0].levelId).toBe('L0');
    expect(model.getDividers()[1].levelId).toBe('L1');
  });

  it('adds repos to a level', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addRepo('platform', 'L0');
    const cells = model.getCells();
    expect(cells).toHaveLength(1);
    expect(cells[0].id).toBe('platform');
  });

  it('places repos in parallel columns within a level', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addRepo('api', 'L0');
    model.addRepo('worker', 'L0');
    model.addRepo('ui', 'L0');
    const cells = model.getCells();
    expect(cells).toHaveLength(3);
    const xs = cells.map(c => c.x);
    expect(new Set(xs).size).toBe(3);
  });

  it('moves a repo between levels', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addLevel('L1');
    model.addRepo('platform', 'L0');
    model.addRepo('engine', 'L0');
    model.moveRepo('engine', 'L1');
    const l0Cells = model.getCellsForLevel('L0');
    const l1Cells = model.getCellsForLevel('L1');
    expect(l0Cells).toHaveLength(1);
    expect(l1Cells).toHaveLength(1);
    expect(l1Cells[0].id).toBe('engine');
  });

  it('converts to Level[] data model', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addLevel('L1');
    model.addRepo('platform', 'L0');
    model.addRepo('api', 'L1');
    model.addRepo('worker', 'L1');
    const levels = model.toLevels();
    expect(levels).toHaveLength(2);
    expect(levels[0].id).toBe('L0');
    expect(levels[0].stacks[0].repos).toEqual(['platform']);
    expect(levels[1].stacks).toHaveLength(2);
  });

  it('removes a level and reassigns repos', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addLevel('L1');
    model.addRepo('platform', 'L0');
    model.addRepo('engine', 'L1');
    model.removeLevel('L1');
    expect(model.getDividers()).toHaveLength(1);
    expect(model.getCells()).toHaveLength(1);
  });

  it('compacts cells within level after removal', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addRepo('a', 'L0');
    model.addRepo('b', 'L0');
    model.addRepo('c', 'L0');
    model.removeRepo('b');
    const cells = model.getCellsForLevel('L0');
    expect(cells).toHaveLength(2);
    const xs = cells.map(c => c.x).sort();
    expect(xs).toEqual([0, 1]);
  });
});
