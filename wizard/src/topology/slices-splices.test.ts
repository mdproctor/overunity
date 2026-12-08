import { describe, it, expect } from 'vitest';
import { PipelineGridModel } from './pipeline-grid-model.js';

describe('slices', () => {
  it('configures auto test slices on a repo', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addRepo('engine', 'L0');
    model.setSliceConfig('engine', { mode: 'auto', count: 3 });
    const levels = model.toLevels();
    const stack = levels[0].stacks.find(s => s.repos.includes('engine'));
    expect(stack?.testSlices?.mode).toBe('auto');
    expect(stack?.testSlices?.count).toBe(3);
  });

  it('configures manual test slices', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addRepo('work', 'L0');
    model.setSliceConfig('work', {
      mode: 'manual',
      slices: [
        { name: 'work-a', modules: 'api,core' },
        { name: 'work-b', modules: 'progress-api,progress-core' },
      ],
    });
    const levels = model.toLevels();
    const stack = levels[0].stacks.find(s => s.repos.includes('work'));
    expect(stack?.testSlices?.slices).toHaveLength(2);
  });

  it('removes slice config', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addRepo('engine', 'L0');
    model.setSliceConfig('engine', { mode: 'auto', count: 3 });
    model.setSliceConfig('engine', undefined);
    const levels = model.toLevels();
    const stack = levels[0].stacks.find(s => s.repos.includes('engine'));
    expect(stack?.testSlices).toBeUndefined();
  });
});

describe('splices (ghost clones)', () => {
  it('creates a ghost clone at another level', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addLevel('L1');
    model.addRepo('qhorus', 'L0');
    model.addSplice('qhorus', 'L1');
    const clones = model.getGhostClones();
    expect(clones).toHaveLength(1);
    expect(clones[0].sourceId).toBe('qhorus');
    expect(clones[0].levelId).toBe('L1');
  });

  it('ghost clone appears in toLevels output', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addLevel('L1');
    model.addRepo('qhorus', 'L0');
    model.addSplice('qhorus', 'L1');
    const levels = model.toLevels();
    expect(levels[0].stacks.some(s => s.repos.includes('qhorus'))).toBe(true);
    expect(levels[1].stacks.some(s => s.repos.includes('qhorus'))).toBe(true);
  });

  it('removes a ghost clone', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addLevel('L1');
    model.addRepo('qhorus', 'L0');
    model.addSplice('qhorus', 'L1');
    model.removeSplice('qhorus', 'L1');
    expect(model.getGhostClones()).toHaveLength(0);
    const levels = model.toLevels();
    expect(levels[1].stacks.some(s => s.repos.includes('qhorus'))).toBe(false);
  });

  it('removing primary cell removes all ghost clones', () => {
    const model = new PipelineGridModel();
    model.addLevel('L0');
    model.addLevel('L1');
    model.addLevel('L2');
    model.addRepo('qhorus', 'L0');
    model.addSplice('qhorus', 'L1');
    model.addSplice('qhorus', 'L2');
    model.removeRepo('qhorus');
    expect(model.getGhostClones()).toHaveLength(0);
    expect(model.getCells()).toHaveLength(0);
  });
});
