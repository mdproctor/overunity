import type { RuntimeMode } from './types.js';

export function detectRuntime(): RuntimeMode {
  if (typeof process !== 'undefined' && (process as any).versions?.electron) {
    return 'electron';
  }
  if (typeof window !== 'undefined' && 'showDirectoryPicker' in window) {
    return 'browser';
  }
  return 'download';
}
