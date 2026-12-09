import { describe, it, expect } from 'vitest';
import {
  generatePipelineYaml, generateOverunityYaml, generateWorkflowYaml,
  parsePipelineYaml, parseOverunityYaml,
} from './yaml-generator.js';
import { createTopology, createWorkspace } from './types.js';
import type { InfraConfig } from './types.js';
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

  it('generates valid overunity.yaml with kebab-case build config', () => {
    const t = buildSimpleTopology();
    t.buildConfig.provider = 'maven';
    t.buildConfig['java-version'] = '22';
    t.buildConfig['base-modules'] = ['parent', 'platform'];
    t.buildConfig['artifact-group'] = 'io/myorg';
    const yaml = generateOverunityYaml(t);
    const parsed = YAML.load(yaml) as any;
    expect(parsed.org).toBe('myorg');
    expect(parsed.build.provider).toBe('maven');
    expect(parsed.build['java-version']).toBe('22');
    expect(parsed.build['base-modules']).toEqual(['parent', 'platform']);
  });

  it('generates backend sections from InfraConfig via workspace', () => {
    const t = buildSimpleTopology();
    const ws = createWorkspace('test');
    const dashInfra: InfraConfig = {
      id: 'infra-dash', type: 'dashboard', implementation: 'cloudflare',
      name: 'Dashboard', config: { url: 'https://dash.workers.dev', 'token-secret': 'TOK' },
      status: 'deployed',
    };
    const pubInfra: InfraConfig = {
      id: 'infra-pub', type: 'publish', implementation: 'github-pages',
      name: 'Publish', config: { repo: 'myorg/packages' },
      status: 'configured',
    };
    ws.infrastructure = [dashInfra, pubInfra];
    t.backendRefs = [
      { type: 'dashboard', infraId: 'infra-dash' },
      { type: 'publish', infraId: 'infra-pub' },
    ];
    const yaml = generateOverunityYaml(t, ws);
    const parsed = YAML.load(yaml) as any;
    expect(parsed.dashboard.backend).toBe('cloudflare');
    expect(parsed.dashboard.url).toBe('https://dash.workers.dev');
    expect(parsed.dashboard['token-secret']).toBe('TOK');
    expect(parsed.publish.target).toBe('github-pages');
    expect(parsed.publish.repo).toBe('myorg/packages');
  });

  it('discriminator key wins over config bag', () => {
    const t = buildSimpleTopology();
    const ws = createWorkspace('test');
    ws.infrastructure = [{
      id: 'infra-1', type: 'dashboard', implementation: 'cloudflare',
      name: 'D', config: { backend: 'stale-value', url: 'https://...' },
      status: 'configured',
    }];
    t.backendRefs = [{ type: 'dashboard', infraId: 'infra-1' }];
    const yaml = generateOverunityYaml(t, ws);
    const parsed = YAML.load(yaml) as any;
    expect(parsed.dashboard.backend).toBe('cloudflare');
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

  it('parses overunity.yaml into kebab-case build config', () => {
    const t = buildSimpleTopology();
    t.buildConfig.provider = 'npm';
    t.buildConfig['node-version'] = '22';
    const yaml = generateOverunityYaml(t);
    const { buildConfig } = parseOverunityYaml(yaml);
    expect(buildConfig.provider).toBe('npm');
    expect(buildConfig['node-version']).toBe('22');
  });

  it('parses backend sections from overunity.yaml', () => {
    const yamlInput = `org: testorg
build:
  provider: maven
  java-version: "22"
dashboard:
  backend: cloudflare
  url: https://test.workers.dev
  token-secret: CI_DASHBOARD_TOKEN
publish:
  target: github-pages
  repo: testorg/packages
events:
  backend: none
`;
    const { buildConfig, backendSections, org } = parseOverunityYaml(yamlInput);
    expect(org).toBe('testorg');
    expect(buildConfig.provider).toBe('maven');
    expect(buildConfig['java-version']).toBe('22');
    expect(backendSections.dashboard.backend).toBe('cloudflare');
    expect(backendSections.dashboard.url).toBe('https://test.workers.dev');
    expect(backendSections.publish.target).toBe('github-pages');
    expect(backendSections.events.backend).toBe('none');
  });
});
