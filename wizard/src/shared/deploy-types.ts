export interface DeployStep {
  id: string;
  name: string;
  description: string;
  requiresShell: boolean;
  shellCommand?: string;
}

export interface DeployProvider {
  steps(): DeployStep[];
  checkPrerequisites(): Promise<{ ok: boolean; missing: string[] }>;
  execute(
    stepId: string,
    config: Record<string, string>,
    context: Record<string, string>,
  ): Promise<{
    ok: boolean;
    output?: string;
    error?: string;
    context?: Record<string, string>;
  }>;
  verify(
    config: Record<string, string>,
    context: Record<string, string>,
  ): Promise<{ ok: boolean; url?: string }>;
  checkStep?(
    stepId: string,
    config: Record<string, string>,
    context: Record<string, string>,
  ): Promise<{ ok: boolean; error?: string }>;
}

export interface DeployStepStatus {
  id: string;
  status: 'pending' | 'running' | 'done' | 'error' | 'skipped';
  output?: string;
  error?: string;
}

export interface DeployState {
  steps: DeployStepStatus[];
  lastError?: string;
  lastDeployedAt?: string;
  deployContext?: Record<string, string>;
}
