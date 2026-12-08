import { afterEach, expect, it, vi } from 'vitest';

afterEach(() => {
  document.querySelectorAll('meta[name="laicai-restore-preview"]').forEach((node) => node.remove());
  vi.resetModules();
});

it('normal mode preserves the original fetch parameter space', async () => {
  const mode = await import('./restore-preview-mode');
  expect(mode.restorePreviewMode).toBe(false);
  expect(() =>
    mode.requirePreviewRead('/api/v1/strategies/drafts', { method: 'POST' }),
  ).not.toThrow();
});

it('preview denies business writes locally while retaining explicit local authentication', async () => {
  const marker = document.createElement('meta');
  marker.name = 'laicai-restore-preview';
  marker.content = 'a'.repeat(32);
  document.head.append(marker);
  const mode = await import('./restore-preview-mode');
  expect(mode.restorePreviewId).toBe('a'.repeat(32));
  for (const method of ['POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
    expect(() => mode.requirePreviewRead('/api/v1/watchlist', { method })).toThrow();
  expect(() => mode.requirePreviewRead('/api/v1/auth/login', { method: 'POST' })).not.toThrow();
  expect(() => mode.requirePreviewRead('/api/v1/auth/logout', { method: 'POST' })).not.toThrow();
  expect(() => mode.requirePreviewRead('/api/v1/runtime')).not.toThrow();
  expect(() =>
    mode.requirePreviewRead('/api/v1/backtests/reports/' + 'a'.repeat(64) + '/export?format=json'),
  ).toThrow();
  expect(() => mode.requirePreviewRead('http://example.invalid/api/v1/runtime')).toThrow();
});

it('a malformed server marker cannot make the application editable', async () => {
  const marker = document.createElement('meta');
  marker.name = 'laicai-restore-preview';
  marker.content = 'wrong';
  document.head.append(marker);
  const mode = await import('./restore-preview-mode');
  expect(mode.restorePreviewMode).toBe(true);
  expect(mode.restorePreviewId).toBeNull();
  expect(() => mode.requirePreviewRead('/api/v1/strategies/drafts', { method: 'POST' })).toThrow();
});
