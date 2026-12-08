import { Activity } from 'react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { StockCashEvidence } from './StockCashEvidence';
import { StockMarket } from './StockMarket';
import { stockCashEvidenceKey, STOCK_CASH_EVIDENCE_ID } from './stock-cash-evidence-api';
import {
  installStockCashCrypto,
  stockCashEvidenceEmpty,
  stockCashEvidenceFixture,
  stockCashResponse,
} from './stock-cash-evidence.test-support';
import {
  STOCK_TEST_INSTRUMENT,
  stockProfileFixture,
  stockUnavailable,
} from './stock-profile.test-support';
import { stockProfileKey } from './stock-profile-api';
import { stockQueryKey } from './stock-distribution-query-api';

vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
const clients: QueryClient[] = [];
beforeEach(installStockCashCrypto);
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
function client() {
  const value = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(value);
  return value;
}
function mount() {
  const cache = client();
  const tree = (visible = true, disabled = false) => (
    <QueryClientProvider client={cache}>
      <Activity mode={visible ? 'visible' : 'hidden'}>
        <StockCashEvidence instrumentId={STOCK_CASH_EVIDENCE_ID} disabled={disabled} />
      </Activity>
    </QueryClientProvider>
  );
  const view = render(tree());
  return {
    ...view,
    cache,
    show: (visible: boolean) => view.rerender(tree(visible)),
    disable: () => view.rerender(tree(true, true)),
  };
}
const region = () => screen.getByRole('region', { name: '独立分红实施依据' });
function expand() {
  const detail = within(region()).getByText('查看修订、实施口径与4份来源').closest('details')!;
  act(() => {
    detail.open = true;
    fireEvent(detail, new Event('toggle'));
  });
  return detail;
}

describe('same-page independent cash evidence', () => {
  it('wraps the complete source receipt time instead of clipping its original UTC digits', () => {
    const styles = readFileSync(
      resolve(process.cwd(), 'src/market/stock-cash-evidence.css'),
      'utf8',
    );
    expect(styles).toMatch(/\.sce-sources p\s*\{[^}]*overflow-wrap:\s*anywhere;/);
  });
  it('keeps both full amounts, separate statuses and record/ex dates visible; details stay inline', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => stockCashResponse()),
    );
    mount();
    await within(region()).findByText('23.957');
    expect(within(region()).getByText('28.02423')).toBeVisible();
    expect(within(region()).getByText('报告记载已实施')).toBeVisible();
    expect(within(region()).getByText('实际实施待核验')).toBeVisible();
    for (const date of ['2025-12-18', '2025-12-19', '2026-06-25', '2026-06-26'])
      expect(within(region()).getByText(date)).toBeVisible();
    expect(within(region()).getByText(/TTM股息率保持未知/)).toBeVisible();
    expect(within(region()).getByText(/原拟现金总额/)).not.toBeVisible();
    expand();
    expect(within(region()).getByText('35,032,568,759.73 元')).toBeVisible();
    expect(within(region()).getByText('35,032,574,305.19 元')).toBeVisible();
    expect(within(region()).getByText(/年报公开发布日期未知；/)).toBeVisible();
    expect(within(region()).getAllByRole('link')).toHaveLength(4);
    expect(
      within(region()).getByText('2026-10-24T01:00:04.1234567Z', { selector: 'time' }),
    ).toBeVisible();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });
  it('empty is not zero or an inferred absence of dividends', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => stockCashResponse(stockCashEvidenceEmpty())),
    );
    mount();
    expect(await within(region()).findByText(/尚未收取独立分红实施依据/)).toBeVisible();
    expect(within(region()).queryByText('0')).toBeNull();
  });
  it('manual read is GET only; ordinary failure keeps explicitly unconfirmed dated evidence', async () => {
    let status = 200;
    const fetcher = vi.fn(async () =>
      stockCashResponse(status === 200 ? stockCashEvidenceFixture() : {}, status),
    );
    vi.stubGlobal('fetch', fetcher);
    mount();
    await within(region()).findByText('23.957');
    status = 503;
    fireEvent.click(within(region()).getByRole('button', { name: '重新读取分红依据' }));
    expect(await within(region()).findByRole('alert')).toHaveTextContent('本次更新未确认');
    expect(within(region()).getByText('23.957')).toBeVisible();
    fireEvent.focus(window);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it.each([403, 404, 'invalid'])('self %s clears only cash evidence family', async (status) => {
    let response: unknown = stockCashEvidenceFixture(),
      code = 200;
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => stockCashResponse(response, code)),
    );
    const view = mount();
    await within(region()).findByText('23.957');
    view.cache.setQueryData(stockProfileKey(STOCK_CASH_EVIDENCE_ID), { unrelated: 'profile' });
    view.cache.setQueryData(stockQueryKey(STOCK_CASH_EVIDENCE_ID), { unrelated: 'query' });
    response = {};
    code = typeof status === 'number' ? status : 200;
    fireEvent.click(within(region()).getByRole('button', { name: '重新读取分红依据' }));
    await within(region()).findByRole('alert');
    expect(within(region()).queryByText('23.957')).toBeNull();
    expect(view.cache.getQueryData(stockProfileKey(STOCK_CASH_EVIDENCE_ID))).toEqual({
      unrelated: 'profile',
    });
    expect(view.cache.getQueryData(stockQueryKey(STOCK_CASH_EVIDENCE_ID))).toEqual({
      unrelated: 'query',
    });
    expect(
      view.cache
        .getQueryCache()
        .findAll({ queryKey: stockCashEvidenceKey(STOCK_CASH_EVIDENCE_ID) })
        .every((q) => q.state.data === undefined),
    ).toBe(true);
  });
});

describe('private reader and native Activity', () => {
  it('cancels only unfinished read, resumes it and ignores old cancelled 403; complete restore does not reread', async () => {
    const held: { signal: AbortSignal; finish: (value: Response) => void }[] = [];
    const fetcher = vi.fn(
      (_url: RequestInfo | URL, init?: RequestInit) =>
        new Promise<Response>((finish) => held.push({ signal: init!.signal!, finish })),
    );
    vi.stubGlobal('fetch', fetcher);
    const view = mount();
    await waitFor(() => expect(held).toHaveLength(1));
    await act(async () => view.show(false));
    expect(held[0].signal.aborted).toBe(true);
    await act(async () => view.show(true));
    await waitFor(() => expect(held).toHaveLength(2));
    await act(async () => held[0].finish(stockCashResponse({}, 403)));
    expect(held[1].signal.aborted).toBe(false);
    await act(async () => held[1].finish(stockCashResponse()));
    await within(region()).findByText('23.957');
    const original = region();
    expand();
    await act(async () => view.show(false));
    await act(async () => view.show(true));
    expect(region()).toBe(original);
    expect(
      within(region()).getByText('查看修订、实施口径与4份来源').closest('details'),
    ).toHaveAttribute('open');
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it('resumes cancelled manual reread even when cancellation reverts to original successful data', async () => {
    const held: { signal: AbortSignal; finish: (value: Response) => void }[] = [];
    let reads = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: RequestInfo | URL, init?: RequestInit) => {
        reads++;
        return reads === 1
          ? Promise.resolve(stockCashResponse())
          : new Promise<Response>((finish) => held.push({ signal: init!.signal!, finish }));
      }),
    );
    const view = mount();
    await within(region()).findByText('23.957');
    fireEvent.click(within(region()).getByRole('button', { name: '重新读取分红依据' }));
    await waitFor(() => expect(held).toHaveLength(1));
    await act(async () => view.show(false));
    expect(held[0].signal.aborted).toBe(true);
    await act(async () => view.show(true));
    await waitFor(() => expect(held).toHaveLength(2));
    await act(async () => held[1].finish(stockCashResponse()));
    await waitFor(() =>
      expect(within(region()).getByRole('button', { name: '重新读取分红依据' })).toBeEnabled(),
    );
    await act(async () => held[0].finish(stockCashResponse({}, 403)));
    expect(within(region()).getByText('23.957')).toBeVisible();
    expect(reads).toBe(3);
  });
  it('ordinary failed read does not retry on Activity restore', async () => {
    const fetcher = vi.fn(async () => stockCashResponse({}, 503));
    vi.stubGlobal('fetch', fetcher);
    const view = mount();
    await within(region()).findByRole('alert');
    await act(async () => view.show(false));
    await act(async () => view.show(true));
    expect(fetcher).toHaveBeenCalledOnce();
  });
  it('hidden reader never cancels another visible reader of the same family', async () => {
    const held: { signal: AbortSignal; finish: (value: Response) => void }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_url: RequestInfo | URL, init?: RequestInit) =>
          new Promise<Response>((finish) => held.push({ signal: init!.signal!, finish })),
      ),
    );
    const cache = client();
    const tree = (shown: boolean) => (
      <QueryClientProvider client={cache}>
        <Activity mode={shown ? 'visible' : 'hidden'}>
          <StockCashEvidence instrumentId={STOCK_CASH_EVIDENCE_ID} />
        </Activity>
        <StockCashEvidence instrumentId={STOCK_CASH_EVIDENCE_ID} />
      </QueryClientProvider>
    );
    const view = render(tree(true));
    await waitFor(() => expect(held).toHaveLength(2));
    await act(async () => view.rerender(tree(false)));
    expect(held.filter((row) => row.signal.aborted)).toHaveLength(1);
    const visible = held.find((row) => !row.signal.aborted)!;
    await act(async () => visible.finish(stockCashResponse()));
    await screen.findByText('23.957');
  });
});

describe('stock page capability and profile independence', () => {
  it('reads stored cash on a fresh not_connected catalog without creating profile facts or permissions', async () => {
    const instrument = structuredClone(STOCK_TEST_INSTRUMENT);
    instrument.capabilities.profile = {
      status: 'not_connected',
      reason_code: 'STOCK_PROFILE_NOT_COLLECTED',
      reason: '尚未收取独立资料',
    };
    const original = structuredClone(instrument);
    const fetcher = vi.fn(async (input: RequestInfo | URL) =>
      String(input).endsWith('/stock-cash-evidence')
        ? stockCashResponse()
        : stockCashResponse(stockUnavailable()),
    );
    vi.stubGlobal('fetch', fetcher);
    const cache = client();
    render(
      <QueryClientProvider client={cache}>
        <StockMarket instrument={instrument} />
      </QueryClientProvider>,
    );
    const cash = await screen.findByRole('region', { name: '独立分红实施依据' });
    await within(cash).findByText('23.957');
    expect(within(cash).getByText('28.02423')).toBeVisible();
    expect(within(cash).getByText('报告记载已实施')).toBeVisible();
    expect(screen.queryByText('1,324.97')).toBeNull();
    expect(cache.getQueryData(stockProfileKey(STOCK_CASH_EVIDENCE_ID))).toEqual(stockUnavailable());
    expect(instrument).toEqual(original);
    expect(instrument.capabilities.research.status).toBe('disabled');
    expect(instrument.capabilities.simulation.status).toBe('disabled');
    expect(
      fetcher.mock.calls.filter(([url]) => String(url).endsWith('/stock-cash-evidence')),
    ).toHaveLength(1);
    expect(
      fetcher.mock.calls.filter(([url]) => String(url).endsWith('/stock-profile')),
    ).toHaveLength(1);
  });
  it.each([503, 404, 'invalid', 'empty'])(
    'keeps the stable distribution reader under profile %s',
    async (profileState) => {
      let profile: unknown = profileState === 'empty' ? stockUnavailable() : {};
      let profileStatus = typeof profileState === 'number' ? profileState : 200;
      const fetcher = vi.fn(async (input: RequestInfo | URL) =>
        String(input).endsWith('/stock-cash-evidence')
          ? stockCashResponse()
          : stockCashResponse(profile, profileStatus),
      );
      vi.stubGlobal('fetch', fetcher);
      const cache = client();
      render(
        <QueryClientProvider client={cache}>
          <StockMarket instrument={STOCK_TEST_INSTRUMENT} />
        </QueryClientProvider>,
      );
      await within(region()).findByText('23.957');
      const original = region();
      const root = original.closest('#stock-distributions');
      expect(root).not.toBeNull();
      expect(within(root as HTMLElement).getByRole('heading', { name: '分红记录' })).toBeVisible();
      profile = stockProfileFixture();
      profileStatus = 200;
      fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
      await screen.findByText('1,324.97');
      expect(region()).toBe(original);
      expect(
        fetcher.mock.calls.filter(([url]) => String(url).endsWith('/stock-cash-evidence')),
      ).toHaveLength(1);
    },
  );
  it('actual profile 403 clears cash family, but profile 503 is not withdrawal', async () => {
    let profileStatus = 503;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        String(input).endsWith('/stock-cash-evidence')
          ? stockCashResponse()
          : stockCashResponse({}, profileStatus),
      ),
    );
    const cache = client();
    render(
      <QueryClientProvider client={cache}>
        <StockMarket instrument={STOCK_TEST_INSTRUMENT} />
      </QueryClientProvider>,
    );
    await within(region()).findByText('23.957');
    profileStatus = 403;
    fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: '独立分红实施依据' })).toBeNull(),
    );
    expect(
      cache
        .getQueryCache()
        .findAll({ queryKey: stockCashEvidenceKey(STOCK_CASH_EVIDENCE_ID) })
        .every((q) => q.state.data === undefined),
    ).toBe(true);
  });
  it.each([200, 403])(
    'profile 403 cancels the pending cash read; late %s cannot revive or withdraw a new reader',
    async (lateStatus) => {
      let profileStatus = 200,
        cashReads = 0;
      let finish!: (response: Response) => void;
      let originalSignal!: AbortSignal;
      vi.stubGlobal(
        'fetch',
        vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
          if (!String(input).endsWith('/stock-cash-evidence'))
            return stockCashResponse(stockProfileFixture(), profileStatus);
          cashReads++;
          if (cashReads === 2) {
            originalSignal = init!.signal!;
            return new Promise<Response>((resolve) => {
              finish = resolve;
            });
          }
          return stockCashResponse();
        }),
      );
      const cache = client();
      render(
        <QueryClientProvider client={cache}>
          <StockMarket instrument={STOCK_TEST_INSTRUMENT} />
        </QueryClientProvider>,
      );
      await within(region()).findByText('23.957');
      fireEvent.click(within(region()).getByRole('button', { name: '重新读取分红依据' }));
      await waitFor(() => expect(cashReads).toBe(2));
      profileStatus = 403;
      fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
      await waitFor(() =>
        expect(screen.queryByRole('region', { name: '独立分红实施依据' })).toBeNull(),
      );
      expect(originalSignal.aborted).toBe(true);
      expect(
        cache
          .getQueryCache()
          .findAll({ queryKey: stockCashEvidenceKey(STOCK_CASH_EVIDENCE_ID) })
          .every((query) => query.state.data === undefined),
      ).toBe(true);
      if (lateStatus === 200) {
        await act(async () => finish(stockCashResponse()));
        expect(screen.queryByRole('region', { name: '独立分红实施依据' })).toBeNull();
        expect(
          cache
            .getQueryCache()
            .findAll({ queryKey: stockCashEvidenceKey(STOCK_CASH_EVIDENCE_ID) })
            .every((query) => query.state.data === undefined),
        ).toBe(true);
      } else {
        profileStatus = 200;
        fireEvent.click(screen.getByRole('button', { name: '重新读取股票资料' }));
        const restored = await screen.findByRole('region', { name: '独立分红实施依据' });
        await within(restored).findByText('23.957');
        const replacement = region();
        await act(async () => finish(stockCashResponse({}, 403)));
        expect(region()).toBe(replacement);
        expect(within(region()).getByText('23.957')).toBeVisible();
        expect(cashReads).toBe(3);
      }
    },
  );
  it('catalog capability withdrawal clears even cached inactive readers', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        String(input).endsWith('/stock-cash-evidence')
          ? stockCashResponse()
          : stockCashResponse(stockUnavailable()),
      ),
    );
    const cache = client();
    const tree = (disabled: boolean) => (
      <QueryClientProvider client={cache}>
        <StockMarket instrument={STOCK_TEST_INSTRUMENT} disabled={disabled} />
      </QueryClientProvider>
    );
    const view = render(tree(false));
    await within(region()).findByText('23.957');
    cache.setQueryData(
      [...stockCashEvidenceKey(STOCK_CASH_EVIDENCE_ID), 'inactive'],
      stockCashEvidenceFixture(),
    );
    await act(async () => view.rerender(tree(true)));
    expect(screen.queryByRole('region', { name: '独立分红实施依据' })).toBeNull();
    expect(
      cache
        .getQueryCache()
        .findAll({ queryKey: stockCashEvidenceKey(STOCK_CASH_EVIDENCE_ID) })
        .every((q) => q.state.data === undefined),
    ).toBe(true);
  });
  it('catalog profile capability disables cash even before a caller supplies the page disabled prop', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        String(input).endsWith('/stock-cash-evidence')
          ? stockCashResponse()
          : stockCashResponse(stockUnavailable()),
      ),
    );
    const cache = client();
    const tree = (instrument: typeof STOCK_TEST_INSTRUMENT) => (
      <QueryClientProvider client={cache}>
        <StockMarket instrument={instrument} />
      </QueryClientProvider>
    );
    const view = render(tree(STOCK_TEST_INSTRUMENT));
    await within(region()).findByText('23.957');
    const next = structuredClone(STOCK_TEST_INSTRUMENT);
    next.capabilities.profile = {
      status: 'disabled',
      reason_code: 'WITHDRAWN',
      reason: '展示能力撤回',
    };
    await act(async () => view.rerender(tree(next)));
    expect(screen.queryByRole('region', { name: '独立分红实施依据' })).toBeNull();
    expect(
      cache
        .getQueryCache()
        .findAll({ queryKey: stockCashEvidenceKey(STOCK_CASH_EVIDENCE_ID) })
        .every((q) => q.state.data === undefined),
    ).toBe(true);
  });
});

// Keep this suite's original closed transport boundary. The independent share
// reader is covered with its real decoder/lifecycle in StockShareEvidence.test.tsx.
vi.mock('./use-stock-share-evidence', () => ({
  useStockShareEvidence: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
  }),
  useStockShareEvidenceWithdrawal: () => undefined,
}));
