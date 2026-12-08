import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { summaryForInstrument } from './catalog-summary-identity';
import {
  categoryFixture,
  createTestService,
  jsonResponse,
  TEST_INSTRUMENT,
} from './api.test-support';
import { marketSummariesFixture, marketSummariesResponse } from './market-summaries.test-support';
import type { Instrument } from './api';

const clients: QueryClient[] = [];
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});

function setup({ status = 200, saved = false, renamed = false } = {}) {
  const fixture = () => marketSummariesFixture(new Date().toISOString());
  const instruments: Instrument[] = fixture().items.map((item) => ({
    ...TEST_INSTRUMENT,
    ...item.instrument,
  }));
  let summaryStatus = status;
  const service = createTestService(saved);
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname === '/api/v1/market-summaries') {
      const value = fixture();
      if (renamed) value.items[0].instrument.name = '另一次身份名称';
      return marketSummariesResponse(value, summaryStatus);
    }
    if (url.pathname === '/api/v1/market-categories')
      return jsonResponse(categoryFixture(instruments.map((item) => item.id)));
    if (url.pathname === '/api/v1/watchlist')
      return jsonResponse({
        items: service.isSaved()
          ? [{ instrument: instruments[0], added_at: '2026-10-20T10:00:00Z' }]
          : [],
        total: service.isSaved() ? 1 : 0,
      });
    if (url.pathname === '/api/v1/instruments') {
      const query = url.searchParams.get('q') ?? '';
      return jsonResponse({
        items: instruments.filter((item) => `${item.id} ${item.name}`.includes(query)),
        catalog_source: 'registered_catalog',
      });
    }
    return service.fetch(input, init);
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <CatalogWatchlist onStrategy={vi.fn()} />
    </QueryClientProvider>,
  );
  return {
    fetcher,
    instruments,
    summaryReads: () =>
      fetcher.mock.calls.filter(([input]) => String(input) === '/api/v1/market-summaries').length,
    setSummaryStatus: (next: number) => {
      summaryStatus = next;
    },
  };
}
async function expand() {
  fireEvent.click(await screen.findByRole('button', { name: '展开品种与自选' }));
}
const row = (item: Instrument) =>
  screen.getByRole('button', { name: `查看 ${item.name} ${item.id}` });

describe('same-page directory quote summaries', () => {
  it('reads one batch only after expansion and keeps prices separate from selected details', async () => {
    const source = setup();
    await screen.findByRole('button', { name: '展开品种与自选' });
    expect(source.summaryReads()).toBe(0);
    expect(screen.queryByText('4.26')).toBeNull();
    await expand();
    await within(row(source.instruments[0])).findByText('4.26');
    expect(within(row(source.instruments[0])).getByText('+0.24%')).toBeVisible();
    expect(within(row(source.instruments[0])).getByText('CNY / 份')).toBeVisible();
    expect(within(row(source.instruments[0])).getByText('2026-10-20')).toBeVisible();
    expect(within(row(source.instruments[1])).getByText('1,330.00')).toBeVisible();
    expect(within(row(source.instruments[1])).getByText('CNY / 股')).toBeVisible();
    expect(within(row(source.instruments[1])).getByText('历史快照')).toBeVisible();
    expect(source.summaryReads()).toBe(1);
    expect(within(screen.getByRole('region', { name: '当前品种' })).queryByText('4.26')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '收起品种与自选' }));
    await expand();
    await within(row(source.instruments[0])).findByText('4.26');
    expect(source.summaryReads()).toBe(1);
  });
  it('expands exact comparison bases, missing times and full anchors on this page', async () => {
    const source = setup();
    await expand();
    await within(row(source.instruments[0])).findByText('4.26');
    const toggle = screen.getByText('报价口径与来源');
    fireEvent.click(toggle);
    const details = toggle.closest('details')!;
    expect(details).toHaveAttribute('open');
    expect(within(details).getByText(/同快照前一完成收盘/)).toBeVisible();
    expect(within(details).getByText(/来源昨收/)).toBeVisible();
    expect(within(details).getByText('来源未提供基准日期，不按前一行推定')).toBeVisible();
    expect(within(details).getByText('未单列该行完成时点，不以整批完成替代')).toBeVisible();
    expect(within(details).getByText('f'.repeat(64))).toBeVisible();
    expect(within(details).getByText('a'.repeat(64))).toBeVisible();
    expect(source.summaryReads()).toBe(1);
  });
  it('leaves discovery and submitted star writes usable after an initial quote failure', async () => {
    const source = setup({ status: 503 });
    await expand();
    await screen.findByText('报价暂不可用，目录与自选仍可使用。');
    expect(row(source.instruments[0])).toBeEnabled();
    expect(screen.queryByText('4.26')).toBeNull();
    expect(screen.queryByText('0.00%')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: `加入自选 ${source.instruments[0].name}` }));
    await screen.findByRole('button', { name: `移出自选 ${source.instruments[0].name}` });
    expect(source.fetcher.mock.calls.filter(([, init]) => init?.method === 'PUT')).toHaveLength(1);
    expect(source.summaryReads()).toBe(1);
  });
  it('marks retained prices unconfirmed after 503 rather than claiming the old check is current', async () => {
    const source = setup();
    await expand();
    await within(row(source.instruments[0])).findByText('4.26');
    source.setSummaryStatus(503);
    fireEvent.click(screen.getByRole('button', { name: '重新读取报价' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '重新读取报价' })).toBeEnabled());
    expect(within(row(source.instruments[0])).getByText('4.26')).toBeVisible();
    expect(within(row(source.instruments[0])).getByText('原快照 · 当前未核对')).toBeVisible();
    expect(within(row(source.instruments[0])).getByLabelText('盘后报价摘要')).toHaveAttribute(
      'data-state',
      'unconfirmed',
    );
    expect(screen.queryByText('已完成日线')).toBeNull();
  });
  it('withdraws both cached row prices on 403 and cannot resurrect them through a later 503', async () => {
    const source = setup();
    await expand();
    await within(row(source.instruments[0])).findByText('4.26');
    source.setSummaryStatus(403);
    fireEvent.click(screen.getByRole('button', { name: '重新读取报价' }));
    await screen.findByText('报价暂不可用，目录与自选仍可使用。');
    expect(screen.queryByText('4.26')).toBeNull();
    expect(screen.queryByText('1,330.00')).toBeNull();
    source.setSummaryStatus(503);
    fireEvent.click(screen.getByRole('button', { name: '重新读取报价' }));
    await waitFor(() => expect(source.summaryReads()).toBe(3));
    expect(screen.queryByText('4.26')).toBeNull();
    expect(row(source.instruments[0])).toBeEnabled();
  });
  it('does not pair a valid old quote with a changed name in the current directory', async () => {
    const source = setup({ renamed: true });
    await expand();
    await within(row(source.instruments[1])).findByText('1,330.00');
    expect(within(row(source.instruments[0])).queryByText('4.26')).toBeNull();
    expect(within(row(source.instruments[0])).getByText('报价待核对')).toBeVisible();
  });
  it('shares the same batch while searching or switching the watchlist filter', async () => {
    const source = setup({ saved: true });
    await expand();
    await within(row(source.instruments[0])).findByText('4.26');
    fireEvent.change(screen.getByLabelText('搜索代码或名称'), { target: { value: '510300' } });
    await waitFor(() =>
      expect(
        screen.queryByRole('button', {
          name: `查看 ${source.instruments[1].name} ${source.instruments[1].id}`,
        }),
      ).toBeNull(),
    );
    fireEvent.click(screen.getByRole('button', { name: /^我的自选/ }));
    // Wait for the deferred scope/search result, not an already-true read count.
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: `移出自选 ${source.instruments[0].name}` }),
      ).toBeEnabled(),
    );
    expect(source.summaryReads()).toBe(1);
  });
  it('matches all seven directory identity fields, never just an instrument code', () => {
    const snapshot = marketSummariesFixture();
    const identity = { ...TEST_INSTRUMENT, ...snapshot.items[0].instrument };
    expect(summaryForInstrument(snapshot, identity)).toBe(snapshot.items[0]);
    for (const field of [
      'id',
      'symbol',
      'venue',
      'name',
      'asset_type',
      'currency',
      'timezone',
    ] as const)
      expect(
        summaryForInstrument(snapshot, { ...identity, [field]: 'changed' } as Instrument),
      ).toBeUndefined();
  });
});
