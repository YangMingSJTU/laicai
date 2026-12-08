import { Activity } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { accountFixture } from '../execution/accounts.test-support';
import { comparisonReport, comparisonSummary } from '../execution/comparison.test-support';
import type { ComparisonReport } from '../execution/comparison-api';
import { MarketExperimentSummary } from './MarketExperimentSummary';
import { MarketDisclosureProvider } from './market-disclosures';
import { MarketQueryIntentProvider } from './market-query-intents';
import {
  MARKET_EXPERIMENT_STORAGE_KEY,
  type MarketExperimentSelection,
} from './experiment-selection';
import type {
  MarketExperimentChoice,
  MarketExperimentDirectory,
  MarketExperimentReports,
  MarketExperimentSummary as Summary,
  MarketExperimentSummaryOptions,
} from './market-experiment-api';
import { MarketExperimentApiError } from './market-experiment-api';
import {
  MARKET_QUERY_READING_FOCUS_EVENT,
  type MarketQueryReadingFocus,
} from './market-query-reading-focus';

const api = vi.hoisted(() => ({ directory: vi.fn(), summary: vi.fn(), reports: vi.fn() }));
vi.mock('./market-experiment-api', async (original) => ({
  ...(await original<typeof import('./market-experiment-api')>()),
  getMarketExperimentDirectory: api.directory,
  getMarketExperimentSummary: api.summary,
  getMarketExperimentReports: api.reports,
}));
vi.mock('../execution/ComparisonChart', () => ({ default: () => <div>固定图</div> }));

const ID = 'TEST:ACCOUNT';
const ACCOUNT = '10000000-0000-4000-8000-000000000001';
const SECOND = '10000000-0000-4000-8000-000000000002';
const RELEASE = '20000000-0000-4000-8000-000000000001';
const selection: MarketExperimentSelection = {
  scope: 'fixture',
  instrumentId: ID,
  accountId: ACCOUNT,
  releaseId: RELEASE,
  includeArchived: false,
};
const listeners: (() => void)[] = [];
function eventLog() {
  const events: MarketQueryReadingFocus[] = [];
  const listen = (event: Event) =>
    events.push((event as CustomEvent<MarketQueryReadingFocus>).detail);
  window.addEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listen);
  listeners.push(() => window.removeEventListener(MARKET_QUERY_READING_FOCUS_EVENT, listen));
  return events;
}
afterEach(() => listeners.splice(0).forEach((remove) => remove()));
function choice(id = ACCOUNT): MarketExperimentChoice {
  const account = accountFixture(id);
  return {
    account_id: id,
    name: id === SECOND ? '首屏账户' : '后页账户',
    instrument_id: ID,
    scope: 'fixture',
    currency: 'CNY',
    created_at: account.created_at,
    archived: false,
    release_archived: false,
    release: { ...account.strategy_release, id: RELEASE, version: 3 },
  };
}
function directory(next = false, second = false): MarketExperimentDirectory {
  return {
    contract: 'market-experiment-directory/v1',
    scope: 'fixture',
    instrument_id: ID,
    include_archived: false,
    checked_at: '2026-10-19T00:00:00Z',
    simulation_enabled: false,
    items: [choice(second ? ACCOUNT : SECOND)],
    total_count: next || second ? 2 : 1,
    context: 'fixed-directory',
    next_cursor: next ? 'directory-next' : null,
  };
}
function summary(options: MarketExperimentSummaryOptions = selection): Summary {
  const account = accountFixture(options.accountId);
  const report = comparisonReport(account, { reportId: options.reportId });
  return {
    contract: 'market-experiment-summary/v1',
    scope: 'fixture',
    instrument_id: ID,
    checked_at: '2026-10-19T00:00:00Z',
    account: {
      ...choice(options.accountId),
      initial_cash: account.initial_cash,
      binding_hash: account.binding_hash,
      revision: 3,
      state_hash: account.state_hash,
    },
    pair_id: report.pair_id,
    current_status: 'ready',
    current_report_id: report.report_id,
    report_selection: options.reportId ? 'fixed' : 'current',
    report,
    max_drawdown: {
      basis: 'selected_report_points',
      strategy: '0.025',
      benchmark: '0.03',
      reasons: [],
    },
    missing_reason: null,
  };
}
function reports(
  items = [comparisonReport()],
  next = false,
  total = next ? 2 : items.length,
): MarketExperimentReports {
  return {
    contract: 'market-experiment-reports/v1',
    scope: 'fixture',
    instrument_id: ID,
    account_id: ACCOUNT,
    release_id: RELEASE,
    pair_id: '1'.repeat(64),
    checked_at: '2026-10-19T00:00:00Z',
    items,
    total_count: total,
    context: 'fixed-reports',
    next_cursor: next ? 'reports-next' : null,
  };
}
function content(client: QueryClient, visible = true) {
  return (
    <QueryClientProvider client={client}>
      <Activity mode={visible ? 'visible' : 'hidden'}>
        <MarketDisclosureProvider scope="fixture" instrumentId={ID}>
          <MarketQueryIntentProvider scope="fixture" instrumentId={ID}>
            <MarketExperimentSummary scope="fixture" instrumentId={ID} onStrategy={vi.fn()} />
          </MarketQueryIntentProvider>
        </MarketDisclosureProvider>
      </Activity>
    </QueryClientProvider>
  );
}
function mount(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  const view = render(content(client));
  return {
    ...view,
    client,
    visible: (visible: boolean) => view.rerender(content(client, visible)),
  };
}
function saveSelection() {
  localStorage.setItem(
    MARKET_EXPERIMENT_STORAGE_KEY,
    JSON.stringify({ version: 1, items: { [`fixture:${ID}`]: selection } }),
  );
}
beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  history.replaceState(null, '', '/?page=market');
  api.directory.mockResolvedValue(directory());
  api.summary.mockImplementation(async (options: MarketExperimentSummaryOptions) =>
    summary(options),
  );
  api.reports.mockResolvedValue(reports());
});

async function openDetails() {
  fireEvent.click(await screen.findByRole('button', { name: '展开实验详情' }));
  return screen.findByLabelText('实验固定报告目录');
}
function longReport(count = 25): ComparisonReport {
  const value = comparisonReport(accountFixture(ACCOUNT));
  value.points = Array.from({ length: count }, (_, index) => ({
    ...structuredClone(value.points[index === 0 ? 0 : 3]),
    as_of: new Date(Date.parse(value.start_at) + index * 7_200_000).toISOString(),
  }));
  value.end_at = value.points.at(-1)!.as_of;
  value.summary = comparisonSummary(value.points);
  return value;
}

describe('independent experiment reading intents and fresh readers', () => {
  it('starts closed with no directory/history read or active reading marker', () => {
    mount();
    expect(api.directory).not.toHaveBeenCalled();
    expect(api.reports).not.toHaveBeenCalled();
    expect(document.querySelector('[data-market-experiment-reading-active]')).toBeNull();
    expect(document.querySelector('[data-market-layout-pending]')).toBeNull();
    expect(document.querySelector('h2[data-market-experiment-reading-start]')).toHaveTextContent(
      '所选实验',
    );
  });
  it('restores only an opened directory intent after a real unmount, without selecting an account', async () => {
    const first = mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    await screen.findByRole('button', { name: /首屏账户/ });
    first.unmount();
    mount(first.client);
    expect(screen.getByRole('button', { name: '收起选择' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    await screen.findByRole('button', { name: /首屏账户/ });
    expect(api.summary).not.toHaveBeenCalled();
  });

  it('reopens a paged directory with one fresh first request, never the prior page count', async () => {
    api.directory.mockImplementation(async (options) =>
      options.cursor ? directory(false, true) : directory(true),
    );
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    fireEvent.click(await screen.findByRole('button', { name: '加载更多实验' }));
    await screen.findByRole('button', { name: /后页账户/ });
    fireEvent.click(screen.getByRole('button', { name: '收起选择' }));
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    await screen.findByRole('button', { name: /首屏账户/ });
    expect(api.directory).toHaveBeenCalledTimes(3);
    expect(api.directory.mock.calls[2][0]).toMatchObject({ limit: 20 });
    expect(api.directory.mock.calls[2][0].cursor).toBeUndefined();
    expect(api.directory.mock.calls[2][0].context).toBeUndefined();
    expect(screen.queryByRole('button', { name: /后页账户/ })).not.toBeInTheDocument();
  });

  it('keeps the same append control enabled for focus through pending and completed rendering', async () => {
    let finish!: (value: MarketExperimentDirectory) => void;
    api.directory.mockImplementation(async (options) =>
      options.cursor
        ? new Promise<MarketExperimentDirectory>((resolve) => (finish = resolve))
        : directory(true),
    );
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    const control = await screen.findByRole('button', { name: '加载更多实验' });
    control.focus();
    fireEvent.click(control);
    await waitFor(() => expect(finish).toBeTypeOf('function'));
    expect(control).not.toBeDisabled();
    expect(control).toHaveFocus();
    expect(control).toHaveAttribute('aria-disabled', 'true');
    await act(async () => finish(directory(false, true)));
    await screen.findByRole('button', { name: /后页账户/ });
    expect(control).toBeInTheDocument();
    expect(control).toHaveFocus();
    expect(control).toHaveTextContent('已读完');
    expect(control).toHaveAttribute('tabindex', '-1');
    fireEvent.click(control);
    expect(api.directory).toHaveBeenCalledTimes(2);
  });

  it('returns focus from removed directory content to its unchanged outer toggle', async () => {
    mount();
    const toggle = screen.getByRole('button', { name: '选择实验' });
    fireEvent.click(toggle);
    const item = await screen.findByRole('button', { name: /首屏账户/ });
    item.focus();
    fireEvent.click(toggle);
    expect(toggle).toHaveFocus();
    expect(toggle).toHaveAttribute('aria-controls');
    expect(screen.queryByLabelText('选择注册实验')).not.toBeInTheDocument();
  });

  it('restores expanded details separately, while the exact selected account remains authoritative', async () => {
    saveSelection();
    const first = mount();
    fireEvent.click(await screen.findByRole('button', { name: '展开实验详情' }));
    await screen.findByLabelText('实验固定报告目录');
    first.unmount();
    mount(first.client);
    await screen.findByRole('button', { name: '收起实验详情' });
    expect(new URLSearchParams(location.search).get('market_experiment_account')).toBe(ACCOUNT);
    expect(api.directory).not.toHaveBeenCalled();
  });

  it('keeps the same paged directory and append DOM through Activity without another read', async () => {
    api.directory.mockImplementation(async (options) =>
      options.cursor ? directory(false, true) : directory(true),
    );
    const view = mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    const control = await screen.findByRole('button', { name: '加载更多实验' });
    fireEvent.click(control);
    const item = await screen.findByRole('button', { name: /后页账户/ });
    view.visible(false);
    view.visible(true);
    expect(await screen.findByRole('button', { name: /后页账户/ })).toBe(item);
    expect(screen.getByRole('button', { name: /已读完本批实验/ })).toBe(control);
    expect(api.directory).toHaveBeenCalledTimes(2);
  });

  it('starts a manual directory reread from one new first page instead of replaying prior pages', async () => {
    api.directory.mockImplementation(async (options) =>
      options.cursor ? directory(false, true) : directory(true),
    );
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    fireEvent.click(await screen.findByRole('button', { name: '加载更多实验' }));
    await screen.findByRole('button', { name: /后页账户/ });
    fireEvent.click(screen.getByRole('button', { name: '重读实验目录' }));
    await screen.findByRole('button', { name: /首屏账户/ });
    expect(screen.queryByRole('button', { name: /后页账户/ })).not.toBeInTheDocument();
    expect(api.directory).toHaveBeenCalledTimes(3);
    expect(api.directory.mock.calls[2][0]).toMatchObject({ limit: 20 });
    expect(api.directory.mock.calls[2][0].context).toBeUndefined();
    expect(api.directory.mock.calls[2][0].cursor).toBeUndefined();
  });

  it('changes archive filter through a keyed fresh reader, preserving checkbox focus and the selected summary', async () => {
    saveSelection();
    let rejectOld!: (error: Error) => void;
    let oldSignal!: AbortSignal;
    api.directory.mockImplementation(async (options, signal: AbortSignal) => {
      if (options.includeArchived) return { ...directory(), include_archived: true };
      oldSignal = signal;
      return new Promise<MarketExperimentDirectory>((_resolve, reject) => (rejectOld = reject));
    });
    mount();
    await screen.findByText('1.0600');
    fireEvent.click(screen.getByRole('button', { name: '更换实验' }));
    await waitFor(() => expect(oldSignal).toBeDefined());
    const filter = screen.getByRole('checkbox', { name: '包含已归档实验' });
    filter.focus();
    fireEvent.click(filter);
    await screen.findByRole('button', { name: /首屏账户/ });
    expect(oldSignal.aborted).toBe(true);
    expect(filter).toHaveFocus();
    expect(filter).toBeChecked();
    expect(api.directory.mock.calls[1][0]).toMatchObject({ includeArchived: true, limit: 20 });
    expect(api.directory.mock.calls[1][0].cursor).toBeUndefined();
    await act(async () =>
      rejectOld(new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', 403)),
    );
    expect(screen.getByText('1.0600')).toBeVisible();
    expect(screen.getByRole('button', { name: /首屏账户/ })).toBeVisible();
    expect(api.summary).toHaveBeenCalledTimes(1);
  });

  it('retains the verified directory prefix on next-page 503 and retries the same cursor with the same control', async () => {
    let attempt = 0;
    api.directory.mockImplementation(async (options) => {
      if (!options.cursor) return directory(true);
      if (attempt++ === 0)
        throw new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', 503);
      return directory(false, true);
    });
    const events = eventLog();
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    const control = await screen.findByRole('button', { name: '加载更多实验' });
    control.focus();
    fireEvent.click(control);
    await screen.findByText(/后续实验目录读取失败/);
    expect(screen.getByRole('button', { name: /首屏账户/ })).toBeVisible();
    expect(control).toHaveFocus();
    expect(control).not.toBeDisabled();
    expect(control).toHaveTextContent('重试');
    expect(events.map((e) => e.phase)).toEqual(['start', 'settled']);
    fireEvent.click(control);
    await screen.findByRole('button', { name: /后页账户/ });
    expect(control).toHaveTextContent('已读完');
    expect(events.map((e) => e.phase)).toEqual(['start', 'settled', 'start', 'settled']);
    expect(api.directory.mock.calls[2][0]).toEqual(api.directory.mock.calls[1][0]);
  });

  it('does not mix a changed 409 directory with an old prefix, and manual retry discards its context', async () => {
    api.directory.mockImplementation(async (options) => {
      if (options.cursor)
        throw new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', 409);
      return directory(true);
    });
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    fireEvent.click(await screen.findByRole('button', { name: '加载更多实验' }));
    await screen.findByRole('alert');
    expect(screen.queryByRole('button', { name: /首屏账户/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /加载更多实验/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重读实验目录' }));
    await screen.findByRole('button', { name: /首屏账户/ });
    expect(api.directory.mock.calls[2][0].context).toBeUndefined();
    expect(api.directory.mock.calls[2][0].cursor).toBeUndefined();
  });

  it('cancels only a closed directory request, without cancelling another report observer or reviving late data', async () => {
    let finishOld!: (value: MarketExperimentDirectory) => void;
    let oldSignal!: AbortSignal;
    api.directory.mockImplementationOnce(async (_options, signal: AbortSignal) => {
      oldSignal = signal;
      return new Promise<MarketExperimentDirectory>((resolve) => (finishOld = resolve));
    });
    const view = mount();
    let finishOther!: (value: string) => void;
    let otherSignal!: AbortSignal;
    const other = view.client.fetchQuery({
      queryKey: ['service', 'market-experiment', 'fixture', ID, 'reports', SECOND],
      queryFn: ({ signal }) => {
        otherSignal = signal;
        return new Promise<string>((resolve) => (finishOther = resolve));
      },
    });
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    await waitFor(() => expect(oldSignal).toBeDefined());
    expect(document.querySelector('[data-market-layout-pending]')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '收起选择' }));
    expect(oldSignal.aborted).toBe(true);
    expect(otherSignal.aborted).toBe(false);
    expect(document.querySelector('[data-market-layout-pending]')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    await screen.findByRole('button', { name: /首屏账户/ });
    await act(async () => {
      finishOld(directory(false, true));
      finishOther('unchanged');
      await other;
    });
    expect(screen.queryByRole('button', { name: /后页账户/ })).not.toBeInTheDocument();
    expect(api.directory).toHaveBeenCalledTimes(2);
  });

  it('cancels an append visibility intent on Activity hide and does not settle reverted cached pages', async () => {
    let finish!: (value: MarketExperimentDirectory) => void;
    let signal!: AbortSignal;
    api.directory.mockImplementation(async (options, current: AbortSignal) => {
      if (!options.cursor) return directory(true);
      signal = current;
      return new Promise<MarketExperimentDirectory>((resolve) => (finish = resolve));
    });
    const events = eventLog(),
      view = mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    const control = await screen.findByRole('button', { name: '加载更多实验' });
    control.focus();
    fireEvent.click(control);
    await waitFor(() => expect(signal).toBeDefined());
    view.visible(false);
    expect(signal.aborted).toBe(true);
    await act(async () => finish(directory(false, true)));
    view.visible(true);
    await screen.findByRole('button', { name: /首屏账户/ });
    expect(events.map((e) => e.phase)).toEqual(['start', 'cancel']);
    expect(screen.queryByRole('button', { name: /后页账户/ })).not.toBeInTheDocument();
    expect(api.directory).toHaveBeenCalledTimes(2);
  });

  it('never regains the old append focus intent after focus moves away and comes back', async () => {
    let finish!: (value: MarketExperimentDirectory) => void;
    api.directory.mockImplementation(async (options) =>
      options.cursor
        ? new Promise<MarketExperimentDirectory>((resolve) => (finish = resolve))
        : directory(true),
    );
    const events = eventLog();
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    const control = await screen.findByRole('button', { name: '加载更多实验' });
    control.focus();
    fireEvent.click(control);
    await waitFor(() => expect(finish).toBeTypeOf('function'));
    screen.getByRole('checkbox').focus();
    control.focus();
    await act(async () => finish(directory(false, true)));
    await screen.findByRole('button', { name: /后页账户/ });
    expect(events.map((e) => e.phase)).toEqual(['start', 'cancel']);
  });
});

describe('fixed-report history and passive details reading', () => {
  it('reopens historical pages with a fresh first request and leaves the exact selected report unchanged', async () => {
    saveSelection();
    api.reports.mockImplementation(async (options) =>
      options.cursor
        ? reports([comparisonReport(undefined, { reportId: 'b'.repeat(64) })], false, 2)
        : reports([comparisonReport()], true),
    );
    mount();
    await openDetails();
    fireEvent.click(await screen.findByRole('button', { name: '加载更多报告' }));
    await screen.findByRole('button', { name: /报告 bbbbbbbbbbbb/ });
    fireEvent.click(screen.getByRole('button', { name: '收起实验详情' }));
    await openDetails();
    await screen.findByRole('button', { name: /报告 aaaaaaaaaaaa/ });
    expect(api.reports).toHaveBeenCalledTimes(3);
    expect(api.reports.mock.calls[2][0]).toMatchObject({
      accountId: ACCOUNT,
      releaseId: RELEASE,
      limit: 20,
    });
    expect(api.reports.mock.calls[2][0].cursor).toBeUndefined();
    expect(api.reports.mock.calls[2][0].context).toBeUndefined();
    expect(screen.queryByRole('button', { name: /报告 bbbbbbbbbbbb/ })).not.toBeInTheDocument();
    expect(new URLSearchParams(location.search).get('market_experiment_report')).toBeNull();
  });

  it('retains a completed history reader across Activity while freshly verifying its parent summary', async () => {
    saveSelection();
    const view = mount();
    await openDetails();
    const history = await screen.findByLabelText('实验固定报告目录');
    view.visible(false);
    view.visible(true);
    expect(await screen.findByLabelText('实验固定报告目录')).toBe(history);
    await waitFor(() => expect(api.summary).toHaveBeenCalledTimes(2));
    expect(api.reports).toHaveBeenCalledTimes(1);
  });

  it('hides all old financial content while Activity return verifies current data, but keeps its disabled history slot', async () => {
    saveSelection();
    let finish!: (value: Summary) => void;
    api.summary
      .mockResolvedValueOnce(summary())
      .mockImplementationOnce(async () => new Promise<Summary>((resolve) => (finish = resolve)));
    const view = mount();
    await openDetails();
    const historyNode = await screen.findByLabelText('实验固定报告目录');
    await screen.findByRole('button', { name: /报告 aaaaaaaaaaaa/ });
    view.visible(false);
    view.visible(true);
    await waitFor(() => expect(api.summary).toHaveBeenCalledTimes(2));
    expect(screen.getByText('1.0600')).not.toBeVisible();
    expect(historyNode).toBeInTheDocument();
    expect(historyNode).not.toBeVisible();
    expect(screen.queryByRole('button', { name: '查看注册策略' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /报告 aaaaaaaaaaaa/ })).not.toBeInTheDocument();
    expect(document.querySelector('[data-market-layout-pending]')).not.toBeNull();
    expect(api.reports).toHaveBeenCalledTimes(1);
    await act(async () => finish({ ...summary(), checked_at: '2026-10-19T00:00:01Z' }));
    await waitFor(() => expect(historyNode).toBeVisible());
    expect(screen.getByLabelText('实验固定报告目录')).toBe(historyNode);
    expect(api.reports).toHaveBeenCalledTimes(1);
    expect(screen.getByText('1.0600')).toBeVisible();
  });

  it.each([403, 404, 503])(
    'removes the hidden old financial slot when the fresh Activity verification fails %s',
    async (status) => {
      saveSelection();
      let reject!: (error: Error) => void;
      api.summary
        .mockResolvedValueOnce(summary())
        .mockImplementationOnce(
          async () => new Promise<Summary>((_resolve, fail) => (reject = fail)),
        );
      const view = mount();
      await openDetails();
      await screen.findByRole('button', { name: /报告 aaaaaaaaaaaa/ });
      view.visible(false);
      view.visible(true);
      await waitFor(() => expect(reject).toBeTypeOf('function'));
      expect(screen.getByText('1.0600')).not.toBeVisible();
      await act(async () =>
        reject(new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', status)),
      );
      await screen.findByRole('alert');
      expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
      expect(screen.queryByLabelText('实验固定报告目录')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: '查看注册策略' })).not.toBeInTheDocument();
      expect(api.reports).toHaveBeenCalledTimes(1);
    },
  );

  it('cancels its pending history on details close, returns focus, and leaves hash/history untouched', async () => {
    saveSelection();
    let finish!: (value: MarketExperimentReports) => void, signal!: AbortSignal;
    api.reports.mockImplementationOnce(async (_options, current: AbortSignal) => {
      signal = current;
      return new Promise<MarketExperimentReports>((resolve) => (finish = resolve));
    });
    mount();
    await openDetails();
    await waitFor(() => expect(signal).toBeDefined());
    const toggle = screen.getByRole('button', { name: '收起实验详情' });
    const inside = screen.getByRole('button', { name: '重读报告目录' });
    inside.focus();
    const href = location.href,
      state = history.state,
      length = history.length;
    fireEvent.click(toggle);
    expect(signal.aborted).toBe(true);
    expect(toggle).toHaveFocus();
    expect(location.href).toBe(href);
    expect(history.state).toEqual(state);
    expect(history.length).toBe(length);
    expect(document.querySelector('[data-market-layout-pending]')).toBeNull();
    await act(async () => finish(reports()));
    expect(screen.queryByLabelText('实验固定报告目录')).not.toBeInTheDocument();
    await openDetails();
    await screen.findByRole('button', { name: /报告 aaaaaaaaaaaa/ });
    expect(api.reports).toHaveBeenCalledTimes(2);
  });

  it('keeps one report append control through 503 retry and actual final page admission', async () => {
    saveSelection();
    let attempts = 0;
    api.reports.mockImplementation(async (options) => {
      if (!options.cursor) return reports([comparisonReport()], true);
      if (attempts++ === 0)
        throw new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', 503);
      return reports([comparisonReport(undefined, { reportId: 'b'.repeat(64) })], false, 2);
    });
    const events = eventLog();
    mount();
    await openDetails();
    const control = await screen.findByRole('button', { name: '加载更多报告' });
    control.focus();
    fireEvent.click(control);
    await screen.findByText('后续报告目录读取失败，未将首屏当作全部历史。');
    expect(control).toHaveFocus();
    expect(control).not.toBeDisabled();
    expect(control).toHaveTextContent('重试');
    fireEvent.click(control);
    await screen.findByRole('button', { name: /报告 bbbbbbbbbbbb/ });
    expect(control).toHaveFocus();
    expect(control).toHaveTextContent('已读完');
    expect(control).toHaveAttribute('aria-disabled', 'true');
    expect(control).toHaveAttribute('tabindex', '-1');
    fireEvent.click(control);
    expect(api.reports).toHaveBeenCalledTimes(3);
    expect(api.reports.mock.calls[2][0]).toEqual(api.reports.mock.calls[1][0]);
    expect(events.map((e) => e.phase)).toEqual(['start', 'settled', 'start', 'settled']);
  });

  it('reads a genuinely new summary and history after a real mount despite the prior cache', async () => {
    saveSelection();
    const view = mount();
    await openDetails();
    const old = await screen.findByLabelText('实验固定报告目录');
    view.unmount();
    mount(view.client);
    expect(await screen.findByLabelText('实验固定报告目录')).not.toBe(old);
    expect(api.summary).toHaveBeenCalledTimes(2);
    expect(api.reports).toHaveBeenCalledTimes(2);
  });

  it('persists report-point open only, resets mounted row limit, and retains the terminal point control', async () => {
    saveSelection();
    const report = longReport();
    api.summary.mockImplementation(async (options: MarketExperimentSummaryOptions) => ({
      ...summary(options),
      report,
    }));
    const events = eventLog(),
      view = mount();
    await openDetails();
    const detail = screen.getByText(/逐点净值与缺项依据/).closest('details')!;
    fireEvent.click(detail.querySelector('summary')!);
    await waitFor(() => expect(within(detail).getAllByRole('listitem')).toHaveLength(20));
    const control = within(detail).getByRole('button', { name: '再显示 20 个报告时点' });
    control.focus();
    fireEvent.click(control);
    await waitFor(() => expect(within(detail).getAllByRole('listitem')).toHaveLength(25));
    expect(control).toHaveFocus();
    expect(control).toHaveTextContent('已显示全部');
    expect(control).toHaveAttribute('aria-disabled', 'true');
    expect(control).toHaveAttribute('tabindex', '-1');
    fireEvent.click(control);
    expect(within(detail).getAllByRole('listitem')).toHaveLength(25);
    expect(events.map((e) => e.phase)).toEqual(['start', 'settled']);
    const saved = sessionStorage.getItem('laicai.market-disclosures.v1')!;
    expect(saved).toContain(`experiment.report-points:${report.report_id}`);
    expect(saved).not.toContain('limit');
    expect(saved).not.toContain('points"');
    view.unmount();
    mount(view.client);
    const fresh = (await screen.findByText(/逐点净值与缺项依据/)).closest('details')!;
    expect(fresh.open).toBe(true);
    expect(within(fresh).getAllByRole('listitem')).toHaveLength(20);
  });

  it('returns point-list focus to its native summary on close without forcing another section', async () => {
    saveSelection();
    const report = longReport();
    api.summary.mockImplementation(async (options: MarketExperimentSummaryOptions) => ({
      ...summary(options),
      report,
    }));
    mount();
    await openDetails();
    const detail = screen.getByText(/逐点净值与缺项依据/).closest('details')!;
    const nativeSummary = detail.querySelector('summary')!;
    fireEvent.click(nativeSummary);
    const control = await within(detail).findByRole('button', { name: '再显示 20 个报告时点' });
    control.focus();
    fireEvent.click(nativeSummary);
    await waitFor(() => expect(nativeSummary).toHaveFocus());
    expect(detail.open).toBe(false);
    expect(within(detail).queryByRole('list')).not.toBeInTheDocument();
  });

  it('keeps provenance keyed by exact account and release, without storing financial values', async () => {
    saveSelection();
    const view = mount();
    await openDetails();
    const raw = screen.getByText('冻结发布与报告引用').closest('details')!;
    fireEvent.click(raw.querySelector('summary')!);
    await waitFor(() =>
      expect(sessionStorage.getItem('laicai.market-disclosures.v1')).toContain(
        `experiment.account-provenance:${ACCOUNT}:${RELEASE}`,
      ),
    );
    view.unmount();
    mount(view.client);
    expect((await screen.findByText('冻结发布与报告引用')).closest('details')!.open).toBe(true);
    const stored = JSON.parse(sessionStorage.getItem('laicai.market-disclosures.v1')!);
    expect(stored.items[`fixture:${ID}`]).toEqual({
      [`experiment.account-provenance:${ACCOUNT}:${RELEASE}`]: true,
    });
    expect(JSON.stringify(stored)).not.toContain('equity');
    expect(JSON.stringify(stored)).not.toContain('cash');
  });
});
