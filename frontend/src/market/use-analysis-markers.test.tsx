import { Activity } from 'react';
import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { marketAnalysisMarkersKey } from './analysis-markers-api';
import { analysisMarkersFixture, analysisMarkersResponse } from './analysis-markers.test-support';
import { marketSummariesKey } from './market-summaries-api';
import { useMarketAnalysisMarkers } from './use-analysis-markers';

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  focusManager.setFocused(undefined);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
function setup(
  fetcher: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>,
  enabled = true,
) {
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  const observed: { current: boolean; response: boolean; expired: boolean }[] = [];
  function Probe({ enabled, capture }: { enabled: boolean; capture: boolean }) {
    const value = useMarketAnalysisMarkers(enabled);
    if (capture)
      observed.push({
        current: value.current,
        response: Boolean(value.response),
        expired: value.expired,
      });
    return (
      <section
        aria-label="分析标记"
        data-current={String(value.current)}
        data-expired={String(value.expired)}
      >
        <output aria-label="原登记数">
          {value.snapshot?.items[0].registered_release_count ?? '未知'}
        </output>
        <output aria-label="当前登记数">
          {value.response?.items[0].registered_release_count ?? '未核对'}
        </output>
        <output aria-label="读取状态">
          {value.query.isError ? '失败' : value.query.isFetching ? '读取中' : '完成'}
        </output>
        <button onClick={() => void value.query.refetch()}>重读标记</button>
      </section>
    );
  }
  const tree = (active: boolean, shown = true, capture = false) => (
    <QueryClientProvider client={client}>
      <Activity mode={shown ? 'visible' : 'hidden'}>
        <Probe enabled={active} capture={capture} />
      </Activity>
    </QueryClientProvider>
  );
  const view = render(tree(enabled));
  return {
    client,
    observed,
    update: (active: boolean, shown = true, capture = false) =>
      view.rerender(tree(active, shown, capture)),
  };
}
const fresh = () => analysisMarkersFixture(new Date().toISOString());
const root = () => screen.getByRole('region', { name: '分析标记' });
const reread = () => fireEvent.click(screen.getByRole('button', { name: '重读标记' }));

describe('independent registration-marker query lifecycle', () => {
  it('does not read or retain an observer when disabled and uses just its own family', async () => {
    const fetcher = vi.fn(async () => analysisMarkersResponse(fresh())),
      source = setup(fetcher, false);
    await act(async () => {});
    expect(fetcher).not.toHaveBeenCalled();
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: marketAnalysisMarkersKey, exact: true })!
        .getObserversCount(),
    ).toBe(0);
    source.update(true);
    await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
    source.update(true);
    await act(async () => {});
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(
      source.client
        .getQueryCache()
        .getAll()
        .map((query) => query.queryKey),
    ).toEqual([marketAnalysisMarkersKey]);
  });
  it('preserves a real zero count rather than replacing it with unknown', async () => {
    const value = fresh();
    value.items[0].registered_release_count = 0;
    setup(vi.fn(async () => analysisMarkersResponse(value)));
    await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
    expect(screen.getByLabelText('当前登记数')).toHaveTextContent(/^0$/);
  });
  it('cancels unfinished reads on collapse while preserving cache and rejecting late values', async () => {
    let signal!: AbortSignal, finish!: (response: Response) => void;
    const fetcher = vi
      .fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>()
      .mockImplementationOnce(async () => analysisMarkersResponse(fresh()))
      .mockImplementationOnce(
        (_input, init) =>
          new Promise((resolve) => {
            signal = init!.signal!;
            finish = resolve;
          }),
      );
    const source = setup(fetcher);
    await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
    reread();
    await waitFor(() => expect(signal).toBeDefined());
    await act(async () => source.update(false));
    expect(signal.aborted).toBe(true);
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: marketAnalysisMarkersKey, exact: true })!
        .getObserversCount(),
    ).toBe(0);
    expect(source.client.getQueryData(marketAnalysisMarkersKey)).toBeDefined();
    const late = fresh();
    late.items[0].registered_release_count = 199;
    await act(async () => finish(analysisMarkersResponse(late)));
    source.update(true);
    await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
    expect(screen.getByLabelText('当前登记数')).toHaveTextContent(/^2$/);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it.each([503, 422])(
    'keeps only an explicitly old noncurrent snapshot after %s',
    async (status) => {
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(analysisMarkersResponse(fresh()))
        .mockImplementation(async () =>
          analysisMarkersResponse(
            {
              detail: {
                code: 'MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED',
                private: 'DO_NOT_RENDER',
              },
            },
            status,
          ),
        );
      setup(fetcher);
      await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
      reread();
      await waitFor(() => expect(screen.getByLabelText('读取状态')).toHaveTextContent('失败'));
      expect(root()).toHaveAttribute('data-current', 'false');
      expect(screen.getByLabelText('原登记数')).toHaveTextContent(/^2$/);
      expect(screen.getByLabelText('当前登记数')).toHaveTextContent('未核对');
      expect(fetcher).toHaveBeenCalledTimes(2);
      expect(document.body).not.toHaveTextContent('DO_NOT_RENDER');
    },
  );
  it.each([403, 'invalid'] as const)(
    'withdraws only B on %s, and a following 503 cannot revive it',
    async (failure) => {
      const fetcher = vi
        .fn()
        .mockResolvedValueOnce(analysisMarkersResponse(fresh()))
        .mockResolvedValueOnce(
          analysisMarkersResponse(
            failure === 403 ? { private: true } : {},
            failure === 403 ? 403 : 200,
          ),
        )
        .mockResolvedValueOnce(analysisMarkersResponse({}, 503))
        .mockImplementation(async () => analysisMarkersResponse(fresh()));
      const source = setup(fetcher),
        detailKey = ['service', 'stock-daily', 'XSHG:600519'];
      source.client.setQueryData(marketSummariesKey, { original: 'valid quote' });
      source.client.setQueryData(detailKey, { original: 'selected daily' });
      await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
      reread();
      await waitFor(() => expect(screen.getByLabelText('读取状态')).toHaveTextContent('失败'));
      expect(screen.getByLabelText('原登记数')).toHaveTextContent('未知');
      expect(source.client.getQueryData(marketSummariesKey)).toEqual({ original: 'valid quote' });
      expect(source.client.getQueryData(detailKey)).toEqual({ original: 'selected daily' });
      reread();
      await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(3));
      await waitFor(() => expect(screen.getByLabelText('读取状态')).toHaveTextContent('失败'));
      expect(screen.getByLabelText('原登记数')).toHaveTextContent('未知');
      expect(root()).toHaveAttribute('data-current', 'false');
      reread();
      await waitFor(() => expect(root()).toHaveAttribute('data-current', 'true'));
      expect(screen.getByLabelText('当前登记数')).toHaveTextContent(/^2$/);
    },
  );
  it('rechecks monotonic expiry in the first render after Activity restoration', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    vi.setSystemTime(new Date('2026-10-20T12:00:00Z'));
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(analysisMarkersResponse(fresh()))
      .mockImplementation(() => new Promise<Response>(() => {}));
    const source = setup(fetcher);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(root()).toHaveAttribute('data-current', 'true');
    await act(async () => source.update(true, false));
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: marketAnalysisMarkersKey, exact: true })!
        .getObserversCount(),
    ).toBe(0);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_001);
      focusManager.setFocused(false);
      focusManager.setFocused(true);
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => source.update(true, true, true));
    expect(source.observed[0]).toEqual({ response: false, current: false, expired: true });
    expect(screen.getByLabelText('原登记数')).toHaveTextContent(/^2$/);
  });
  it('does not poll and does not shorten cache freshness after a forty-second collapse', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    vi.setSystemTime(new Date('2026-10-20T12:00:00Z'));
    const fetcher = vi.fn(async () => analysisMarkersResponse(fresh())),
      source = setup(fetcher);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(root()).toHaveAttribute('data-current', 'true');
    await act(async () => source.update(false));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(40_000);
    });
    await act(async () => source.update(true));
    expect(root()).toHaveAttribute('data-current', 'true');
    expect(fetcher).toHaveBeenCalledTimes(1);
    vi.setSystemTime(new Date('2026-10-19T12:00:00Z'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_001);
    });
    expect(root()).toHaveAttribute('data-current', 'false');
    expect(root()).toHaveAttribute('data-expired', 'true');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
});
