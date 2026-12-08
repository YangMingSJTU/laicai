// @vitest-environment node
import { expect, it } from 'vitest';

it('imports DTO readers in a real Node environment without inventing a page marker', async () => {
  expect(typeof document).toBe('undefined');
  const mode = await import('./restore-preview-mode');
  const accounts = await import('../execution/accounts-api');
  expect(mode.restorePreviewMode).toBe(false);
  expect(mode.restorePreviewId).toBeNull();
  expect(typeof accounts.parseAccount).toBe('function');
  expect(() => mode.requirePreviewRead('/api/v1/runtime')).not.toThrow();
});
