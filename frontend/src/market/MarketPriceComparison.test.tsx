import { Activity, type ComponentProps } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MarketPriceComparison } from './MarketPriceComparison';
import { MarketDisclosureProvider } from './market-disclosures';
import { publishedFixture } from './published.test-support';
import { markMarketCoverageReceived } from './market-coverage-api';
import { publishedComparisonSource, type PriceComparisonSource } from './price-comparison-source';

const mocks = vi.hoisted(() => ({ load: vi.fn() }));
vi.mock('./price-comparison-source', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./price-comparison-source')>()),
  loadPriceComparisonSource: mocks.load,
}));
vi.mock('./PriceComparisonChart', () => ({
  default: ({ result }: { result: { basis: { date: string }; dates: string[] } }) => (
    <div role="img" aria-label={`比较图 ${result.basis.date}`} data-count={result.dates.length} />
  ),
}));

const clients: QueryClient[] = [];
const source = (id: string) => {
  const fixture = publishedFixture(`TEST:${id}`);
  return publishedComparisonSource(fixture.overview, fixture.barResponse)!;
};
let primary: PriceComparisonSource, secondary: PriceComparisonSource, third: PriceComparisonSource;
type Props = ComponentProps<typeof MarketPriceComparison>;
function mount(options: Partial<Props> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const defaults: Props = {
    instrument: primary.instrument,
    mode: 'fixture',
    primary,
    instruments: [primary.instrument, secondary.instrument, third.instrument],
  };
  const tree = (overrides: Partial<Props> = {}, hidden = false) => (
    <QueryClientProvider client={client}>
      <Activity mode={hidden ? 'hidden' : 'visible'}>
        <MarketDisclosureProvider scope="fixture" instrumentId={primary.instrument.id}>
          <MarketPriceComparison {...defaults} {...options} {...overrides} />
        </MarketDisclosureProvider>
      </Activity>
    </QueryClientProvider>
  );
  const view = render(tree());
  return { ...view, client, tree };
}
function select(id = secondary.instrument.id) {
  fireEvent.change(screen.getByRole('combobox', { name: '对比品种' }), { target: { value: id } });
}
beforeEach(() => {
  primary = source('PRIMARY');
  secondary = source('SECONDARY');
  third = source('THIRD');
  mocks.load.mockReset().mockResolvedValue(secondary);
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.restoreAllMocks();
  localStorage.clear();
  sessionStorage.clear();
});

describe('same-page explicit price comparison reader', () => {
  it('makes no secondary read before explicit selection and keeps complete core values', async () => {
    mount();
    expect(mocks.load).not.toHaveBeenCalled();
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    expect(mocks.load).toHaveBeenCalledTimes(1);
    expect(mocks.load.mock.calls[0][0]).toEqual(secondary.instrument);
    expect(mocks.load.mock.calls[0][1]).toBe('fixture');
    expect(screen.getByText(/44 个共同记录日/)).toBeVisible();
    expect(screen.getAllByText('121.50')).toHaveLength(2);
    expect(screen.getByText(/不是账户NAV或投资收益/)).toBeVisible();
  });
  it('has no comparison surface with an empty or unsupported directory', () => {
    mount({ instruments: [primary.instrument] });
    expect(screen.queryByRole('region', { name: '跨品种价格比较' })).not.toBeInTheDocument();
    expect(mocks.load).not.toHaveBeenCalled();
  });
  it('waits for admitted primary data without fetching the secondary', async () => {
    const view = mount({ primary: undefined });
    select();
    expect(screen.getByText(/等待主图已核验日线/)).toBeVisible();
    expect(mocks.load).not.toHaveBeenCalled();
    view.rerender(view.tree({ primary }));
    await screen.findByRole('img', { name: /^比较图/ });
    expect(mocks.load).toHaveBeenCalledTimes(1);
  });
  it('preserves null gaps and refuses a one-point intersection without reviving a prior plot', async () => {
    secondary.bars = secondary.bars.filter((_, index) => index !== 12);
    const view = mount();
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    expect(screen.getByText(/1 个单侧无记录日保留断点/)).toBeVisible();
    view.rerender(view.tree({ primary: { ...primary, bars: primary.bars.slice(0, 1) } }));
    expect(screen.queryByRole('img', { name: /^比较图/ })).not.toBeInTheDocument();
    expect(screen.getByText(/共同记录不足两个日期/)).toBeVisible();
    expect(mocks.load).toHaveBeenCalledTimes(1);
  });
  it('hides a failed reread instead of retaining a successful old comparison', async () => {
    mount();
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    mocks.load.mockRejectedValueOnce(new Error('PRIVATE_SOURCE_FAILURE'));
    fireEvent.click(screen.getByRole('button', { name: '重新读取对比品种' }));
    await screen.findByText(/对比品种读取未通过/);
    expect(screen.queryByRole('img', { name: /^比较图/ })).not.toBeInTheDocument();
    expect(screen.queryByText('PRIVATE_SOURCE_FAILURE')).not.toBeInTheDocument();
    mocks.load.mockResolvedValueOnce(secondary);
    fireEvent.click(screen.getByRole('button', { name: '重新读取对比品种' }));
    await screen.findByRole('img', { name: /^比较图/ });
    expect(mocks.load).toHaveBeenCalledTimes(3);
  });
  it('cancels only this reader when closed, and ignores an abort-ignoring late result', async () => {
    let resolve!: (value: PriceComparisonSource) => void;
    mocks.load.mockImplementationOnce(
      () =>
        new Promise<PriceComparisonSource>((done) => {
          resolve = done;
        }),
    );
    const view = mount();
    view.client.setQueryData(['service', 'other-reader'], { untouched: true });
    select();
    await waitFor(() => expect(mocks.load).toHaveBeenCalledTimes(1));
    const signal = mocks.load.mock.calls[0][2] as AbortSignal;
    select('');
    expect(signal.aborted).toBe(true);
    await act(async () => resolve(secondary));
    expect(screen.queryByRole('img', { name: /^比较图/ })).not.toBeInTheDocument();
    expect(view.client.getQueryData(['service', 'other-reader'])).toEqual({ untouched: true });
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    expect(mocks.load).toHaveBeenCalledTimes(2);
  });
  it('switches readers without showing the old target while a new target is pending', async () => {
    mount();
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    let resolve!: (value: PriceComparisonSource) => void;
    mocks.load.mockImplementationOnce(
      () =>
        new Promise<PriceComparisonSource>((done) => {
          resolve = done;
        }),
    );
    select(third.instrument.id);
    expect(screen.queryByRole('img', { name: /^比较图/ })).not.toBeInTheDocument();
    await act(async () => resolve(third));
    await screen.findByRole('img', { name: /^比较图/ });
    const summary = document.querySelector('.pc-summary')!;
    expect(summary).toHaveTextContent(third.instrument.name);
    expect(summary).not.toHaveTextContent(secondary.instrument.name);
  });
  it.each(['primary', 'secondary'] as const)(
    'withdraws when current catalog %s capability disappears',
    async (side) => {
      const view = mount();
      select();
      await screen.findByRole('img', { name: /^比较图/ });
      const target = side === 'primary' ? primary : secondary;
      const revoked = {
        ...target.instrument,
        capabilities: {
          daily_bars: {
            status: 'disabled' as const,
            reason_code: 'WITHDRAWN',
            reason: 'Withdrawn',
          },
        },
      };
      view.rerender(
        view.tree({
          instruments: [
            side === 'primary' ? revoked : primary.instrument,
            side === 'secondary' ? revoked : secondary.instrument,
            third.instrument,
          ],
        }),
      );
      expect(screen.queryByRole('img', { name: /^比较图/ })).not.toBeInTheDocument();
      expect(mocks.load).toHaveBeenCalledTimes(1);
    },
  );
  it('keeps original coverage deadlines through Activity and never fabricates a combined check time', async () => {
    const sourceTime = Date.parse(primary.coverage.checked_at);
    vi.spyOn(Date, 'now').mockReturnValue(sourceTime + 1000);
    markMarketCoverageReceived(primary.coverage);
    markMarketCoverageReceived(secondary.coverage);
    const view = mount();
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    expect(screen.queryByText(/至少一侧覆盖核验已到期/)).not.toBeInTheDocument();
    view.rerender(view.tree({}, true));
    const clock = performance.now();
    vi.spyOn(performance, 'now').mockReturnValue(clock + 61_000);
    view.rerender(view.tree());
    expect(screen.getByText(/至少一侧覆盖核验已到期/)).toBeVisible();
    expect(screen.getByRole('combobox', { name: '对比品种' })).toHaveValue(secondary.instrument.id);
    expect(mocks.load).toHaveBeenCalledTimes(1);
  });
  it('keeps the actual plot mounted but hidden through a normal stale Activity reread', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(Date.now());
    const view = mount();
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    const plot = screen.getByRole('img', { name: /^比较图/ });
    view.rerender(view.tree({}, true));
    clock.mockReturnValue(clock() + 31_000);
    let resolve!: (value: PriceComparisonSource) => void;
    mocks.load.mockImplementationOnce(
      () =>
        new Promise<PriceComparisonSource>((done) => {
          resolve = done;
        }),
    );
    view.rerender(view.tree());
    await waitFor(() => expect(mocks.load).toHaveBeenCalledTimes(2));
    expect(plot).toBeInTheDocument();
    expect(plot).not.toBeVisible();
    expect(document.querySelector('.pc-content [role="img"]')).toBe(plot);
    await act(async () =>
      resolve({ ...secondary, bars: secondary.bars.map((bar) => ({ ...bar })) }),
    );
    await waitFor(() => expect(plot).toBeVisible());
    expect(screen.getByRole('img', { name: /^比较图/ })).toBe(plot);
  });
  it('hides and preserves the plot while its primary is being checked, then removes it on withdrawal', async () => {
    const view = mount();
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    const plot = screen.getByRole('img', { name: /^比较图/ });
    view.rerender(view.tree({ primaryChecking: true }));
    expect(plot).toBeInTheDocument();
    expect(plot).not.toBeVisible();
    expect(screen.getByRole('button', { name: '重新读取对比品种' })).toBeDisabled();
    view.rerender(view.tree({ primaryChecking: false }));
    expect(screen.getByRole('img', { name: /^比较图/ })).toBe(plot);
    expect(mocks.load).toHaveBeenCalledTimes(1);
    view.rerender(view.tree({ primary: undefined }));
    expect(plot).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重新读取对比品种' })).toBeDisabled();
  });
  it.each([
    [1e18, '1.00e+20'],
    [1e-20, '1.00e-18'],
  ] as const)(
    'keeps a finite extreme index %s bounded and nonzero in the core summary',
    async (close, expected) => {
      const first = primary.bars[0].date,
        second = primary.bars[1].date;
      mount({
        primary: {
          ...primary,
          bars: [
            { date: first, close: 1 },
            { date: second, close },
          ],
        },
      });
      select();
      await screen.findByRole('img', { name: /^比较图/ });
      expect(document.querySelector('.pc-left strong')).toHaveTextContent(expected);
      expect(document.querySelector('.pc-left strong')).toHaveAttribute(
        'title',
        String(close * 100),
      );
    },
  );
  it('stores only the passive evidence boolean, never target selection or facts', async () => {
    const view = mount();
    select();
    await screen.findByRole('img', { name: /^比较图/ });
    const summary = screen.getByText('展开双方范围、来源与比较口径');
    const details = summary.closest('details')!;
    // jsdom has no native summary activation: set the native property then deliver toggle.
    details.open = true;
    fireEvent(details, new Event('toggle'));
    await waitFor(() =>
      expect(
        JSON.parse(sessionStorage.getItem('laicai.market-disclosures.v1')!).items[
          'fixture:TEST:PRIMARY'
        ]['chart.price-comparison-evidence'],
      ).toBe(true),
    );
    const saved = sessionStorage.getItem('laicai.market-disclosures.v1')!;
    expect(saved).not.toContain(secondary.instrument.id);
    expect(saved).not.toContain(primary.identity);
    expect(within(details).getAllByText('已保存快照')).toHaveLength(2);
    view.unmount();
  });
});
