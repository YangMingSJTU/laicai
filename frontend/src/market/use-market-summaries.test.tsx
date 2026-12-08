import { Activity } from 'react';
import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { marketSummariesKey } from './market-summaries-api';
import { marketSummariesFixture, marketSummariesResponse } from './market-summaries.test-support';
import { useMarketSummaries } from './use-market-summaries';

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
  const observed: { response: boolean; current: boolean; expired: boolean }[] = [];
  function Probe({ enabled, capture }: { enabled: boolean; capture: boolean }) {
    const value = useMarketSummaries(enabled);
    if (capture)
      observed.push({
        response: Boolean(value.response),
        current: value.current,
        expired: value.expired,
      });
    return (
      <section
        aria-label="列表摘要"
        data-current={String(value.current)}
        data-expired={String(value.expired)}
      >
        <output aria-label="原快照">{value.snapshot?.items[0].quote?.price ?? '无摘要'}</output>
        <output aria-label="当前摘要">{value.response?.items[0].quote?.price ?? '未核对'}</output>
        <output aria-label="错误">{value.query.isError ? '读取失败' : ''}</output>
        <button onClick={() => void value.query.refetch()}>重读摘要</button>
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
const fresh = () => marketSummariesFixture(new Date().toISOString());
const current = () => screen.getByRole('region', { name: '列表摘要' });

describe('independent directory summary query', () => {
  it('does not read or observe while disabled and shares one batch when enabled', async () => {
    const fetcher = vi.fn(async () => marketSummariesResponse(fresh())),
      source = setup(fetcher, false);
    await act(async () => {});
    expect(fetcher).not.toHaveBeenCalled();
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: marketSummariesKey, exact: true })
        ?.getObserversCount(),
    ).toBe(0);
    source.update(true);
    await waitFor(() => expect(current()).toHaveAttribute('data-current', 'true'));
    expect(fetcher).toHaveBeenCalledTimes(1);
    source.update(true);
    await act(async () => {});
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(
      source.client
        .getQueryCache()
        .getAll()
        .map((query) => query.queryKey),
    ).toEqual([marketSummariesKey]);
  });
  it('cancels an unfinished read on collapse, preserves old cache and rejects late success', async () => {
    let finish!: (response: Response) => void, signal!: AbortSignal;
    const fetcher = vi
      .fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>()
      .mockImplementationOnce(async () => marketSummariesResponse(fresh()))
      .mockImplementationOnce(
        (_input, init) =>
          new Promise((resolve) => {
            finish = resolve;
            signal = init!.signal!;
          }),
      )
      .mockImplementation(async () => marketSummariesResponse(fresh()));
    const source = setup(fetcher);
    await waitFor(() => expect(current()).toHaveAttribute('data-current', 'true'));
    fireEvent.click(screen.getByRole('button', { name: '重读摘要' }));
    await waitFor(() => expect(signal).toBeDefined());
    await act(async () => source.update(false));
    expect(signal.aborted).toBe(true);
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: marketSummariesKey, exact: true })!
        .getObserversCount(),
    ).toBe(0);
    expect(source.client.getQueryData(marketSummariesKey)).toBeDefined();
    const late = fresh();
    late.items[0].instrument.name = '迟到错误身份';
    await act(async () => finish(marketSummariesResponse(late)));
    expect(JSON.stringify(source.client.getQueryData(marketSummariesKey))).not.toContain(
      '迟到错误身份',
    );
    source.update(true);
    await waitFor(() => expect(current()).toHaveAttribute('data-current', 'true'));
    expect(screen.getByLabelText('当前摘要')).toHaveTextContent('4.26');
  });
  it('keeps a clearly noncurrent original snapshot on 503 without automatic retry', async () => {
    const value = fresh(),
      fetcher = vi
        .fn()
        .mockResolvedValueOnce(marketSummariesResponse(value))
        .mockImplementation(async () => marketSummariesResponse({ private: 'UNTRUSTED' }, 503));
    setup(fetcher);
    await waitFor(() => expect(current()).toHaveAttribute('data-current', 'true'));
    fireEvent.click(screen.getByRole('button', { name: '重读摘要' }));
    await waitFor(() => expect(screen.getByLabelText('错误')).toHaveTextContent('读取失败'));
    expect(current()).toHaveAttribute('data-current', 'false');
    expect(screen.getByLabelText('原快照')).toHaveTextContent('4.26');
    expect(screen.getByLabelText('当前摘要')).toHaveTextContent('未核对');
    expect(document.body).not.toHaveTextContent('UNTRUSTED');
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it.each([403, 'invalid'] as const)('withdraws only its own family on %s', async (failure) => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(marketSummariesResponse(fresh()))
      .mockImplementation(async () =>
        marketSummariesResponse(
          failure === 403 ? { private: 'hidden' } : {},
          failure === 403 ? 403 : 200,
        ),
      );
    const source = setup(fetcher);
    const detailKey = ['service', 'stock-daily', 'XSHG:600519'];
    source.client.setQueryData(detailKey, { original: 'independent stock detail' });
    await waitFor(() => expect(current()).toHaveAttribute('data-current', 'true'));
    fireEvent.click(screen.getByRole('button', { name: '重读摘要' }));
    await waitFor(() => expect(screen.getByLabelText('错误')).toHaveTextContent('读取失败'));
    expect(screen.getByLabelText('原快照')).toHaveTextContent('无摘要');
    expect(current()).toHaveAttribute('data-current', 'false');
    expect(source.client.getQueryData(detailKey)).toEqual({ original: 'independent stock detail' });
  });
  it('uses Activity cleanup to pause hidden reads and withdraws expired state in the first reveal render', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    vi.setSystemTime(new Date('2026-10-20T12:00:00Z'));
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(marketSummariesResponse(fresh()))
      .mockImplementation(() => new Promise<Response>(() => {}));
    const source = setup(fetcher);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(current()).toHaveAttribute('data-current', 'true');
    await act(async () => source.update(true, false));
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: marketSummariesKey, exact: true })!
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
    expect(screen.getByLabelText('原快照')).toHaveTextContent('4.26');
  });
  it('expires by monotonic elapsed time without collection or interval IO', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    vi.setSystemTime(new Date('2026-10-20T12:00:00Z'));
    const fetcher = vi.fn(async () => marketSummariesResponse(fresh()));
    setup(fetcher);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(current()).toHaveAttribute('data-current', 'true');
    vi.setSystemTime(new Date('2026-10-19T12:00:00Z'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_001);
    });
    expect(current()).toHaveAttribute('data-current', 'false');
    expect(current()).toHaveAttribute('data-expired', 'true');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it('keeps a still-valid cached batch through a forty-second collapsed interval', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'performance', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'],
    });
    vi.setSystemTime(new Date('2026-10-20T12:00:00Z'));
    const fetcher = vi.fn(async () => marketSummariesResponse(fresh()));
    const source = setup(fetcher);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(current()).toHaveAttribute('data-current', 'true');
    await act(async () => source.update(false));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(40_000);
    });
    expect(
      source.client
        .getQueryCache()
        .find({ queryKey: marketSummariesKey, exact: true })!
        .getObserversCount(),
    ).toBe(0);
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => source.update(true));
    expect(current()).toHaveAttribute('data-current', 'true');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
});
