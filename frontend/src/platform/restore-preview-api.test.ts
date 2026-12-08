// @vitest-environment-options {"url":"http://127.0.0.1:28059/"}
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getRestorePreviewStatus, parseRestorePreviewStatus } from './restore-preview-api';
import { EXPECTED_API_SCHEMA } from './api-runtime';

vi.mock('./restore-preview-mode', () => ({ restorePreviewId: 'b'.repeat(32) }));
vi.mock('./api-fetch', () => ({
  apiFetch: (...args: unknown[]) => fetch(...(args as Parameters<typeof fetch>)),
}));

const fixture = () => ({
  contract: 'restore-preview-status/v1',
  application_mode: 'restore_preview',
  preview_id: 'b'.repeat(32),
  restore_id: 'a'.repeat(32),
  backup_id: 'c'.repeat(32),
  schema_revision: EXPECTED_API_SCHEMA,
  archive_completed_at: '2026-10-25T09:00:00Z',
  started_at: '2026-10-25T10:00:00Z',
  checked_at: '2026-10-25T10:00:01.123456Z',
  origin: location.origin,
  target_fingerprint: 'd'.repeat(64),
  read_scope: ['market', 'fixed_release', 'fixed_experiment_report'],
  read_only: true,
  worker_started: false,
});
function response(value: unknown) {
  return new Response(JSON.stringify(value), {
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    },
  });
}
afterEach(() => vi.unstubAllGlobals());

describe('restore preview identity is separate from application data and permission', () => {
  it('accepts the exact nonsecret envelope and makes one cancellable no-store read', async () => {
    const fetcher = vi.fn().mockResolvedValue(response(fixture()));
    vi.stubGlobal('fetch', fetcher);
    const controller = new AbortController();
    expect(await getRestorePreviewStatus(controller.signal)).toEqual(fixture());
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/v1/restore-preview', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      signal: controller.signal,
      headers: { Accept: 'application/json' },
    });
  });
  it.each([
    { worker_started: true },
    { read_only: false },
    { preview_id: 'a'.repeat(32) },
    { origin: 'http://localhost:28059' },
    { schema_revision: '0045_stock_cash_evidence' },
    { schema_revision: '0047_calendar_receipts' },
    { schema_revision: '0048_stock_share_evidence' },
    { database: 'private' },
    { read_scope: ['market', 'write'] },
    { checked_at: '2026-10-25T10:00:01.1234567Z' },
    { checked_at: '2026-10-25T09:00:00Z' },
    { archive_completed_at: '2026-02-30T09:00:00Z' },
  ])('rejects identity, clock or permission drift: %j', (changes) => {
    expect(() => parseRestorePreviewStatus({ ...fixture(), ...changes }, 'b'.repeat(32))).toThrow();
  });
  it('rejects missing own keys rather than accepting inherited permission fields', () => {
    const raw = fixture();
    const { read_only, ...rest } = raw;
    expect(() =>
      parseRestorePreviewStatus(Object.assign(Object.create({ read_only }), rest), raw.preview_id),
    ).toThrow();
  });
  it('keeps an aborted body from confirming restored content', async () => {
    const controller = new AbortController();
    const value = new Response(
      new ReadableStream({
        pull(target) {
          controller.abort();
          target.enqueue(new TextEncoder().encode(JSON.stringify(fixture())));
          target.close();
        },
      }),
      {
        headers: {
          'Content-Type': 'application/json',
          'Cache-Control': 'no-store',
          'X-Content-Type-Options': 'nosniff',
        },
      },
    );
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(value));
    await expect(getRestorePreviewStatus(controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
  it('rejects a successful body over the independent 16KiB envelope cap', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response('x'.repeat(16385))));
    await expect(getRestorePreviewStatus(new AbortController().signal)).rejects.toThrow();
  });
  it('does not render private non-success body text', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('private database secret', { status: 503 })),
    );
    await expect(getRestorePreviewStatus(new AbortController().signal)).rejects.toThrow(
      'RESTORE_PREVIEW_UNAVAILABLE',
    );
  });
});
