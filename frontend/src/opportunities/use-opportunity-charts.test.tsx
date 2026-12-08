import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { publicMonitorConfig } from '../public-monitor/config';
import { useOpportunityCharts } from './use-opportunity-charts';
import { chartBinding, chartFixture } from './charts.test-support';

const config = publicMonitorConfig({
  VITE_LAICAI_PUBLIC_API_ORIGIN: 'https://test-chart.tailfixture.ts.net',
  VITE_LAICAI_PUBLIC_API_HOST: 'test-chart.tailfixture.ts.net',
});
const response = (value: unknown) =>
  new Response(JSON.stringify(value), {
    headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
  });
afterEach(() => vi.unstubAllGlobals());
describe('independent daily chart reader', () => {
  it('shares one batch across quote-only changes and rereads only explicit refresh or new analysis', async () => {
    const fetcher = vi.fn<typeof fetch>(async () => response(chartFixture()));
    vi.stubGlobal('fetch', fetcher);
    const { result, rerender } = renderHook(
      ({ binding }) => useOpportunityCharts(config, binding.analysis, binding.candidates),
      { initialProps: { binding: chartBinding() } },
    );
    await waitFor(() => expect(result.current.data?.items).toHaveLength(1));
    const changed = chartBinding();
    changed.candidates[0].state = 'waiting_quote';
    rerender({ binding: changed });
    expect(result.current.data?.items).toHaveLength(1);
    expect(fetcher).toHaveBeenCalledTimes(1);
    act(() => result.current.refresh());
    await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.pending).toBe(false));
    const next = chartFixture();
    const nextBinding = chartBinding();
    nextBinding.analysis.id = 'f'.repeat(64);
    fetcher.mockImplementation(async () =>
      response({ ...next, analysis_id: nextBinding.analysis.id }),
    );
    rerender({ binding: nextBinding });
    await waitFor(() => expect(result.current.data?.analysis_id).toBe('f'.repeat(64)));
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(fetcher.mock.calls[0][0]).toBe(
      config.public_api_origin + '/api/v1/opportunities/' + 'a'.repeat(64) + '/charts',
    );
  });
  it('withdraws prior chart facts on a denied or malformed reread', async () => {
    const fetcher = vi.fn<typeof fetch>(async () => response(chartFixture()));
    const withdrawn = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    const binding = chartBinding();
    const { result } = renderHook(() =>
      useOpportunityCharts(
        config,
        binding.analysis,
        binding.candidates,
        true,
        undefined,
        withdrawn,
      ),
    );
    await waitFor(() => expect(result.current.data).toBeDefined());
    fetcher.mockImplementation(async () => new Response('', { status: 403 }));
    act(() => result.current.refresh());
    expect(result.current.data).toBeUndefined();
    await waitFor(() => expect(result.current.error).toBe(true));
    expect(withdrawn).toHaveBeenCalledWith();
    fetcher.mockImplementation(async () =>
      response({ ...chartFixture(), input_hash: 'f'.repeat(64) }),
    );
    act(() => result.current.refresh());
    await waitFor(() => expect(result.current.error).toBe(true));
    expect(result.current.data).toBeUndefined();
  });
  it('does not revive a cancelled response after the identity disappears', async () => {
    let finish!: (response: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            finish = resolve;
          }),
      ),
    );
    const binding = chartBinding();
    const { result, rerender } = renderHook(
      ({ enabled }) => useOpportunityCharts(config, binding.analysis, binding.candidates, enabled),
      { initialProps: { enabled: true } },
    );
    rerender({ enabled: false });
    await act(async () => finish(response(chartFixture())));
    expect(result.current.data).toBeUndefined();
    expect(result.current.pending).toBe(false);
  });
});
