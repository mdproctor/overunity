import { describe, it, expect } from 'vitest';
import {
  generatePipelineYaml, generateOverunityYaml, generateWorkflowYaml,
  parsePipelineYaml, parseOverunityYaml,
} from './yaml-generator.js';
import { createTopology } from './types.js';
import YAML from 'js-yaml';

describe('yaml-generator', () => {
  function buildSimpleTopology() {
    const t = createTopology({ name: 'test', org: 'myorg' });
    t.levels = [
      { id: 'L0', stacks: [{ repos: ['platform'] }], resume: false, timeout: 30 },
      { id: 'L1', stacks: [{ repos: ['api', 'worker'] }, { repos: ['ui'] }], resume: true, timeout: 35 },
    ];
    t.repos = [
      { id: '1', name: 'platform', provider: 'maven', appearances: [{ levelId: 'L0' }] },
      { id: '2', name: 'api', provider: 'maven', appearances: [{ levelId: 'L1' }] },
      { id: '3', name: 'worker', provider: 'maven', appearances: [{ levelId: 'L1' }] },
      { id: '4', name: 'ui', provider: 'maven', appearances: [{ levelId: 'L1' }] },
    ];
    return t;
  }

  it('generates valid pipeline.yaml', () => {
    const yaml = generatePipelineYaml(buildSimpleTopology());
    const parsed = YAML.load(yaml) as any;
    expect(parsed.levels).toHaveLength(2);
    expect(parsed.levels[0].id).toBe('L0');
    expect(parsed.levels[0].stacks).toEqual([['platform']]);
    expect(parsed.levels[1].stacks).toHaveLength(2);
    expect(parsed.levels[1].resume).toBe(true);
    expect(parsed.levels[1].timeout).toBe(35);
  });

  it('generates pipeline.yaml with test slices', () => {
    const t = buildSimpleTopology();
    t.levels[1].stacks[0] = {
      repos: ['engine'],
      testSlices: { mode: 'auto', count: 3 },
    };
    const yaml = generatePipelineYaml(t);
    const parsed = YAML.load(yaml) as any;
    const slicedStack = parsed.levels[1].stacks[0];
    expect(slicedStack.repos).toEqual(['engine']);
    expect(slicedStack.test_slices).toBe(3);
  });

  it('generates pipeline.yaml with splice (repo at multiple levels)', () => {
    const t = buildSimpleTopology();
    t.repos.push({
      id: '5', name: 'qhorus', provider: 'maven',
      appearances: [
        { levelId: 'L0', extraArgs: '-pl core' },
        { levelId: 'L1', extraArgs: '-pl api -am' },
      ],
    });
    t.levels[0].stacks.push({ repos: ['qhorus'] });
    t.levels[1].stacks.push({ repos: ['qhorus'] });
    t.levels[0].extraArgs = { qhorus: '-pl core' };
    t.levels[1].extraArgs = { qhorus: '-pl api -am' };
    const yaml = generatePipelineYaml(t);
    const parsed = YAML.load(yaml) as any;
    expect(parsed.levels[0].stacks).toContainEqual(['qhorus']);
    expect(parsed.levels[0]['extra-args'].qhorus).toBe('-pl core');
    expect(parsed.levels[1].stacks).toContainEqual(['qhorus']);
  });

  it('generates valid overunity.yaml', () => {
    const t = buildSimpleTopology();
    t.buildConfig.provider = 'maven';
    t.buildConfig.javaVersion = '22';
    t.buildConfig.baseModules = ['parent', 'platform'];
    t.buildConfig.artifactGroup = 'io/myorg';
    const yaml = generateOverunityYaml(t);
    const parsed = YAML.load(yaml) as any;
    expect(parsed.org).toBe('myorg');
    expect(parsed.build.provider).toBe('maven');
    expect(parsed.build['java-version']).toBe('22');
    expect(parsed.build['base-modules']).toEqual(['parent', 'platform']);
  });

  it('generates ci.yml workflow', () => {
    const t = buildSimpleTopology();
    const yaml = generateWorkflowYaml(t);
    expect(yaml).toContain('mdproctor/overunity/.github/workflows/reactor.yml@main');
    expect(yaml).toContain('config_path: overunity.yaml');
  });

  it('roundtrips pipeline.yaml parse → generate', () => {
    const t = buildSimpleTopology();
    const yaml1 = generatePipelineYaml(t);
    const levels = parsePipelineYaml(yaml1);
    t.levels = levels;
    const yaml2 = generatePipelineYaml(t);
    expect(YAML.load(yaml1)).toEqual(YAML.load(yaml2));
  });

  it('parses overunity.yaml into build config', () => {
    const t = buildSimpleTopology();
    t.buildConfig.provider = 'npm';
    t.buildConfig.nodeVersion = '22';
    const yaml = generateOverunityYaml(t);
    const { buildConfig } = parseOverunityYaml(yaml);
    expect(buildConfig.provider).toBe('npm');
    expect(buildConfig.nodeVersion).toBe('22');
  });
});
