import { describe, it, expect } from 'vitest';
import { createRepoEntry } from '../shared/types.js';
import { autoSuggest, type DepEdge } from '../topology/auto-suggest.js';
import { generatePipelineYaml, parsePipelineYaml } from '../shared/yaml-generator.js';
import { PipelineGridModel } from '../topology/pipeline-grid-model.js';
import fs from 'fs';
import path from 'path';
import YAML from 'js-yaml';

const FIXTURE_PATH = path.resolve(__dirname, '../../../tests/fixtures/sample-pipeline.yaml');

describe('casehub-all topology', () => {
  it('parses the casehub-all 8-level topology', () => {
    const fixture = fs.readFileSync(FIXTURE_PATH, 'utf8');
    const original = YAML.load(fixture) as any;

    const levels = parsePipelineYaml(fixture);
    expect(levels).toHaveLength(original.levels.length);

    for (let i = 0; i < levels.length; i++) {
      expect(levels[i].id).toBe(original.levels[i].id);
      expect(levels[i].stacks.length).toBe(original.levels[i].stacks.length);
    }
  });

  it('roundtrips casehub-all through grid model', () => {
    const fixture = fs.readFileSync(FIXTURE_PATH, 'utf8');
    const levels = parsePipelineYaml(fixture);

    const model = new PipelineGridModel();
    for (const level of levels) {
      model.addLevel(level.id);
      for (const stack of level.stacks) {
        for (const repo of stack.repos) {
          model.addRepo(repo, level.id);
        }
      }
    }

    const rebuilt = model.toLevels();
    expect(rebuilt).toHaveLength(levels.length);
    for (let i = 0; i < levels.length; i++) {
      const originalRepos = levels[i].stacks.flatMap(s => s.repos).sort();
      const rebuiltRepos = rebuilt[i].stacks.flatMap(s => s.repos).sort();
      expect(rebuiltRepos).toEqual(originalRepos);
    }
  });

  it('auto-suggest assigns repos with linear deps to sequential levels', () => {
    const repos = ['platform', 'engine', 'work', 'ops'].map(n =>
      createRepoEntry({ name: n, provider: 'maven' })
    );
    const edges: DepEdge[] = [
      { from: 'engine', to: 'platform' },
      { from: 'work', to: 'engine' },
      { from: 'ops', to: 'work' },
    ];
    const levels = autoSuggest(repos, edges);
    expect(levels).toHaveLength(4);
    expect(levels[0].stacks[0].repos).toEqual(['platform']);
    expect(levels[1].stacks[0].repos).toEqual(['engine']);
    expect(levels[2].stacks[0].repos).toEqual(['work']);
    expect(levels[3].stacks[0].repos).toEqual(['ops']);
  });

  it('roundtrips generated YAML back through parser', () => {
    const fixture = fs.readFileSync(FIXTURE_PATH, 'utf8');
    const levels = parsePipelineYaml(fixture);

    const model = new PipelineGridModel();
    for (const level of levels) {
      model.addLevel(level.id);
      for (const stack of level.stacks) {
        for (const repo of stack.repos) {
          model.addRepo(repo, level.id);
        }
      }
    }

    const rebuilt = model.toLevels();
    const topology = {
      id: 'test', name: 'casehub-all', org: 'casehubio',
      repos: [], levels: rebuilt,
      buildConfig: { provider: 'maven', baseModules: [], artifactGroup: '', testTiming: 'skip' as const, flakyDetection: false, submoduleDepth: 50 },
      backendRefs: [], overrides: {},
    };
    const yaml = generatePipelineYaml(topology);
    const reparsed = parsePipelineYaml(yaml);
    expect(reparsed).toHaveLength(rebuilt.length);
    for (let i = 0; i < rebuilt.length; i++) {
      expect(reparsed[i].id).toBe(rebuilt[i].id);
    }
  });
});
