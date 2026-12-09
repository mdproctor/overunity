import { describe, it, expect } from 'vitest';
import type { DeployProvider, DeployStep, DeployState, DeployStepStatus } from './deploy-types.js';

describe('deploy-types', () => {
  it('DeployStep shape is correct', () => {
    const step: DeployStep = {
      id: 'check-auth', name: 'Check auth',
      description: 'Verify wrangler is authenticated',
      requiresShell: true, shellCommand: 'wrangler whoami',
    };
    expect(step.id).toBe('check-auth');
    expect(step.requiresShell).toBe(true);
    expect(step.shellCommand).toBe('wrangler whoami');
  });

  it('DeployStep without shell is API-only', () => {
    const step: DeployStep = {
      id: 'verify', name: 'Verify endpoint',
      description: 'Check deployed endpoint responds',
      requiresShell: false,
    };
    expect(step.requiresShell).toBe(false);
    expect(step.shellCommand).toBeUndefined();
  });

  it('DeployState tracks step progress', () => {
    const state: DeployState = {
      steps: [
        { id: 'step-1', status: 'done' },
        { id: 'step-2', status: 'running' },
        { id: 'step-3', status: 'pending' },
      ],
      deployContext: { kvNamespaceId: 'abc123' },
    };
    expect(state.steps).toHaveLength(3);
    expect(state.steps[0].status).toBe('done');
    expect(state.steps[1].status).toBe('running');
    expect(state.deployContext?.kvNamespaceId).toBe('abc123');
  });

  it('DeployStepStatus captures errors', () => {
    const status: DeployStepStatus = {
      id: 'deploy-worker', status: 'error',
      error: 'wrangler deploy failed: authentication expired',
    };
    expect(status.status).toBe('error');
    expect(status.error).toContain('authentication expired');
  });

  it('DeployProvider interface is implementable', () => {
    const provider: DeployProvider = {
      steps: () => [{ id: 's1', name: 'Step 1', description: 'First', requiresShell: false }],
      checkPrerequisites: async () => ({ ok: true, missing: [] }),
      execute: async (_stepId, _config, _context) => ({ ok: true, context: { key: 'value' } }),
      verify: async (_config, _context) => ({ ok: true, url: 'https://example.com' }),
    };
    expect(provider.steps()).toHaveLength(1);
    expect(provider.checkStep).toBeUndefined();
  });
});
