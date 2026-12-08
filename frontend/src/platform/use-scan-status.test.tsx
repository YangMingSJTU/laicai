import { StrictMode, type ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useScanStatus } from './use-scan-status';
import * as api from './scans-api';

const clients: QueryClient[] = [];
function reading(deadline: number): api.ScansReading {
  return {
    expiresAtMonotonic: deadline,
    response: {
      scope: 'real',
      checked_at: '2026-10-13T08:00:00Z',
      expires_at: '2026-10-13T08:01:00Z',
      threshold_seconds: 180,
      worker_mode: 'full',
      configuration_match: 'matched',
      cycle_started_at: '2026-10-13T07:59:00Z',
      coverage: [...api.SCAN_COVERAGE],
      items: api.SCAN_COVERAGE.map((key) => ({
        key,
        execution_scope: api.SCAN_SCOPES[key],
        state: 'fresh',
        reason_code: 'RECENT_SCAN',
        started_at: '2026-10-13T07:59:00Z',
        last_scan: '2026-10-13T07:59:30Z',
        outcome: 'returned',
      })),
    },
  };
}
function probe(strict = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const wrapper = ({ children }: { children: ReactNode }) =>
    strict ? (
      <StrictMode>
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      </StrictMode>
    ) : (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
  return renderHook(() => useScanStatus('real'), { wrapper });
}
async function flush(ms = 1) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.useRealTimers();
});
describe('scan deadline store remains independent of component phases', () => {
  it('cancels the previous deadline when a new reading renews validity', async () => {
    vi.useFakeTimers();
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    vi.spyOn(api, 'getScans')
      .mockResolvedValueOnce(reading(100))
      .mockResolvedValueOnce(reading(250));
    const { result } = probe();
    await flush();
    expect(result.current.response).toBeDefined();
    now = 50;
    await act(async () => {
      await result.current.query.refetch();
    });
    await flush();
    now = 100;
    await flush(100);
    expect(result.current.expired).toBe(false);
    expect(result.current.response).toBeDefined();
    now = 250;
    await flush(150);
    expect(result.current.expired).toBe(true);
    expect(result.current.response).toBeUndefined();
  });
  it('cleans subscriptions in StrictMode without stale notifications or cached-getter warnings', async () => {
    const errors = vi.spyOn(console, 'error'),
      warnings = vi.spyOn(console, 'warn');
    vi.useFakeTimers();
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    const get = vi.spyOn(api, 'getScans').mockResolvedValue(reading(100));
    const view = probe(true);
    await flush();
    expect(view.result.current.response).toBeDefined();
    view.unmount();
    const calls = get.mock.calls.length;
    now = 1000;
    await flush(1000);
    expect(get).toHaveBeenCalledTimes(calls);
    expect(errors).not.toHaveBeenCalled();
    expect(warnings).not.toHaveBeenCalled();
  });
  it('keeps pending/running neutral, but treats a returned partial-dispatch result as attention', async () => {
    vi.useFakeTimers();
    vi.spyOn(performance, 'now').mockReturnValue(0);
    const first = reading(1000);
    Object.assign(first.response.items[0], {
      state: 'pending',
      reason_code: 'SCAN_PENDING',
      started_at: null,
      last_scan: null,
      outcome: null,
    });
    Object.assign(first.response.items[1], {
      state: 'running',
      reason_code: 'SCAN_RUNNING',
      last_scan: null,
      outcome: null,
    });
    const second = structuredClone(first);
    second.response.items[2].outcome = 'dispatch_errors';
    vi.spyOn(api, 'getScans').mockResolvedValueOnce(first).mockResolvedValueOnce(second);
    const { result } = probe();
    await flush();
    expect(result.current.attention).toBe(false);
    await act(async () => {
      await result.current.query.refetch();
    });
    await flush();
    expect(result.current.attention).toBe(true);
    expect(result.current.response).toBeDefined();
  });
});
