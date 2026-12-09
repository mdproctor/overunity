import { describe, it, expect, vi, beforeEach } from 'vitest';
import { CloudflareDashboardDeploy } from '../../../scripts/backends/dashboard/cloudflare/deploy.js';
import { R2PublishDeploy } from '../../../scripts/backends/publish/r2/deploy.js';
import { TursoStorageDeploy } from '../../../scripts/backends/storage/turso/deploy.js';
import type { DeployProvider } from '../shared/deploy-types.js';

describe('deploy providers', () => {
  describe('CloudflareDashboardDeploy', () => {
    let provider: DeployProvider;

    beforeEach(() => {
      provider = new CloudflareDashboardDeploy();
    });

    it('returns ordered steps', () => {
      const steps = provider.steps();
      expect(steps.length).toBeGreaterThanOrEqual(4);
      expect(steps[0].id).toBe('check-auth');
      expect(steps[0].requiresShell).toBe(true);
      expect(steps[0].shellCommand).toContain('wrangler');
    });

    it('steps have descriptions', () => {
      const steps = provider.steps();
      for (const step of steps) {
        expect(step.name.length).toBeGreaterThan(0);
        expect(step.description.length).toBeGreaterThan(0);
      }
    });

    it('has create-kv step with shell command', () => {
      const steps = provider.steps();
      const kvStep = steps.find(s => s.id === 'create-kv');
      expect(kvStep).toBeDefined();
      expect(kvStep!.requiresShell).toBe(true);
      expect(kvStep!.shellCommand).toContain('kv');
    });

    it('has deploy-worker step', () => {
      const steps = provider.steps();
      const deployStep = steps.find(s => s.id === 'deploy-worker');
      expect(deployStep).toBeDefined();
      expect(deployStep!.requiresShell).toBe(true);
    });

    it('has verify step that is not shell-based', () => {
      const steps = provider.steps();
      const verifyStep = steps.find(s => s.id === 'verify');
      expect(verifyStep).toBeDefined();
      expect(verifyStep!.requiresShell).toBe(false);
    });

    it('checkPrerequisites returns expected shape', async () => {
      const result = await provider.checkPrerequisites();
      expect(result).toHaveProperty('ok');
      expect(result).toHaveProperty('missing');
      expect(Array.isArray(result.missing)).toBe(true);
    });

    it('execute returns expected shape', async () => {
      const result = await provider.execute('check-auth', { url: 'https://test.dev' }, {});
      expect(result).toHaveProperty('ok');
    });

    it('verify returns expected shape', async () => {
      const result = await provider.verify({ url: 'https://test.dev' }, {});
      expect(result).toHaveProperty('ok');
    });
  });

  describe('R2PublishDeploy', () => {
    let provider: DeployProvider;

    beforeEach(() => {
      provider = new R2PublishDeploy();
    });

    it('returns ordered steps', () => {
      const steps = provider.steps();
      expect(steps.length).toBeGreaterThanOrEqual(2);
      expect(steps[0].id).toBe('deploy-worker');
    });

    it('has verify step', () => {
      const steps = provider.steps();
      const verifyStep = steps.find(s => s.id === 'verify');
      expect(verifyStep).toBeDefined();
      expect(verifyStep!.requiresShell).toBe(false);
    });

    it('checkPrerequisites returns expected shape', async () => {
      const result = await provider.checkPrerequisites();
      expect(result).toHaveProperty('ok');
      expect(result).toHaveProperty('missing');
    });

    it('execute returns expected shape', async () => {
      const result = await provider.execute('deploy-worker', { url: 'https://r2.dev' }, {});
      expect(result).toHaveProperty('ok');
    });

    it('verify returns expected shape', async () => {
      const result = await provider.verify({ url: 'https://r2.dev' }, {});
      expect(result).toHaveProperty('ok');
    });
  });

  describe('TursoStorageDeploy', () => {
    let provider: DeployProvider;

    beforeEach(() => {
      provider = new TursoStorageDeploy();
    });

    it('returns ordered steps', () => {
      const steps = provider.steps();
      expect(steps.length).toBeGreaterThanOrEqual(3);
      expect(steps[0].id).toBe('create-database');
    });

    it('has get-auth-token step', () => {
      const steps = provider.steps();
      const authStep = steps.find(s => s.id === 'get-auth-token');
      expect(authStep).toBeDefined();
      expect(authStep!.requiresShell).toBe(true);
    });

    it('has verify step', () => {
      const steps = provider.steps();
      const verifyStep = steps.find(s => s.id === 'verify');
      expect(verifyStep).toBeDefined();
      expect(verifyStep!.requiresShell).toBe(false);
    });

    it('checkPrerequisites returns expected shape', async () => {
      const result = await provider.checkPrerequisites();
      expect(result).toHaveProperty('ok');
      expect(result).toHaveProperty('missing');
    });

    it('execute returns expected shape', async () => {
      const result = await provider.execute('create-database', {}, {});
      expect(result).toHaveProperty('ok');
    });

    it('verify returns expected shape', async () => {
      const result = await provider.verify({ url: 'https://turso.dev' }, {});
      expect(result).toHaveProperty('ok');
    });
  });
});
