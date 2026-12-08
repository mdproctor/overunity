export interface WizardStep {
  id: string;
  label: string;
  status: 'done' | 'current' | 'upcoming';
}

export const WIZARD_STEPS: WizardStep[] = [
  { id: 'connect', label: 'Connect', status: 'current' },
  { id: 'repos', label: 'Repos', status: 'upcoming' },
  { id: 'topology', label: 'Topology', status: 'upcoming' },
  { id: 'config', label: 'Configure', status: 'upcoming' },
  { id: 'review', label: 'Review', status: 'upcoming' },
  { id: 'apply', label: 'Apply', status: 'upcoming' },
];

export function advanceStep(steps: WizardStep[], currentId: string): WizardStep[] {
  const idx = steps.findIndex(s => s.id === currentId);
  return steps.map((s, i) => ({
    ...s,
    status: i < idx + 1 ? 'done' as const : i === idx + 1 ? 'current' as const : 'upcoming' as const,
  }));
}
