import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StockDailyChart } from './StockDailyChart';
import { STOCK_DAILY_ID, stockDailyKey } from './stock-daily-api';
import { stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { useStockDaily } from './use-stock-daily';

// Only canvas rendering is replaced: the chart, preferences, daily query,
// public decoder, failure withdrawal and details controls remain production code.
vi.mock('./PriceChart', () => ({
  default: ({ bars }: { bars: { date: string; close: number }[] }) => (
    <div role="img" aria-label="偏好验收收盘价图" data-bars={JSON.stringify(bars)} />
  ),
}));

const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

function mount() {
  const state = { status: 200, body: stockDailyFixture() as unknown };
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    if (!String(input).endsWith('/instruments/XSHG%3A600519/stock-daily'))
      throw new Error('UNEXPECTED_PREFERENCE_TEST_REQUEST');
    return stockDailyResponse(state.body, state.status);
  });
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  function DailyView({ disabled = false }: { disabled?: boolean }) {
    const reading = useStockDaily(STOCK_DAILY_ID, disabled);
    return <StockDailyChart reading={reading} disabled={disabled} />;
  }
  const tree = (disabled = false) => (
    <QueryClientProvider client={client}>
      <DailyView disabled={disabled} />
    </QueryClientProvider>
  );
  let view = render(tree());
  return {
    state,
    fetcher,
    client,
    remount: () => {
      view.unmount();
      view = render(tree());
    },
    disable: () => view.rerender(tree(true)),
  };
}
const chart = () => screen.getByRole('region', { name: '股票日线走势' });
const range = (name: string) => within(chart()).getByRole('button', { name });
const rowsSummary = () => within(chart()).getByText('展开原始日线与昨收口径', { exact: true });
const rows = () => chart().querySelector<HTMLOListElement>('.stock-daily-rows');

describe('real stock daily browsing preferences', () => {
  it('restores the chosen range and open raw rows after the stock chart unmounts', async () => {
    const view = mount();
    await screen.findByRole('img', { name: '偏好验收收盘价图' });
    expect(range('3 月')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(range('1 年'));
    fireEvent.click(rowsSummary());
    await waitFor(() => expect(rows()).toBeInTheDocument());
    expect(within(rows()!).getByText('1400 / 1410 / 1390 / 1405 元 / 股')).toBeVisible();

    view.remount();

    await screen.findByRole('img', { name: '偏好验收收盘价图' });
    expect(range('1 年')).toHaveAttribute('aria-pressed', 'true');
    await waitFor(() => expect(rowsSummary().closest('details')).toHaveAttribute('open'));
    expect(rows()).toBeInTheDocument();
    expect(view.fetcher).toHaveBeenCalledTimes(1);
  });

  it('really closes the details and remembers the closed state on remount', async () => {
    const view = mount();
    await screen.findByRole('img', { name: '偏好验收收盘价图' });
    fireEvent.click(rowsSummary());
    await waitFor(() => expect(rows()).toBeInTheDocument());
    fireEvent.click(rowsSummary());
    await waitFor(() => expect(rowsSummary().closest('details')).not.toHaveAttribute('open'));
    expect(rows()).not.toBeInTheDocument();
    fireEvent.click(range('6 月'));

    view.remount();

    await screen.findByRole('img', { name: '偏好验收收盘价图' });
    expect(range('6 月')).toHaveAttribute('aria-pressed', 'true');
    expect(rowsSummary().closest('details')).not.toHaveAttribute('open');
    expect(rows()).not.toBeInTheDocument();
  });

  it('keeps controls usable for the current mount if browser storage is denied', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('SYNTHETIC_STORAGE_DENIED', 'SecurityError');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('SYNTHETIC_STORAGE_DENIED', 'SecurityError');
    });
    mount();
    await screen.findByRole('img', { name: '偏好验收收盘价图' });
    fireEvent.click(range('1 月'));
    expect(range('1 月')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(rowsSummary());
    await waitFor(() => expect(rows()).toBeInTheDocument());
    fireEvent.click(rowsSummary());
    await waitFor(() => expect(rows()).not.toBeInTheDocument());
    expect(document.body).not.toHaveTextContent('SYNTHETIC_STORAGE_DENIED');
  });

  it.each(['403', 'disabled'] as const)(
    'never revives saved rows or prices after daily access is %s',
    async (failure) => {
      const view = mount();
      await screen.findByRole('img', { name: '偏好验收收盘价图' });
      fireEvent.click(range('1 年'));
      fireEvent.click(rowsSummary());
      await waitFor(() => expect(rows()).toBeInTheDocument());
      if (failure === '403') {
        view.state.status = 403;
        await act(async () => {
          await view.client.refetchQueries({ queryKey: stockDailyKey(STOCK_DAILY_ID) });
        });
        await screen.findByRole('heading', { name: '股票日线读取失败' });
      } else {
        view.disable();
        await screen.findByRole('heading', { name: '股票日线展示尚未开放' });
      }
      expect(screen.queryByRole('img', { name: '偏好验收收盘价图' })).not.toBeInTheDocument();
      expect(rows()).not.toBeInTheDocument();
      expect(chart().querySelector('.stock-daily-tools')).not.toBeInTheDocument();
      expect(view.client.getQueryData(stockDailyKey(STOCK_DAILY_ID))).toBeUndefined();
    },
  );
});
