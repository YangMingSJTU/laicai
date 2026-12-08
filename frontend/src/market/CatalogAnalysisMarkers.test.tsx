import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CatalogWatchlist } from './CatalogWatchlist';
import { analysisForInstrument } from './catalog-analysis-identity';
import { analysisMarkersFixture, analysisMarkersResponse } from './analysis-markers.test-support';
import { marketSummariesFixture, marketSummariesResponse } from './market-summaries.test-support';
import {
  categoryFixture,
  createTestService,
  jsonResponse,
  TEST_INSTRUMENT,
} from './api.test-support';
import type { Instrument } from './api';

const clients: QueryClient[] = [];
afterEach(() => {
  clients.splice(0).forEach((client) => client.clear());
  vi.unstubAllGlobals();
});

function setup({ status = 200, renamed = false } = {}) {
  let markerStatus = status;
  let quoteStatus = 200;
  const fixture = () => analysisMarkersFixture(new Date().toISOString());
  const instruments: Instrument[] = fixture().items.map((item) => ({
    ...TEST_INSTRUMENT,
    ...item.instrument,
  }));
  const service = createTestService();
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname === '/api/v1/market-analysis-markers') {
      if (markerStatus === 422)
        return analysisMarkersResponse(
          { detail: { code: 'MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED' } },
          422,
        );
      const markers = fixture();
      if (renamed) markers.items[0].instrument.name = '另一个目录身份';
      return analysisMarkersResponse(markers, markerStatus);
    }
    if (url.pathname === '/api/v1/market-summaries') {
      const quotes = marketSummariesFixture(new Date().toISOString());
      quotes.items.forEach((item, index) => {
        item.instrument = { ...fixture().items[index].instrument };
      });
      return marketSummariesResponse(quotes, quoteStatus);
    }
    if (url.pathname === '/api/v1/market-categories')
      return jsonResponse(categoryFixture(instruments.map((item) => item.id)));
    if (url.pathname === '/api/v1/instruments') {
      const query = url.searchParams.get('q') ?? '';
      return jsonResponse({
        catalog_source: 'registered_catalog',
        items: instruments.filter((item) => `${item.id} ${item.name}`.includes(query)),
      });
    }
    if (url.pathname === '/api/v1/watchlist') {
      if (init?.method === 'PUT') await service.fetch(input, init);
      return jsonResponse({
        items: service.isSaved()
          ? [{ instrument: instruments[0], added_at: '2026-10-20T10:00:00Z' }]
          : [],
        total: service.isSaved() ? 1 : 0,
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
    client,
    instruments,
    fetcher,
    reads: () =>
      fetcher.mock.calls.filter(([input]) => String(input) === '/api/v1/market-analysis-markers')
        .length,
    setStatus: (next: number) => {
      markerStatus = next;
    },
    setQuoteStatus: (next: number) => {
      quoteStatus = next;
    },
  };
}
const row = (instrument: Instrument) =>
  screen.getByRole('button', { name: `查看 ${instrument.name} ${instrument.id}` });
async function expand() {
  fireEvent.click(await screen.findByRole('button', { name: '展开品种与自选' }));
}
async function reread() {
  fireEvent.click(screen.getByRole('button', { name: '核对分析标记' }));
  await waitFor(() => expect(screen.getByRole('button', { name: '核对分析标记' })).toBeEnabled());
}

describe('independent same-page registered release and fixed MA markers', () => {
  it('reads one shared batch on expansion and shows original insufficient backfill beside prices', async () => {
    const source = setup();
    await screen.findByRole('button', { name: '展开品种与自选' });
    expect(source.reads()).toBe(0);
    await expand();
    await within(row(source.instruments[0])).findByText('注册发布 2');
    expect(within(row(source.instruments[0])).getByText(/回补 \/ 样本不足/)).toBeVisible();
    expect(within(row(source.instruments[0])).getByText('2026-10-19')).toBeVisible();
    expect(within(row(source.instruments[1])).getByText('注册发布 0')).toBeVisible();
    expect(within(row(source.instruments[1])).getByText('固定 MA 不适用')).toBeVisible();
    await within(row(source.instruments[0])).findByText('4.26');
    expect(source.reads()).toBe(1);
    fireEvent.change(screen.getByLabelText('搜索代码或名称'), { target: { value: '510300' } });
    await waitFor(() =>
      expect(
        screen.queryByRole('button', {
          name: `查看 ${source.instruments[1].name} ${source.instruments[1].id}`,
        }),
      ).toBeNull(),
    );
    fireEvent.change(screen.getByLabelText('搜索代码或名称'), { target: { value: '' } });
    await within(row(source.instruments[1])).findByText('注册发布 0');
    fireEvent.click(screen.getByRole('button', { name: '收起品种与自选' }));
    await expand();
    await within(row(source.instruments[0])).findByText('注册发布 2');
    expect(source.reads()).toBe(1);
  });
  it('expands exact original dates, anchors and count semantics without another page or request', async () => {
    const source = setup();
    await expand();
    await within(row(source.instruments[0])).findByText('注册发布 2');
    fireEvent.click(screen.getByText('分析标记口径与依据'));
    const details = screen.getByText('分析标记口径与依据').closest('details')!;
    expect(details).toHaveAttribute('open');
    expect(within(details).getByText(/同一草稿的v1、v2分别计数/)).toBeVisible();
    expect(within(details).getByText(/固定MA不计入发布数量/)).toBeVisible();
    const evidence = within(details).getByRole('region', {
      name: `${source.instruments[0].name} 分析标记依据`,
    });
    const observation = analysisMarkersFixture().items[0].fixed_ma.observation!;
    expect(within(evidence).getByText(observation.id)).toBeVisible();
    expect(within(evidence).getByText(observation.snapshot_id)).toBeVisible();
    expect(within(evidence).getByText(observation.input_hash)).toBeVisible();
    expect(within(evidence).getByText(/INSUFFICIENT_SAMPLES/)).toBeVisible();
    expect(source.reads()).toBe(1);
  });
  it('leaves valid quotes, selection and a submitted star write usable after an initial marker failure', async () => {
    const source = setup({ status: 503 });
    await expand();
    await within(row(source.instruments[0])).findByText('4.26');
    expect(screen.getByText('分析标记暂不可用，不影响报价和自选。')).toBeVisible();
    expect(screen.queryByText('注册发布 0')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: `加入自选 ${source.instruments[0].name}` }));
    await screen.findByRole('button', { name: `移出自选 ${source.instruments[0].name}` });
    expect(source.fetcher.mock.calls.filter(([, init]) => init?.method === 'PUT')).toHaveLength(1);
    expect(row(source.instruments[0])).toBeEnabled();
  });
  it('keeps only explicitly unconfirmed marker snapshots after 503 while quotes remain current', async () => {
    const source = setup();
    await expand();
    await within(row(source.instruments[0])).findByText('注册发布 2');
    source.setStatus(503);
    await reread();
    expect(within(row(source.instruments[0])).getByText('注册发布 2')).toBeVisible();
    expect(within(row(source.instruments[0])).getByText('原记录 · 当前未核对')).toBeVisible();
    expect(
      within(row(source.instruments[0])).getByLabelText('注册发布与固定MA摘要'),
    ).toHaveAttribute('data-current', 'false');
    expect(within(row(source.instruments[0])).getByLabelText('盘后报价摘要')).toHaveAttribute(
      'data-state',
      'latest_completed',
    );
  });
  it('withdraws markers alone on 403, never reviving them through a later 503', async () => {
    const source = setup();
    await expand();
    await within(row(source.instruments[0])).findByText('注册发布 2');
    source.setStatus(403);
    await reread();
    expect(screen.queryByText('注册发布 2')).toBeNull();
    expect(screen.queryByText('注册发布 0')).toBeNull();
    expect(screen.queryByText('分析标记口径与依据')).toBeNull();
    expect(within(row(source.instruments[0])).getByText('4.26')).toBeVisible();
    source.setStatus(503);
    await reread();
    expect(screen.queryByText('注册发布 2')).toBeNull();
    expect(source.reads()).toBe(3);
  });
  it('does not withdraw a valid count when only the independent quote read loses permission', async () => {
    const source = setup();
    await expand();
    await within(row(source.instruments[0])).findByText('注册发布 2');
    source.setQuoteStatus(403);
    fireEvent.click(screen.getByRole('button', { name: '重新读取报价' }));
    await screen.findByText('报价暂不可用，目录与自选仍可使用。');
    expect(within(row(source.instruments[0])).getByText('注册发布 2')).toBeVisible();
    expect(
      within(row(source.instruments[0])).getByLabelText('注册发布与固定MA摘要'),
    ).toHaveAttribute('data-current', 'true');
    expect(source.reads()).toBe(1);
  });
  it('does not attach counts or MA records to a changed directory name', async () => {
    const source = setup({ renamed: true });
    await expand();
    await within(row(source.instruments[1])).findByText('注册发布 0');
    expect(within(row(source.instruments[0])).queryByText('注册发布 2')).toBeNull();
    expect(within(row(source.instruments[0])).getByText('4.26')).toBeVisible();
  });
  it('reports an exceeded candidate cap without showing a truncated total or invented zeros', async () => {
    const source = setup({ status: 422 });
    await expand();
    await within(row(source.instruments[0])).findByText('4.26');
    expect(
      await screen.findByText('登记候选超过200，未返回截断数量；归档候选也占容量。'),
    ).toBeVisible();
    expect(screen.queryByText('注册发布 0')).toBeNull();
    expect(row(source.instruments[0])).toBeEnabled();
  });
  it('matches every directory identity field, not an instrument code alone', () => {
    const snapshot = analysisMarkersFixture();
    const identity = { ...TEST_INSTRUMENT, ...snapshot.items[0].instrument };
    expect(analysisForInstrument(snapshot, identity)).toBe(snapshot.items[0]);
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
        analysisForInstrument(snapshot, { ...identity, [field]: 'changed' } as Instrument),
      ).toBeUndefined();
  });
});
