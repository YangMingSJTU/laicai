import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { accountFixture } from '../execution/accounts.test-support';
import { comparisonRangeReport, comparisonReport } from '../execution/comparison.test-support';
import type { ComparisonReport } from '../execution/comparison-api';
import {
  MarketExperimentApiError,
  type MarketExperimentChoice,
  type MarketExperimentDirectory,
  type MarketExperimentReports,
  type MarketExperimentSummary as Summary,
  type MarketExperimentSummaryOptions,
} from './market-experiment-api';
import { MarketExperimentSummary } from './MarketExperimentSummary';
import {
  MARKET_EXPERIMENT_STORAGE_KEY,
  type MarketExperimentSelection,
} from './experiment-selection';

const api = vi.hoisted(() => ({ directory: vi.fn(), summary: vi.fn(), reports: vi.fn() }));
vi.mock('./market-experiment-api', async (original) => ({
  ...(await original<typeof import('./market-experiment-api')>()),
  getMarketExperimentDirectory: api.directory,
  getMarketExperimentSummary: api.summary,
  getMarketExperimentReports: api.reports,
}));
vi.mock('../execution/ComparisonChart', () => ({
  default: ({ report }: { report: ComparisonReport }) => (
    <div
      role="img"
      aria-label={`报告曲线 ${report.report_id}`}
      data-start={report.start_at}
      data-end={report.end_at}
    />
  ),
}));

const ACCOUNT = '10000000-0000-4000-8000-000000000001';
const SECOND = '10000000-0000-4000-8000-000000000002';
const RELEASE = '20000000-0000-4000-8000-000000000001';
const INSTRUMENT = 'TEST:ACCOUNT';
const CHECKED = '2026-10-19T00:00:00Z';
const selection: MarketExperimentSelection = {
  accountId: ACCOUNT,
  releaseId: RELEASE,
  instrumentId: INSTRUMENT,
  scope: 'fixture',
  includeArchived: false,
};
function choice(id = ACCOUNT): MarketExperimentChoice {
  const account = accountFixture(id);
  return {
    account_id: id,
    name: id === ACCOUNT ? '趋势观察原发布' : '另一账户',
    instrument_id: INSTRUMENT,
    scope: 'fixture',
    currency: 'CNY',
    created_at: account.created_at,
    archived: false,
    release_archived: false,
    release: { ...account.strategy_release, id: RELEASE, version: 3 },
  };
}
function directory(
  items = [choice()],
  next_cursor: string | null = null,
): MarketExperimentDirectory {
  return {
    contract: 'market-experiment-directory/v1',
    scope: 'fixture',
    instrument_id: INSTRUMENT,
    include_archived: false,
    checked_at: CHECKED,
    simulation_enabled: false,
    items,
    total_count: next_cursor ? 2 : items.length,
    context: 'fixed-directory-context',
    next_cursor,
  };
}
function summary(
  options: MarketExperimentSummaryOptions = selection,
  report?: ComparisonReport | null,
): Summary {
  const account = accountFixture(options.accountId);
  const base =
    report === undefined ? comparisonReport(account, { reportId: options.reportId }) : report;
  return {
    contract: 'market-experiment-summary/v1',
    scope: 'fixture',
    instrument_id: INSTRUMENT,
    checked_at: CHECKED,
    account: {
      ...choice(options.accountId),
      initial_cash: account.initial_cash,
      binding_hash: account.binding_hash,
      revision: 3,
      state_hash: account.state_hash,
    },
    pair_id: base?.pair_id ?? '1'.repeat(64),
    current_status: base?.status === 'incomplete' ? 'incomplete' : base ? 'ready' : 'pending',
    current_report_id: base?.report_id ?? null,
    report_selection: options.reportId ? 'fixed' : 'current',
    report: base && options.range ? comparisonRangeReport(base, options.range) : base,
    max_drawdown: {
      basis: 'selected_report_points',
      strategy: base?.status === 'complete' ? '0.025' : null,
      benchmark: base?.status === 'complete' ? '0.03' : null,
      reasons:
        base?.status === 'complete'
          ? []
          : [base ? 'REPORT_POINTS_INCOMPLETE' : 'REPORT_UNAVAILABLE'],
    },
    missing_reason: base ? null : 'COMPARISON_PENDING',
  };
}
function reports(
  options = selection,
  items = [comparisonReport()],
  next_cursor: string | null = null,
  total_count = items.length,
): MarketExperimentReports {
  return {
    contract: 'market-experiment-reports/v1',
    scope: options.scope,
    instrument_id: options.instrumentId,
    account_id: options.accountId,
    release_id: options.releaseId,
    pair_id: '1'.repeat(64),
    checked_at: CHECKED,
    items,
    total_count,
    context: 'report-directory-context',
    next_cursor,
  };
}
function save(value = selection) {
  localStorage.setItem(
    MARKET_EXPERIMENT_STORAGE_KEY,
    JSON.stringify({ version: 1, items: { [`${value.scope}:${value.instrumentId}`]: value } }),
  );
}
function mount(saved?: MarketExperimentSelection, accountNavigation = true) {
  if (saved) save(saved);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  const onStrategy = vi.fn();
  const onAccount = accountNavigation ? vi.fn() : undefined;
  const view = render(
    <QueryClientProvider client={client}>
      <MarketExperimentSummary
        instrumentId={INSTRUMENT}
        scope="fixture"
        onStrategy={onStrategy}
        onAccount={onAccount}
      />
    </QueryClientProvider>,
  );
  return { ...view, client, onStrategy, onAccount };
}
async function details() {
  fireEvent.click(await screen.findByRole('button', { name: '展开实验详情' }));
  await screen.findByLabelText('实验固定报告目录');
}
beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  window.history.replaceState(null, '', '/?page=market');
  api.directory.mockResolvedValue(directory());
  api.summary.mockImplementation(async (options: MarketExperimentSummaryOptions) =>
    summary(options),
  );
  api.reports.mockImplementation(async (options: MarketExperimentSummaryOptions) => {
    const report = comparisonReport(accountFixture(options.accountId));
    return reports({ ...selection, ...options }, [report]);
  });
});

describe('explicit same-page market experiment selection', () => {
  it('does not fetch a directory or financial result before an explicit selection action', () => {
    mount();
    expect(screen.getByText('尚未选择实验')).toBeVisible();
    expect(screen.getByText('工程夹具 · 非真实收益')).toBeVisible();
    expect(api.directory).not.toHaveBeenCalled();
    expect(api.summary).not.toHaveBeenCalled();
    expect(api.reports).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '查看账户账本' })).not.toBeInTheDocument();
  });
  it('loads the directory lazily without choosing the first or best account', async () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    expect(await screen.findByRole('button', { name: /趋势观察原发布/ })).toBeVisible();
    expect(api.summary).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /趋势观察原发布/ }));
    expect(await screen.findByRole('heading', { name: '趋势观察原发布 发布 v3' })).toBeVisible();
    expect(api.summary).toHaveBeenLastCalledWith(
      expect.objectContaining(selection),
      expect.any(AbortSignal),
    );
    expect(api.reports).not.toHaveBeenCalled();
    expect(new URLSearchParams(location.search).get('market_experiment_account')).toBe(ACCOUNT);
    expect(localStorage.getItem(MARKET_EXPERIMENT_STORAGE_KEY)).not.toContain('period_return');
  });
  it('renders all core values from one fixed report without current cash or a second valuation request', async () => {
    mount(selection);
    await screen.findByText('1.0600');
    const core = screen.getByLabelText('同份固定报告核心指标');
    for (const value of ['1.0600', '1.0800', '+6.00%', '+8.00%', '-2.00 pp', '2.50%', '3.00%'])
      expect(within(core).getByText(value)).toBeVisible();
    expect(within(core).getByText('20.00 CNY')).toBeVisible();
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(api.directory).not.toHaveBeenCalled();
    expect(api.reports).not.toHaveBeenCalled();
  });
  it('offers a truly disabled creation action and same-page read-only gates when the visible directory is empty', async () => {
    api.directory.mockResolvedValue(directory([]));
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    expect(await screen.findByRole('button', { name: '创建实验（未开放）' })).toBeDisabled();
    fireEvent.click(screen.getByText('查看数据门槛与来源', { selector: 'summary' }));
    expect(screen.getByText(/真实实验须具备获准来源/)).toBeVisible();
    expect(api.summary).not.toHaveBeenCalled();
  });
  it('makes later directory pages reachable and chooses their exact account', async () => {
    api.directory.mockImplementation(async (options) =>
      options.cursor
        ? { ...directory([choice()]), total_count: 2 }
        : directory([choice(SECOND)], 'next-account-page'),
    );
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    fireEvent.click(await screen.findByRole('button', { name: '加载更多实验' }));
    fireEvent.click(await screen.findByRole('button', { name: /趋势观察原发布/ }));
    await screen.findByRole('heading', { name: '趋势观察原发布 发布 v3' });
    expect(api.directory).toHaveBeenCalledWith(
      expect.objectContaining({ context: 'fixed-directory-context', cursor: 'next-account-page' }),
      expect.any(AbortSignal),
    );
    expect(api.summary).toHaveBeenLastCalledWith(
      expect.objectContaining({ accountId: ACCOUNT }),
      expect.any(AbortSignal),
    );
  });
  it('sends explicit archive permission and labels archived release and account separately', async () => {
    api.directory.mockImplementation(async (options) => ({
      ...directory([
        {
          ...choice(),
          archived: options.includeArchived,
          release_archived: options.includeArchived,
        },
      ]),
      include_archived: options.includeArchived,
    }));
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    fireEvent.click(screen.getByLabelText('包含已归档实验'));
    const item = await screen.findByRole('button', { name: /账户已归档.*发布已归档/ });
    fireEvent.click(item);
    await screen.findByText('1.0600');
    expect(api.summary).toHaveBeenLastCalledWith(
      expect.objectContaining({ includeArchived: true }),
      expect.any(AbortSignal),
    );
  });
  it('opens only the exact original release and leaves the market selection intact', async () => {
    const { onStrategy } = mount(selection);
    fireEvent.click(await screen.findByRole('button', { name: '查看注册策略' }));
    expect(onStrategy).toHaveBeenCalledExactlyOnceWith({
      kind: 'release',
      releaseId: RELEASE,
      scope: 'fixture',
      instrumentId: INSTRUMENT,
    });
    expect(new URLSearchParams(location.search).get('market_experiment_account')).toBe(ACCOUNT);
  });
  it('opens the verified exact account without mutating the source fixed report or range', async () => {
    const report = comparisonReport();
    const fixed = {
      ...selection,
      reportId: report.report_id,
      range: { start_at: report.points[0].as_of, end_at: report.points[1].as_of },
    };
    const { onAccount, onStrategy } = mount(fixed);
    const button = await screen.findByRole('button', { name: '查看账户账本' });
    const source = window.location.search;
    fireEvent.click(button);
    expect(onAccount).toHaveBeenCalledExactlyOnceWith({
      accountId: ACCOUNT,
      releaseId: RELEASE,
      instrumentId: INSTRUMENT,
      scope: 'fixture',
      includeArchived: false,
    });
    expect(onStrategy).not.toHaveBeenCalled();
    expect(window.location.search).toBe(source);
    const params = new URLSearchParams(source);
    expect(params.get('market_experiment_report')).toBe(fixed.reportId);
    expect(params.get('market_experiment_start')).toBe(fixed.range.start_at);
    expect(params.get('market_experiment_end')).toBe(fixed.range.end_at);
  });
  it.each([
    { selectionArchived: false, actualArchived: true },
    { selectionArchived: true, actualArchived: false },
    { selectionArchived: true, actualArchived: true },
  ])(
    'retains archived visibility for $selectionArchived / $actualArchived',
    async ({ selectionArchived, actualArchived }) => {
      api.summary.mockImplementation(async (options) => {
        const result = summary(options);
        result.account.archived = actualArchived;
        return result;
      });
      const { onAccount } = mount({ ...selection, includeArchived: selectionArchived });
      fireEvent.click(await screen.findByRole('button', { name: '查看账户账本' }));
      expect(onAccount).toHaveBeenCalledExactlyOnceWith({
        accountId: ACCOUNT,
        releaseId: RELEASE,
        instrumentId: INSTRUMENT,
        scope: 'fixture',
        includeArchived: true,
      });
    },
  );
  it('keeps the existing strategy entry when account navigation is not provided', async () => {
    mount(selection, false);
    expect(await screen.findByRole('button', { name: '查看注册策略' })).toBeVisible();
    expect(screen.queryByRole('button', { name: '查看账户账本' })).not.toBeInTheDocument();
  });
  it('allows reading a verified account ledger even when its comparison is still waiting', async () => {
    api.summary.mockResolvedValue(summary(selection, null));
    const { onAccount } = mount(selection);
    fireEvent.click(await screen.findByRole('button', { name: '查看账户账本' }));
    expect(onAccount).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ accountId: ACCOUNT }),
    );
    expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
  });
  it('clears selected numbers and references without silently selecting another account', async () => {
    mount(selection);
    await screen.findByText('1.0600');
    fireEvent.click(screen.getByRole('button', { name: '清除选择' }));
    expect(await screen.findByText('尚未选择实验')).toBeVisible();
    expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
    expect(new URLSearchParams(location.search).has('market_experiment_account')).toBe(false);
    expect(screen.queryByRole('button', { name: '查看账户账本' })).not.toBeInTheDocument();
  });
  it('refuses an invalid URL selection instead of reviving a saved valid experiment', () => {
    save();
    window.history.replaceState(null, '', '/?page=market&market_experiment_account=broken');
    mount();
    expect(screen.getByRole('alert')).toHaveTextContent('保存的实验选择不完整或范围不符');
    expect(api.summary).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '查看账户账本' })).not.toBeInTheDocument();
  });
});

describe('fixed report, ranges, missing values and provenance', () => {
  it.each(['not_configured', 'waiting', 'pending', 'blocked'] as const)(
    'does not fall back to history for %s',
    async (status) => {
      const data = summary(selection, null);
      data.current_status = status;
      data.missing_reason = (
        {
          not_configured: 'BENCHMARK_NOT_CONFIGURED',
          waiting: 'COMPARISON_WAITING',
          pending: 'COMPARISON_PENDING',
          blocked: 'COMPARISON_BLOCKED',
        } as const
      )[status];
      api.summary.mockResolvedValue(data);
      mount(selection);
      await screen.findByText('尚无报告');
      expect(within(screen.getByLabelText('同份固定报告核心指标')).getAllByText('—')).toHaveLength(
        7,
      );
      expect(screen.queryByText('0.0000')).not.toBeInTheDocument();
      expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
      expect(api.reports).not.toHaveBeenCalled();
    },
  );
  it('keeps an incomplete endpoint missing and explains the daily-point limitation', async () => {
    api.summary.mockResolvedValue(
      summary(selection, comparisonReport(accountFixture(ACCOUNT), { kind: 'end_gap' })),
    );
    mount(selection);
    expect(await screen.findByText('报告不完整')).toBeVisible();
    expect(screen.getByText(/区间有缺失或不可比时点/)).toBeVisible();
    expect(
      within(screen.getByLabelText('同份固定报告核心指标')).getAllByText('—').length,
    ).toBeGreaterThan(3);
  });
  it('loads chart, costs and references only when expanded and keeps their report identity equal', async () => {
    mount(selection);
    await screen.findByText('1.0600');
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    await details();
    const chart = await screen.findByRole('img', { name: `报告曲线 ${'a'.repeat(64)}` });
    const report = comparisonReport();
    expect(chart).toHaveAttribute('data-start', report.start_at);
    expect(chart).toHaveAttribute('data-end', report.end_at);
    expect(screen.getByRole('table')).toHaveAccessibleName('费用与现金分红 · CNY · 已计入权益');
    fireEvent.click(screen.getByText('冻结发布与报告引用', { selector: 'summary' }));
    expect(screen.getAllByText('a'.repeat(64)).length).toBeGreaterThan(0);
    expect(screen.getByText('b'.repeat(64))).toBeVisible();
  });
  it('explicitly selects historical report without replacing the backend current report', async () => {
    const old = comparisonReport(accountFixture(ACCOUNT), { reportId: 'c'.repeat(64) });
    api.reports.mockResolvedValue(reports(selection, [old]));
    api.summary.mockImplementation(async (options) => ({
      ...summary(options),
      current_report_id: 'a'.repeat(64),
    }));
    mount(selection);
    await details();
    fireEvent.click(await screen.findByRole('button', { name: /报告 cccccccccccc/ }));
    expect(await screen.findByText('固定历史报告 · 非当前结果')).toBeVisible();
    expect(new URLSearchParams(location.search).get('market_experiment_report')).toBe(
      old.report_id,
    );
    expect(screen.getByRole('button', { name: '收起实验详情' })).toBeVisible();
    expect(api.summary).toHaveBeenLastCalledWith(
      expect.objectContaining({ reportId: old.report_id, range: undefined }),
      expect.any(AbortSignal),
    );
    fireEvent.click(screen.getByRole('button', { name: '查看当前结果' }));
    await screen.findByText('当前固定报告');
    expect(new URLSearchParams(location.search).has('market_experiment_report')).toBe(false);
  });
  it('labels a pinned report that still matches current as fixed rather than falsely historical', async () => {
    mount({ ...selection, reportId: 'a'.repeat(64) });
    expect(await screen.findByText('固定所选报告 · 不跟随更新')).toBeVisible();
    expect(screen.queryByText('固定历史报告 · 非当前结果')).not.toBeInTheDocument();
    expect(screen.getByText('后台当前状态：当前报告可用')).toBeVisible();
  });
  it('uses exact existing microsecond endpoints and a full-report proof for custom range reads', async () => {
    mount(selection);
    await details();
    const full = comparisonReport();
    fireEvent.change(screen.getByLabelText('实验区间起点'), {
      target: { value: full.points[1].as_of },
    });
    fireEvent.change(screen.getByLabelText('实验区间终点'), {
      target: { value: full.points[2].as_of },
    });
    fireEvent.click(screen.getByRole('button', { name: '应用已有时点' }));
    await waitFor(() =>
      expect(api.summary).toHaveBeenCalledWith(
        expect.objectContaining({
          reportId: full.report_id,
          range: { start_at: full.points[1].as_of, end_at: full.points[2].as_of },
        }),
        expect.any(AbortSignal),
        expect.objectContaining({
          report_id: full.report_id,
          start_at: full.start_at,
          end_at: full.end_at,
        }),
      ),
    );
    const chart = await screen.findByRole('img');
    expect(chart).toHaveAttribute('data-start', full.points[1].as_of);
    expect(chart).toHaveAttribute('data-end', full.points[2].as_of);
    expect(new URLSearchParams(location.search).get('market_experiment_start')).toBe(
      full.points[1].as_of,
    );
    expect(screen.getByRole('button', { name: '收起实验详情' })).toBeVisible();
  });
  it('disables reversed custom endpoints instead of sending an invalid range', async () => {
    mount(selection);
    await details();
    const full = comparisonReport();
    fireEvent.change(screen.getByLabelText('实验区间起点'), { target: { value: full.end_at } });
    fireEvent.change(screen.getByLabelText('实验区间终点'), { target: { value: full.start_at } });
    expect(screen.getByRole('button', { name: '应用已有时点' })).toBeDisabled();
    expect(screen.getByText('起点不可晚于终点。')).toBeVisible();
  });
  it.each([30, 90] as const)(
    'keeps a shorter report whole for the %s-day preset, without inventing older dates',
    async (days) => {
      mount(selection);
      await details();
      fireEvent.click(screen.getByRole('button', { name: `近 ${days} 日` }));
      await waitFor(() =>
        expect(new URLSearchParams(location.search).get('market_experiment_report')).toBe(
          'a'.repeat(64),
        ),
      );
      await screen.findByRole('button', { name: '收起实验详情' });
      expect(new URLSearchParams(location.search).has('market_experiment_start')).toBe(false);
      expect(screen.getByRole('button', { name: '完整区间' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      expect(api.summary).toHaveBeenLastCalledWith(
        expect.objectContaining({ reportId: 'a'.repeat(64), range: undefined }),
        expect.any(AbortSignal),
      );
    },
  );
  it('completes consecutive 30-day, 90-day, full, same-report and same-account actions after an already fixed selection', async () => {
    const fixed = { ...selection, reportId: 'a'.repeat(64) };
    mount(fixed);
    await details();
    for (const name of ['近 30 日', '近 90 日', '完整区间']) {
      fireEvent.click(screen.getByRole('button', { name }));
      await screen.findByText('1.0600');
      expect(screen.getByRole('button', { name: '收起实验详情' })).toBeVisible();
    }
    fireEvent.click(await screen.findByRole('button', { name: /报告 aaaaaaaaaaaa/ }));
    await screen.findByText('1.0600');
    fireEvent.click(screen.getByRole('button', { name: '更换实验' }));
    fireEvent.click(await screen.findByRole('button', { name: /趋势观察原发布.*账户/ }));
    await screen.findByText('1.0600');
    expect(screen.getByRole('button', { name: '收起实验详情' })).toBeVisible();
  });
  it('makes later report pages reachable with their fixed context and allows exact selection', async () => {
    const first = comparisonReport();
    const next = comparisonReport(undefined, { reportId: 'd'.repeat(64) });
    api.summary.mockImplementation(async (options) => ({
      ...summary(options),
      current_report_id: first.report_id,
    }));
    api.reports.mockImplementation(async (options) => ({
      ...reports(
        selection,
        [options.cursor ? next : first],
        options.cursor ? null : 'next-report-page',
        2,
      ),
      context: 'same-report-context',
    }));
    mount(selection);
    await details();
    fireEvent.click(await screen.findByRole('button', { name: '加载更多报告' }));
    fireEvent.click(await screen.findByRole('button', { name: /报告 dddddddddddd/ }));
    await screen.findByText('固定历史报告 · 非当前结果');
    expect(api.reports).toHaveBeenCalledWith(
      expect.objectContaining({ cursor: 'next-report-page', context: 'same-report-context' }),
      expect.any(AbortSignal),
    );
    expect(new URLSearchParams(location.search).get('market_experiment_report')).toBe(
      next.report_id,
    );
  });
  it('restores a saved exact range without flashing full-report values while the range is loading', async () => {
    const full = comparisonReport();
    const selected = {
      ...selection,
      reportId: full.report_id,
      range: { start_at: full.points[1].as_of, end_at: full.points[2].as_of },
    };
    let release!: (value: Summary) => void;
    api.summary.mockImplementation(async (options) =>
      options.range
        ? new Promise<Summary>((resolve) => {
            release = resolve;
          })
        : summary(options),
    );
    mount(selected);
    await waitFor(() => expect(release).toBeDefined());
    expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
    await act(async () => {
      release(summary(selected));
    });
    expect(await screen.findByText('1.0400')).toBeVisible();
    expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
  });
});

describe('withdrawal, isolated failures and late response fencing', () => {
  it('withdraws an existing account entry during every fresh summary verification', async () => {
    let release!: (value: Summary) => void;
    mount(selection);
    await screen.findByRole('button', { name: '查看账户账本' });
    api.summary.mockImplementation(
      () =>
        new Promise<Summary>((resolve) => {
          release = resolve;
        }),
    );
    fireEvent.click(screen.getByRole('button', { name: '重读报告' }));
    await screen.findByText('正在核验所选实验及同份固定报告，未沿用旧数值…');
    expect(screen.queryByRole('button', { name: '查看账户账本' })).not.toBeInTheDocument();
    await act(async () => {
      release(summary());
    });
    expect(await screen.findByRole('button', { name: '查看账户账本' })).toBeVisible();
  });
  it.each([403, 404, 503, 0])(
    'removes old numbers on a summary reread failure %s',
    async (status) => {
      mount(selection);
      await screen.findByText('1.0600');
      api.summary.mockRejectedValue(
        new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', status),
      );
      fireEvent.click(screen.getByRole('button', { name: '重读报告' }));
      await screen.findByRole('alert');
      expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: '查看注册策略' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: '查看账户账本' })).not.toBeInTheDocument();
      expect(new URLSearchParams(location.search).get('market_experiment_account')).toBe(ACCOUNT);
    },
  );
  it('withdraws an invalid 200 and clears already cached family response data', async () => {
    const { client } = mount(selection);
    await screen.findByText('1.0600');
    const sibling = ['service', 'market-experiment', 'fixture', INSTRUMENT, 'summary', SECOND];
    client.setQueryData(sibling, summary());
    api.summary.mockRejectedValue(
      new MarketExperimentApiError('MARKET_EXPERIMENT_RESPONSE_INVALID', 502),
    );
    fireEvent.click(screen.getByRole('button', { name: '重读报告' }));
    await screen.findByRole('alert');
    expect(client.getQueryData(sibling)).toBeUndefined();
    expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '查看账户账本' })).not.toBeInTheDocument();
    expect(
      client
        .getQueryCache()
        .findAll({ queryKey: ['service', 'market-experiment', 'fixture', INSTRUMENT] })
        .every((query) => query.state.data === undefined),
    ).toBe(true);
  });
  it('cancels and empties a pending sibling so late data cannot resurrect a withdrawn result', async () => {
    const { client } = mount(selection);
    await screen.findByText('1.0600');
    let release!: (value: Summary) => void;
    const sibling = ['service', 'market-experiment', 'fixture', INSTRUMENT, 'summary', SECOND];
    const pending = client
      .fetchQuery({
        queryKey: sibling,
        queryFn: () =>
          new Promise<Summary>((resolve) => {
            release = resolve;
          }),
      })
      .catch(() => undefined);
    api.summary.mockRejectedValue(
      new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', 403),
    );
    fireEvent.click(screen.getByRole('button', { name: '重读报告' }));
    await screen.findByRole('alert');
    await act(async () => {
      release(summary());
      await pending;
    });
    expect(client.getQueryData(sibling)).toBeUndefined();
    expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
  });
  it('aborts an old account request on explicit reselection and ignores a fetcher that resolves late', async () => {
    let release!: (value: Summary) => void;
    let oldSignal: AbortSignal | undefined;
    api.summary.mockImplementation(async (options, signal) => {
      if (options.accountId === ACCOUNT) {
        oldSignal = signal;
        return new Promise<Summary>((resolve) => {
          release = resolve;
        });
      }
      return summary(options);
    });
    api.directory.mockResolvedValue(directory([choice(SECOND)]));
    const { onAccount } = mount(selection);
    await waitFor(() => expect(oldSignal).toBeDefined());
    fireEvent.click(screen.getByRole('button', { name: '更换实验' }));
    fireEvent.click(await screen.findByRole('button', { name: /另一账户/ }));
    await screen.findByRole('heading', { name: '另一账户 发布 v3' });
    expect(oldSignal!.aborted).toBe(true);
    await act(async () => {
      release(summary());
    });
    expect(
      screen.queryByRole('heading', { name: '趋势观察原发布 发布 v3' }),
    ).not.toBeInTheDocument();
    expect(new URLSearchParams(location.search).get('market_experiment_account')).toBe(SECOND);
    fireEvent.click(screen.getByRole('button', { name: '查看账户账本' }));
    expect(onAccount).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ accountId: SECOND }),
    );
  });
  it('withdraws a first page when a later directory page loses permission', async () => {
    api.directory.mockImplementation(async (options) => {
      if (options.cursor)
        throw new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', 403);
      return directory([choice()], 'next-page');
    });
    mount();
    fireEvent.click(screen.getByRole('button', { name: '选择实验' }));
    fireEvent.click(await screen.findByRole('button', { name: '加载更多实验' }));
    await screen.findByRole('alert');
    expect(screen.queryByRole('button', { name: /趋势观察原发布/ })).not.toBeInTheDocument();
  });
  it('does not let an aborted old 403 withdraw the newly selected account', async () => {
    let reject!: (error: unknown) => void;
    api.summary.mockImplementation(async (options) =>
      options.accountId === ACCOUNT
        ? new Promise<Summary>((_resolve, fail) => {
            reject = fail;
          })
        : summary(options),
    );
    api.directory.mockResolvedValue(directory([choice(SECOND)]));
    mount(selection);
    await waitFor(() => expect(reject).toBeDefined());
    fireEvent.click(screen.getByRole('button', { name: '更换实验' }));
    fireEvent.click(await screen.findByRole('button', { name: /另一账户/ }));
    await screen.findByRole('heading', { name: '另一账户 发布 v3' });
    await act(async () => {
      reject(new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', 403));
    });
    expect(screen.getByRole('heading', { name: '另一账户 发布 v3' })).toBeVisible();
    expect(screen.getByText('1.0600')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
  it('does not show first-page reports after later-page identity withdrawal', async () => {
    api.reports.mockImplementation(async (options) => {
      if (options.cursor)
        throw new MarketExperimentApiError('MARKET_EXPERIMENT_RESPONSE_INVALID', 502);
      return {
        ...reports(selection, [comparisonReport()], 'next-report-page', 2),
        context: 'same-report-context',
      };
    });
    mount(selection);
    await details();
    fireEvent.click(await screen.findByRole('button', { name: '加载更多报告' }));
    await screen.findByRole('alert');
    expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /报告 aaaaaaaaaaaa/ })).not.toBeInTheDocument();
  });
  it.each(['duplicate', 'total', 'context', 'order', 'underfilled', 'loop'] as const)(
    'withdraws the family instead of rendering a cross-page directory %s violation',
    async (kind) => {
      const total = kind === 'underfilled' ? 3 : 2;
      api.directory.mockImplementation(async (options) => {
        if (!options.cursor)
          return { ...directory([choice(SECOND)], 'next-page'), total_count: total };
        const page = { ...directory([choice()]), total_count: total };
        if (kind === 'duplicate') page.items = [choice(SECOND)];
        if (kind === 'total') page.total_count = 3;
        if (kind === 'context') page.context = 'another-context';
        if (kind === 'order') page.items = [{ ...choice(), created_at: '2026-09-21T08:00:00Z' }];
        if (kind === 'loop') page.next_cursor = 'next-page';
        return page;
      });
      const { client } = mount(selection);
      await screen.findByText('1.0600');
      fireEvent.click(screen.getByRole('button', { name: '更换实验' }));
      fireEvent.click(await screen.findByRole('button', { name: '加载更多实验' }));
      await waitFor(() => expect(screen.queryByText('1.0600')).not.toBeInTheDocument());
      expect(screen.queryByRole('button', { name: /另一账户/ })).not.toBeInTheDocument();
      expect(
        client
          .getQueryCache()
          .findAll({ queryKey: ['service', 'market-experiment', 'fixture', INSTRUMENT] })
          .every((query) => query.state.data === undefined),
      ).toBe(true);
    },
  );
  it.each(['duplicate', 'total', 'context', 'underfilled'] as const)(
    'withdraws summary and history together on cross-page reports %s',
    async (kind) => {
      const total = kind === 'underfilled' ? 3 : 2;
      api.reports.mockImplementation(async (options) => {
        if (!options.cursor)
          return reports(selection, [comparisonReport()], 'next-report-page', total);
        const next = reports(
          selection,
          [comparisonReport(undefined, { reportId: 'e'.repeat(64) })],
          null,
          total,
        );
        if (kind === 'duplicate') next.items = [comparisonReport()];
        if (kind === 'total') next.total_count = 3;
        if (kind === 'context') next.context = 'another-report-context';
        return next;
      });
      mount(selection);
      await details();
      fireEvent.click(await screen.findByRole('button', { name: '加载更多报告' }));
      await screen.findByRole('alert');
      expect(screen.queryByText('1.0600')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /报告 aaaaaaaaaaaa/ })).not.toBeInTheDocument();
    },
  );
});
