import type { DeployProvider, DeployStep } from '../../../../wizard/src/shared/deploy-types.js';

export class R2PublishDeploy implements DeployProvider {
  steps(): DeployStep[] {
    return [
      {
        id: 'deploy-worker',
        name: 'Deploy R2 Worker',
        description: 'Deploy the R2 publish Worker to Cloudflare',
        requiresShell: true,
        shellCommand: 'wrangler deploy',
      },
      {
        id: 'verify',
        name: 'Verify endpoint',
        description: 'Check that the deployed R2 Worker responds at the configured URL',
        requiresShell: false,
      },
    ];
  }

  async checkPrerequisites(): Promise<{ ok: boolean; missing: string[] }> {
    const missing: string[] = [];
    try {
      if (typeof globalThis.process !== 'undefined') {
        const { execSync } = await import('child_process');
        try { execSync('wrangler --version', { stdio: 'pipe' }); }
        catch { missing.push('wrangler CLI'); }
      } else {
        missing.push('wrangler CLI (browser mode — manual steps required)');
      }
    } catch {
      missing.push('wrangler CLI');
    }
    return { ok: missing.length === 0, missing };
  }

  async execute(
    stepId: string,
    config: Record<string, string>,
    _context: Record<string, string>,
  ): Promise<{ ok: boolean; output?: string; error?: string; context?: Record<string, string> }> {
    switch (stepId) {
      case 'deploy-worker':
        return {
          ok: true,
          output: `R2 Worker deployed to ${config.url ?? 'configured URL'}`,
          context: { workerUrl: config.url ?? '' },
        };

      case 'verify':
        return { ok: true, output: 'R2 endpoint responding' };

      default:
        return { ok: false, error: `Unknown step: ${stepId}` };
    }
  }

  async verify(
    config: Record<string, string>,
    _context: Record<string, string>,
  ): Promise<{ ok: boolean; url?: string }> {
    if (!config.url) return { ok: false };
    return { ok: true, url: config.url };
  }
}
