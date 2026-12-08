import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { publicMonitorConfig } from '../public-monitor/config';
import { useOpportunities } from './use-opportunities';

const config = publicMonitorConfig({
  VITE_LAICAI_PUBLIC_API_ORIGIN: 'https://test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_API_HOST: 'test-monitor.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_BASE_PATH: '/laicai/',
});
const saved = () => ({
  contract: 'opportunities/v1',
  checked_at: new Date().toISOString(),
  status: 'not_ready',
  reason_code: 'UNCONFIGURED',
  analysis: null,
  candidates: [],
});
const response = (value: unknown = saved(), status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
  });
const tick = async (ms = 0) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
};

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('public opportunity read recovery', () => {
  it('retries only one 503 after a short delay, using the same total-budget signal', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(response({}, 503)).mockResolvedValue(response());
    vi.stubGlobal('fetch', fetcher);
    const { result } = renderHook(() => useOpportunities(config));
    await tick();
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(result.current.pending).toBe(true);
    await tick(250);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher.mock.calls[0][1].signal).toBe(fetcher.mock.calls[1][1].signal);
    expect(result.current.error).toBe(false);
    expect(result.current.data?.status).toBe('not_ready');
  });

  it('withdraws saved results during a 503 retry and stops after the second 503', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(response()).mockResolvedValue(response({}, 503));
    vi.stubGlobal('fetch', fetcher);
    const { result } = renderHook(() => useOpportunities(config));
    await tick();
    expect(result.current.data).toBeDefined();
    await tick(60_000);
    expect(result.current.data).toBeUndefined();
    await tick(250);
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(result.current.errorCode).toBe('OPPORTUNITIES_HTTP');
    expect(result.current.error).toBe(true);
    await tick(1000);
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it.each([
    ['network', () => Promise.reject(new Error('private browser detail')), 'OPPORTUNITIES_NETWORK'],
    ['http', () => Promise.resolve(response({}, 403)), 'OPPORTUNITIES_HTTP'],
    [
      'rejected',
      () => Promise.resolve(response({ private: 'not a DTO' })),
      'OPPORTUNITIES_REJECTED',
    ],
  ])('classifies %s without retry or arbitrary error text', async (_name, read, code) => {
    const fetcher = vi.fn(read);
    vi.stubGlobal('fetch', fetcher);
    const { result } = renderHook(() => useOpportunities(config));
    await tick(500);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(result.current.error).toBe(true);
    expect(result.current.errorCode).toBe(code);
    expect(result.current.data).toBeUndefined();
  });

  it('retains the original ten-second deadline when the 503 arrives near its end', async () => {
    const fetcher = vi.fn<typeof fetch>(
      () => new Promise<Response>((resolve) => setTimeout(() => resolve(response({}, 503)), 9800)),
    );
    vi.stubGlobal('fetch', fetcher);
    const { result } = renderHook(() => useOpportunities(config));
    await tick(9800);
    expect(result.current.pending).toBe(true);
    await tick(200);
    expect(result.current.errorCode).toBe('OPPORTUNITIES_TIMEOUT');
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0][1]!.signal!.aborted).toBe(true);
    await tick(1000);
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('cannot revive data from a response that arrives after the original deadline', async () => {
    let finish!: (value: Response) => void;
    const fetcher = vi.fn(() => new Promise<Response>((resolve) => (finish = resolve)));
    vi.stubGlobal('fetch', fetcher);
    const { result } = renderHook(() => useOpportunities(config));
    await tick(10_000);
    expect(result.current.errorCode).toBe('OPPORTUNITIES_TIMEOUT');
    await act(async () => finish(response()));
    expect(result.current.errorCode).toBe('OPPORTUNITIES_TIMEOUT');
    expect(result.current.data).toBeUndefined();
  });

  it('does not restart the deadline for the retry or revive its late response', async () => {
    let finish!: (value: Response) => void;
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(response({}, 503))
      .mockImplementationOnce(() => new Promise<Response>((resolve) => (finish = resolve)));
    vi.stubGlobal('fetch', fetcher);
    const { result } = renderHook(() => useOpportunities(config));
    await tick(250);
    expect(fetcher).toHaveBeenCalledTimes(2);
    await tick(9750);
    expect(result.current.errorCode).toBe('OPPORTUNITIES_TIMEOUT');
    expect(fetcher.mock.calls[1][1].signal.aborted).toBe(true);
    await act(async () => finish(response()));
    expect(result.current.errorCode).toBe('OPPORTUNITIES_TIMEOUT');
    expect(result.current.data).toBeUndefined();
  });

  it.each(['json', 'too_large', 'cacheable'] as const)(
    'keeps %s data rejected without retry',
    async (kind) => {
      const headers = { 'content-type': 'application/json', 'cache-control': 'no-store' };
      const body = kind === 'json' ? '{' : kind === 'too_large' ? 'x'.repeat(256 * 1024 + 1) : '{}';
      if (kind === 'cacheable') headers['cache-control'] = 'public, max-age=60';
      const fetcher = vi.fn(async () => new Response(body, { headers }));
      vi.stubGlobal('fetch', fetcher);
      const { result } = renderHook(() => useOpportunities(config));
      await tick(500);
      expect(result.current.errorCode).toBe('OPPORTUNITIES_REJECTED');
      expect(result.current.data).toBeUndefined();
      expect(fetcher).toHaveBeenCalledTimes(1);
    },
  );

  it.each(['hidden', 'unmount'] as const)('cancels a queued retry on %s', async (action) => {
    const fetcher = vi.fn<typeof fetch>(async () => response({}, 503));
    vi.stubGlobal('fetch', fetcher);
    const view = renderHook(() => useOpportunities(config));
    await tick();
    if (action === 'unmount') view.unmount();
    else {
      vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
      act(() => document.dispatchEvent(new Event('visibilitychange')));
    }
    await tick(1000);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0][1]!.signal!.aborted).toBe(true);
    expect(view.result.current.data).toBeUndefined();
  });

  it('an explicit reread owns a new signal and cannot inherit the old queued retry', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(response({}, 503)).mockResolvedValue(response());
    vi.stubGlobal('fetch', fetcher);
    const { result } = renderHook(() => useOpportunities(config));
    await tick();
    act(() => result.current.refresh());
    await tick(500);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(fetcher.mock.calls[0][1].signal.aborted).toBe(true);
    expect(fetcher.mock.calls[1][1].signal).not.toBe(fetcher.mock.calls[0][1].signal);
    expect(result.current.error).toBe(false);
  });
});
