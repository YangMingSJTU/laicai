import { Activity } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { StockShareEvidence, StockShareEvidenceNotes } from './StockShareEvidence';
import { StockMarket } from './StockMarket';
import { STOCK_SHARE_EVIDENCE_ID, stockShareEvidenceKey } from './stock-share-evidence-api';
import { useStockShareEvidence } from './use-stock-share-evidence';
import {
  installStockShareCrypto,
  stockShareEvidenceEmpty,
  stockShareEvidenceFixture,
  stockShareResponse,
} from './stock-share-evidence.test-support';
import {
  STOCK_TEST_INSTRUMENT,
  stockProfileFixture,
  stockUnavailable,
} from './stock-profile.test-support';
import { stockProfileKey } from './stock-profile-api';
import { stockCashEvidenceKey } from './stock-cash-evidence-api';

vi.mock('./StockCashEvidence', () => ({ StockCashEvidence: () => null }));
vi.mock('./use-stock-profile-refresh', () => ({
  useStockProfileRefresh: () => ({
    query: { isFetching: false, isError: false, refetch: vi.fn() },
    response: undefined,
    expired: false,
  }),
}));
const clients: QueryClient[] = [];
beforeEach(installStockShareCrypto);
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function cache() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  return client;
}
function Reader({ label = '股本测试', disabled = false }: { label?: string; disabled?: boolean }) {
  const reading = useStockShareEvidence(STOCK_SHARE_EVIDENCE_ID, disabled);
  return (
    <section aria-label={label}>
      <dl>
        <StockShareEvidence reading={reading} />
      </dl>
      <StockShareEvidenceNotes reading={reading} />
    </section>
  );
}
function service() {
  const state = {
    share: stockShareEvidenceFixture() as unknown,
    shareStatus: 200,
    profile: stockUnavailable() as unknown,
    profileStatus: 200,
  };
  const fetcher = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
    async (input) => {
      const url = decodeURIComponent(String(input));
      if (url === `/api/v1/instruments/${STOCK_SHARE_EVIDENCE_ID}/stock-share-evidence`)
        return stockShareResponse(state.share, state.shareStatus);
      if (url === `/api/v1/instruments/${STOCK_SHARE_EVIDENCE_ID}/stock-profile`)
        return stockShareResponse(state.profile, state.profileStatus);
      throw new Error('UNEXPECTED_SHARE_TEST_REQUEST');
    },
  );
  vi.stubGlobal('fetch', fetcher);
  return {
    state,
    fetcher,
    shareReads: () =>
      fetcher.mock.calls.filter(([input]) => String(input).endsWith('/stock-share-evidence')),
  };
}
function mountMarket() {
  const client = cache();
  const instrument = structuredClone(STOCK_TEST_INSTRUMENT);
  instrument.capabilities.profile.status = 'not_connected';
  const tree = (disabled = false) => (
    <QueryClientProvider client={client}>
      <StockMarket instrument={instrument} disabled={disabled} />
    </QueryClientProvider>
  );
  const view = render(tree());
  return {
    client,
    instrument,
    ...view,
    disable: () => view.rerender(tree(true)),
    enable: () => view.rerender(tree()),
  };
}
const company = () => screen.getByRole('region', { name: '公司与股本' });
const value = '1,250,081,601 股';

describe('same-page independent share evidence', () => {
  it('shows dated exact shares with a fresh not_connected profile, original anchor and no fabricated quote', async () => {
    const source = service();
    mountMarket();
    expect(await within(company()).findByText(value)).toBeVisible();
    expect(company()).toHaveTextContent('截至 2026-06-30 · 完整整数股');
    expect(company()).toHaveTextContent('贵州茅台');
    expect(company()).toHaveTextContent('资料尚未就绪');
    expect(company()).toHaveTextContent('报告期股数不能拼接另一日期价格推算当前总市值');
    expect(company()).toHaveAttribute('id', 'stock-company');
    expect(screen.getByRole('link', { name: '公司与股本' })).toHaveAttribute(
      'href',
      '#stock-company',
    );
    expect(screen.queryByRole('region', { name: '报告期财务' })).toBeNull();
    expect(screen.queryByText('1,324.97')).toBeNull();
    expect(document.querySelector('.published-market')).toBeNull();
    expect(source.shareReads()).toHaveLength(1);
    fireEvent.click(screen.getByText('展开分类口径与股本说明'));
    const notes = screen.getByText('展开分类口径与股本说明').closest('details')!;
    expect(notes).toHaveAttribute('open');
    expect(notes).toHaveTextContent('2,188,614 股');
    expect(notes).toHaveTextContent('2026-05-28');
    expect(notes).toHaveTextContent('半报公开发布日期未知');
    expect(within(notes).getAllByRole('link')).toHaveLength(2);
    expect(source.shareReads()).toHaveLength(1);
  });
  it('keeps the same company DOM, original disclosure and one reader as profile readiness changes', async () => {
    const source = service();
    const mounted = mountMarket();
    await within(company()).findByText(value);
    const original = company();
    fireEvent.click(screen.getByText('展开分类口径与股本说明'));
    const details = screen.getByText('展开分类口径与股本说明').closest('details')!;
    source.state.profile = stockProfileFixture();
    await act(async () => {
      await mounted.client.refetchQueries({ queryKey: stockProfileKey(STOCK_SHARE_EVIDENCE_ID) });
    });
    await screen.findByText('1,324.97');
    expect(company()).toBe(original);
    expect(screen.getAllByRole('region', { name: '公司与股本' })).toHaveLength(1);
    expect(screen.getByText('展开分类口径与股本说明').closest('details')).toBe(details);
    expect(details).toHaveAttribute('open');
    expect(details).toHaveTextContent('125,008.16 万股');
    expect(details).toHaveTextContent(`截至 ${stockProfileFixture().profile.shares.as_of}`);
    expect(within(company()).getByText(value)).toBeVisible();
    expect(source.shareReads()).toHaveLength(1);
  });
  it('does not cancel or duplicate a pending independent share read when profile arrives', async () => {
    const source = service();
    let finish!: (response: Response) => void;
    let signal!: AbortSignal;
    source.fetcher.mockImplementation(async (input, init) => {
      if (String(input).endsWith('/stock-share-evidence')) {
        signal = init!.signal!;
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      }
      expect(String(input)).toMatch(/\/stock-profile$/);
      return stockShareResponse(source.state.profile);
    });
    const mounted = mountMarket();
    await screen.findByText(stockUnavailable().quality.reason);
    const original = company();
    const details = screen.getByText('展开分类口径与股本说明').closest('details')!;
    fireEvent.click(screen.getByText('展开分类口径与股本说明'));
    source.state.profile = stockProfileFixture();
    await act(async () => {
      await mounted.client.refetchQueries({ queryKey: stockProfileKey(STOCK_SHARE_EVIDENCE_ID) });
    });
    await screen.findByText('1,324.97');
    expect(company()).toBe(original);
    expect(signal.aborted).toBe(false);
    expect(source.shareReads()).toHaveLength(1);
    await act(async () => finish(stockShareResponse()));
    expect(await within(company()).findByText(value)).toBeVisible();
    expect(screen.getByText('展开分类口径与股本说明').closest('details')).toBe(details);
    expect(details).toHaveAttribute('open');
  });
  it.each([503, 404, 'invalid', 'empty'] as const)(
    'profile %s does not withdraw independent shares',
    async (failure) => {
      const source = service();
      const mounted = mountMarket();
      await within(company()).findByText(value);
      if (typeof failure === 'number') source.state.profileStatus = failure;
      else source.state.profile = failure === 'empty' ? stockUnavailable() : { invalid: true };
      await act(async () => {
        await mounted.client.refetchQueries({ queryKey: stockProfileKey(STOCK_SHARE_EVIDENCE_ID) });
      });
      expect(within(company()).getByText(value)).toBeVisible();
      expect(source.shareReads()).toHaveLength(1);
    },
  );
  it.each(['page', 'catalog', 'profile403'] as const)(
    'shared withdrawal %s removes the company and entire share family',
    async (mode) => {
      const source = service();
      const mounted = mountMarket();
      await within(company()).findByText(value);
      if (mode === 'page') mounted.disable();
      else if (mode === 'catalog') {
        mounted.instrument.capabilities.profile.status = 'disabled';
        mounted.enable();
      } else {
        source.state.profileStatus = 403;
        await act(async () => {
          await mounted.client.refetchQueries({
            queryKey: stockProfileKey(STOCK_SHARE_EVIDENCE_ID),
          });
        });
      }
      await waitFor(() => expect(screen.queryByRole('region', { name: '公司与股本' })).toBeNull());
      expect(
        mounted.client
          .getQueryCache()
          .findAll({ queryKey: stockShareEvidenceKey(STOCK_SHARE_EVIDENCE_ID) })
          .every((query) => query.state.data === undefined),
      ).toBe(true);
      expect(screen.queryByRole('link', { name: '公司与股本' })).toBeNull();
    },
  );
  it('retains dated old shares explicitly unconfirmed on own503 and then revalidates', async () => {
    const source = service();
    mountMarket();
    await within(company()).findByText(value);
    source.state.shareStatus = 503;
    fireEvent.click(screen.getByRole('button', { name: '重新读取股本依据' }));
    await screen.findByText(/本次更新未确认/);
    expect(within(company()).getByText(value)).toBeVisible();
    expect(company()).toHaveTextContent('2026-06-30');
    source.state.shareStatus = 200;
    fireEvent.click(screen.getByRole('button', { name: '重新读取股本依据' }));
    await waitFor(() => expect(screen.queryByText(/本次更新未确认/)).toBeNull());
    expect(source.shareReads()).toHaveLength(3);
  });
  it.each([403, 404, 'invalid', 'digest'] as const)(
    'own%s clears only shares and never revives an old good response',
    async (failure) => {
      const source = service();
      const mounted = mountMarket();
      await within(company()).findByText(value);
      const cashKey = [...stockCashEvidenceKey(STOCK_SHARE_EVIDENCE_ID), 'independent'];
      mounted.client.setQueryData(cashKey, { sentinel: true });
      if (typeof failure === 'number') source.state.shareStatus = failure;
      else if (failure === 'digest')
        source.state.share = { ...stockShareEvidenceFixture(), snapshot_id: 'f'.repeat(64) };
      else source.state.share = { invalid: true };
      fireEvent.click(screen.getByRole('button', { name: '重新读取股本依据' }));
      await waitFor(() => expect(within(company()).queryByText(value)).toBeNull());
      expect(company()).toHaveTextContent('待核验');
      expect(
        mounted.client
          .getQueryCache()
          .findAll({ queryKey: stockShareEvidenceKey(STOCK_SHARE_EVIDENCE_ID) })
          .every((query) => query.state.data === undefined),
      ).toBe(true);
      expect(mounted.client.getQueryData(cashKey)).toEqual({ sentinel: true });
    },
  );
  it.each([200, 403])(
    'cancelled late%s cannot revive facts or withdraw the replacement',
    async (lateStatus) => {
      const source = service();
      const mounted = mountMarket();
      await within(company()).findByText(value);
      let finish!: (response: Response) => void;
      let signal!: AbortSignal;
      source.fetcher.mockImplementationOnce(async (_input, init) => {
        signal = init!.signal!;
        return new Promise<Response>((resolve) => {
          finish = resolve;
        });
      });
      fireEvent.click(screen.getByRole('button', { name: '重新读取股本依据' }));
      await waitFor(() => expect(signal).toBeDefined());
      mounted.disable();
      expect(signal.aborted).toBe(true);
      mounted.enable();
      await within(company()).findByText(value);
      const replacement = company();
      await act(async () =>
        finish(
          stockShareResponse(lateStatus === 200 ? stockShareEvidenceFixture() : {}, lateStatus),
        ),
      );
      expect(company()).toBe(replacement);
      expect(within(company()).getByText(value)).toBeVisible();
    },
  );
  it('keeps Activity observers independent and resumes only unfinished cancelled reads', async () => {
    const source = service();
    const client = cache();
    const tree = (shown: boolean) => (
      <QueryClientProvider client={client}>
        <Activity mode={shown ? 'visible' : 'hidden'}>
          <Reader label="第一个" />
        </Activity>
        <Reader label="第二个" />
      </QueryClientProvider>
    );
    const view = render(tree(true));
    await within(screen.getByRole('region', { name: '第一个' })).findByText(value);
    await within(screen.getByRole('region', { name: '第二个' })).findByText(value);
    expect(source.shareReads()).toHaveLength(2);
    view.rerender(tree(false));
    view.rerender(tree(true));
    expect(source.shareReads()).toHaveLength(2);
    let finish!: (response: Response) => void;
    let signal!: AbortSignal;
    source.fetcher.mockImplementationOnce(async (_input, init) => {
      signal = init!.signal!;
      return new Promise<Response>((resolve) => {
        finish = resolve;
      });
    });
    fireEvent.click(
      within(screen.getByRole('region', { name: '第一个' })).getByRole('button', {
        name: '重新读取股本依据',
      }),
    );
    await waitFor(() => expect(signal).toBeDefined());
    view.rerender(tree(false));
    expect(signal.aborted).toBe(true);
    expect(within(screen.getByRole('region', { name: '第二个' })).getByText(value)).toBeVisible();
    view.rerender(tree(true));
    await waitFor(() => expect(source.shareReads()).toHaveLength(4));
    await act(async () => finish(stockShareResponse({}, 403)));
    expect(within(screen.getByRole('region', { name: '第一个' })).getByText(value)).toBeVisible();
    expect(within(screen.getByRole('region', { name: '第二个' })).getByText(value)).toBeVisible();
  });
  it('clears the share family across two observers after an admitted bad latest read', async () => {
    const source = service();
    const client = cache();
    render(
      <QueryClientProvider client={client}>
        <Reader label="第一个" />
        <Reader label="第二个" />
      </QueryClientProvider>,
    );
    const first = screen.getByRole('region', { name: '第一个' });
    const second = screen.getByRole('region', { name: '第二个' });
    await within(first).findByText(value);
    await within(second).findByText(value);
    source.state.share = { ...stockShareEvidenceFixture(), snapshot_id: 'f'.repeat(64) };
    fireEvent.click(within(first).getByRole('button', { name: '重新读取股本依据' }));
    await waitFor(() => expect(within(first).queryByText(value)).toBeNull());
    expect(within(second).queryByText(value)).toBeNull();
    expect(
      client
        .getQueryCache()
        .findAll({ queryKey: stockShareEvidenceKey(STOCK_SHARE_EVIDENCE_ID) })
        .every((query) => query.state.data === undefined),
    ).toBe(true);
  });
  it('reads a fresh prefix for a true remount and keeps not_collected visibly unknown', async () => {
    const source = service();
    source.state.share = stockShareEvidenceEmpty();
    const mounted = mountMarket();
    await screen.findByText('尚未收取独立股本依据；读取不会启动采集。');
    expect(company()).toHaveTextContent('待核验');
    mounted.unmount();
    mountMarket();
    await screen.findByText('尚未收取独立股本依据；读取不会启动采集。');
    expect(source.shareReads()).toHaveLength(2);
  });
});
