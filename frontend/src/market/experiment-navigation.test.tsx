import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { AccountScope } from '../execution/accounts-api';
import { CatalogWatchlist } from './CatalogWatchlist';
import { createCategoryTestService } from './category.test-support';
import { MARKET_BROWSER_KEY } from './browser-preferences';
import {
  parseMarketExperimentLocation,
  useMarketExperimentSelection,
  type MarketExperimentSelection,
} from './experiment-selection';

// This suite tests the real catalog/location integration, not report rendering.
vi.mock('./MarketExperimentSummary', () => ({
  MarketExperimentSummary: ({
    instrumentId,
    scope,
  }: {
    instrumentId: string;
    scope: AccountScope;
  }) => {
    const { selection, selectionInvalid } = useMarketExperimentSelection(scope, instrumentId);
    return (
      <section aria-label="实验位置接线">
        <p>{selectionInvalid ? 'invalid selection' : (selection?.accountId ?? 'no selection')}</p>
        <p>{instrumentId}</p>
      </section>
    );
  },
}));
vi.mock('./PriceChart', () => ({ default: () => <div aria-label="合成行情曲线" /> }));

const selection: MarketExperimentSelection = {
  scope: 'fixture',
  instrumentId: 'TEST:GOLD',
  accountId: '11111111-1111-4111-8111-111111111111',
  releaseId: '22222222-2222-4222-8222-222222222222',
  includeArchived: false,
};
function target(value = selection) {
  return `?${new URLSearchParams({
    page: 'market',
    market_experiment_scope: value.scope,
    market_experiment_instrument: value.instrumentId,
    market_experiment_account: value.accountId,
    market_experiment_release: value.releaseId,
    market_experiment_archived: 'false',
  })}`;
}
function location(search: string) {
  window.history.replaceState(null, '', `/${search}`);
  window.dispatchEvent(new PopStateEvent('popstate'));
}
function mount() {
  const service = createCategoryTestService();
  vi.stubGlobal('fetch', vi.fn(service.fetch));
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <CatalogWatchlist onStrategy={vi.fn()} />
    </QueryClientProvider>,
  );
}

describe('experiment route and real catalog selection integration', () => {
  it('restores the URL instrument and its experiment over a different saved category on refresh', async () => {
    localStorage.setItem(
      MARKET_BROWSER_KEY,
      JSON.stringify({
        version: 1,
        categoryId: 'hk',
        categories: {
          hk: { instrumentId: 'XHKG:SAME', query: '', scope: 'all', watchlistCategory: 'current' },
        },
      }),
    );
    location(target());
    mount();
    expect(await screen.findByRole('heading', { name: '合成黄金 ETF' })).toBeVisible();
    expect(await screen.findByRole('region', { name: '实验位置接线' })).toHaveTextContent(
      selection.accountId,
    );
    expect(screen.queryByText(/原分类已不可用/)).not.toBeInTheDocument();
  });
  it('explicit market switching withdraws the previous experiment and Back restores both exact references', async () => {
    location(target());
    mount();
    await screen.findByRole('heading', { name: '合成黄金 ETF' });
    const first = window.location.search;
    fireEvent.click(screen.getByRole('button', { name: '展开品种与自选' }));
    fireEvent.click(screen.getByRole('button', { name: '查看 合成同码 · 上海 XSHG:SAME' }));
    expect(await screen.findByRole('heading', { name: '合成同码 · 上海' })).toBeVisible();
    expect(await screen.findByRole('region', { name: '实验位置接线' })).toHaveTextContent(
      'no selection',
    );
    expect(parseMarketExperimentLocation(window.location.search)).toEqual({
      kind: 'instrument',
      scope: 'real',
      instrumentId: 'XSHG:SAME',
    });
    act(() => location(first));
    expect(await screen.findByRole('heading', { name: '合成黄金 ETF' })).toBeVisible();
    expect(await screen.findByRole('region', { name: '实验位置接线' })).toHaveTextContent(
      selection.accountId,
    );
  });
  it('switching to an empty market removes the foreign experiment URL instead of restoring it', async () => {
    location(target());
    mount();
    await screen.findByRole('heading', { name: '合成黄金 ETF' });
    fireEvent.click(
      within(screen.getByRole('navigation', { name: '市场分类' })).getByRole('button', {
        name: /^美股/,
      }),
    );
    expect(await screen.findByRole('heading', { name: '该市场尚未接入行情' })).toBeVisible();
    expect(screen.queryByRole('region', { name: '实验位置接线' })).not.toBeInTheDocument();
    expect(parseMarketExperimentLocation(window.location.search)).toEqual({ kind: 'none' });
  });
  it('does not silently substitute another instrument when the requested experiment market is unavailable', async () => {
    location(target({ ...selection, instrumentId: 'TEST:REMOVED' }));
    mount();
    expect(await screen.findByRole('heading', { name: '所选实验品种当前不可浏览' })).toBeVisible();
    expect(screen.queryByRole('region', { name: '当前品种' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: '实验位置接线' })).not.toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get('market_experiment_account')).toBe(
      selection.accountId,
    );
    fireEvent.click(screen.getByRole('button', { name: '查看 合成黄金 ETF TEST:GOLD' }));
    expect(await screen.findByRole('heading', { name: '合成黄金 ETF' })).toBeVisible();
    expect(await screen.findByRole('region', { name: '实验位置接线' })).toHaveTextContent(
      'no selection',
    );
  });
});
