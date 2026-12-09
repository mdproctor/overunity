import { describe, it, expect } from 'vitest';
import type { DeployStep, DeployStepStatus } from '../shared/deploy-types.js';
import {
  statusIcon,
  canRetry,
  canSkip,
  isShellStep,
  deploymentSummary,
} from './deploy-progress.js';

const STEPS: DeployStep[] = [
  { id: 'check-auth', name: 'Check auth', description: 'Verify wrangler auth', requiresShell: true, shellCommand: 'wrangler whoami' },
  { id: 'create-kv', name: 'Create KV', description: 'Create KV namespace', requiresShell: true, shellCommand: 'wrangler kv:namespace create DASHBOARD' },
  { id: 'deploy-worker', name: 'Deploy Worker', description: 'Deploy the worker', requiresShell: true, shellCommand: 'wrangler deploy' },
  { id: 'verify', name: 'Verify', description: 'Check endpoint responds', requiresShell: false },
];

describe('deploy-progress', () => {
  describe('statusIcon', () => {
    it('returns correct icons for each status', () => {
      expect(statusIcon('done')).toBe('✓');
      expect(statusIcon('running')).toBe('●');
      expect(statusIcon('pending')).toBe('○');
      expect(statusIcon('error')).toBe('✗');
      expect(statusIcon('skipped')).toBe('–');
    });
  });

  describe('canRetry', () => {
    it('allows retry on error steps', () => {
      expect(canRetry({ id: 's', status: 'error' })).toBe(true);
    });

    it('disallows retry on non-error steps', () => {
      expect(canRetry({ id: 's', status: 'done' })).toBe(false);
      expect(canRetry({ id: 's', status: 'running' })).toBe(false);
      expect(canRetry({ id: 's', status: 'pending' })).toBe(false);
    });
  });

  describe('canSkip', () => {
    it('allows skip on error or pending steps', () => {
      expect(canSkip({ id: 's', status: 'error' })).toBe(true);
      expect(canSkip({ id: 's', status: 'pending' })).toBe(true);
    });

    it('disallows skip on done or running steps', () => {
      expect(canSkip({ id: 's', status: 'done' })).toBe(false);
      expect(canSkip({ id: 's', status: 'running' })).toBe(false);
    });
  });

  describe('isShellStep', () => {
    it('returns true for shell steps in browser mode', () => {
      expect(isShellStep(STEPS[0], 'browser')).toBe(true);
    });

    it('returns false for shell steps in electron mode', () => {
      expect(isShellStep(STEPS[0], 'electron')).toBe(false);
    });

    it('returns false for non-shell steps', () => {
      expect(isShellStep(STEPS[3], 'browser')).toBe(false);
    });
  });

  describe('deploymentSummary', () => {
    it('reports all done', () => {
      const statuses: DeployStepStatus[] = STEPS.map(s => ({ id: s.id, status: 'done' as const }));
      const summary = deploymentSummary(statuses);
      expect(summary.done).toBe(4);
      expect(summary.total).toBe(4);
      expect(summary.allDone).toBe(true);
      expect(summary.hasError).toBe(false);
    });

    it('reports errors', () => {
      const statuses: DeployStepStatus[] = [
        { id: 'check-auth', status: 'done' },
        { id: 'create-kv', status: 'error', error: 'failed' },
        { id: 'deploy-worker', status: 'pending' },
        { id: 'verify', status: 'pending' },
      ];
      const summary = deploymentSummary(statuses);
      expect(summary.done).toBe(1);
      expect(summary.hasError).toBe(true);
      expect(summary.allDone).toBe(false);
    });

    it('counts skipped as done', () => {
      const statuses: DeployStepStatus[] = [
        { id: 'check-auth', status: 'done' },
        { id: 'create-kv', status: 'skipped' },
        { id: 'deploy-worker', status: 'done' },
        { id: 'verify', status: 'done' },
      ];
      const summary = deploymentSummary(statuses);
      expect(summary.done).toBe(4);
      expect(summary.allDone).toBe(true);
    });
  });
});
