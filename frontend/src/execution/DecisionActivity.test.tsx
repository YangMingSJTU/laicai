import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DecisionActivity } from './DecisionActivity';
import { accountFixture } from './accounts.test-support';
import type { AccountDetail } from './accounts-api';
import type { DecisionHistory } from './decisions-api';
import { decisionHistory, decisionRecord } from './decisions.test-support';
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
const response = (report: DecisionHistory, status = 200) =>
  new Response(JSON.stringify(report), { status });
function setup(fetcher: typeof fetch, account = accountFixture()) {
  vi.stubGlobal('fetch', fetcher);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity } },
  });
  clients.push(client);
  const tree = (value: AccountDetail) => (
    <QueryClientProvider client={client}>
      <DecisionActivity account={value} scope="fixture" />
    </QueryClientProvider>
  );
  const view = render(tree(account));
  return {
    ...view,
    account,
    client,
    user: userEvent.setup(),
    select: (value: AccountDetail) => view.rerender(tree(value)),
  };
}
function withSchedule(
  report: DecisionHistory,
  status: 'waiting' | 'blocked' | 'missed' | 'waiting_input' = 'waiting',
) {
  report.current_schedule = {
    id: '6'.repeat(64),
    epoch: '7'.repeat(64),
    status,
    reason_code: status === 'waiting' ? null : 'INPUT_MISSING',
    successor_reason_code: null,
    decision_close: '2026-09-21T08:00:00Z',
    window_start: '2026-09-21T08:30:00Z',
    window_end: '2026-09-22T00:00:00Z',
    opens_at: '2026-09-22T01:30:00Z',
    execution_closes_at: '2026-09-22T07:00:00Z',
    last_checked_at: status === 'waiting' ? null : '2026-09-20T10:00:00Z',
    next_check_at: '2026-09-21T08:30:00Z',
    order_id: null,
  };
  return report;
}
describe('same-page completed decision activity', () => {
  it('keeps a consumed no-order result prominent beside the next waiting window with no financial performance', async () => {
    const account = accountFixture();
    const report = withSchedule(decisionHistory(account, [decisionRecord()]));
    setup(async () => response(report), account);
    const latest = await screen.findByRole('article', { name: '最近完成决策' });
    expect(within(latest).getByText('本次无需下单')).toBeVisible();
    expect(within(latest).getByText('目标仓位已满足')).toBeVisible();
    expect(within(latest).getByText('实际消费时间')).toBeVisible();
    expect(screen.getByText('等待后台检查')).toBeVisible();
    expect(screen.getByText('尚未扫描')).toBeVisible();
    expect(screen.queryByText('收益率')).not.toBeInTheDocument();
    expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
    expect(screen.queryByText('已全部成交')).not.toBeInTheDocument();
  });
  it.each([
    ['CASH_RESERVE_LIMIT', '现金储备约束'],
    ['BELOW_LOT_SIZE', '不足最小交易单位'],
  ] as const)('does not mislabel %s as an already met target', async (reason, label) => {
    const account = accountFixture();
    const report = decisionHistory(account, [decisionRecord()]);
    report.items[0].reason_code = reason;
    setup(async () => response(report), account);
    expect(
      within(await screen.findByRole('article', { name: '最近完成决策' })).getByText(label),
    ).toBeVisible();
    expect(screen.queryByText('目标仓位已满足')).not.toBeInTheDocument();
  });
  it('expands only the frozen original source in place, with a zero target still shown as a valid target', async () => {
    const account = accountFixture();
    const report = decisionHistory(account, [decisionRecord()]);
    const { user } = setup(async () => response(report), account);
    const latest = await screen.findByRole('article', { name: '最近完成决策' });
    expect(within(latest).getByText(report.items[0].source.observation_id)).not.toBeVisible();
    await user.click(within(latest).getByText('展开本次消费依据'));
    expect(within(latest).getByText(report.items[0].source.observation_id)).toBeVisible();
    expect(
      within(latest).getByText(report.items[0].source.registered_observation!.id),
    ).toBeVisible();
    expect(within(latest).getByText('参考目标仓位（比例）').parentElement).toHaveTextContent('0');
    expect(within(latest).queryByRole('link')).not.toBeInTheDocument();
    expect(within(latest).getByText(/不借用最新观察/)).toBeVisible();
  });
  it('renders submitted as an order, not as a fill or success return', async () => {
    const account = accountFixture();
    const report = decisionHistory(account, [decisionRecord(0, 'submitted')]);
    setup(async () => response(report), account);
    const latest = await screen.findByRole('article', { name: '最近完成决策' });
    expect(within(latest).getByRole('heading', { name: '已提交订单' })).toBeVisible();
    expect(within(latest).getByText(/尚不代表成交/)).toBeVisible();
    expect(screen.queryByText('本次无需下单')).not.toBeInTheDocument();
  });
  it.each(['blocked', 'missed', 'waiting_input'] as const)(
    'does not turn %s into a consumed no-order result',
    async (status) => {
      const account = accountFixture();
      const report = withSchedule(decisionHistory(account), status);
      setup(async () => response(report), account);
      expect(
        await screen.findByText('尚无已完成的消费结果；无记录不等于策略选择不交易。'),
      ).toBeVisible();
      expect(screen.getByText(/都不等于策略选择不交易/)).toBeVisible();
      expect(screen.queryByText('本次无需下单')).not.toBeInTheDocument();
    },
  );
  it('retains the previous outcome while separately explaining missing successor coverage', async () => {
    const account = accountFixture();
    const report = withSchedule(decisionHistory(account, [decisionRecord()]));
    report.current_schedule!.status = 'no_trade';
    report.current_schedule!.reason_code = 'TARGET_ALREADY_MET';
    report.current_schedule!.successor_reason_code = 'NEXT_COVERAGE_MISSING';
    report.current_schedule!.next_check_at = null;
    setup(async () => response(report), account);
    expect(
      within(await screen.findByRole('article', { name: '最近完成决策' })).getByText(
        '目标仓位已满足',
      ),
    ).toBeVisible();
    expect(screen.getByText(/后续日历覆盖不足/)).toBeVisible();
    expect(screen.getByText('暂无计划')).toBeVisible();
  });
  it('appends fixed-waterline history without replacing the live current schedule or closing evidence', async () => {
    const account = accountFixture();
    const first = withSchedule(
      decisionHistory(
        account,
        Array.from({ length: 10 }, (_, i) => decisionRecord(i)),
      ),
    );
    first.next_cursor = 'page-two';
    const next = withSchedule(decisionHistory(account, [decisionRecord(10)]), 'blocked');
    next.watermarks = first.watermarks;
    const calls: string[] = [];
    const { user } = setup(async (input) => {
      calls.push(String(input));
      return response(String(input).includes('cursor=') ? next : first);
    }, account);
    const latest = await screen.findByRole('article', { name: '最近完成决策' });
    await user.click(within(latest).getByText('展开本次消费依据'));
    await user.click(screen.getByText('展开已完成决策历史 · 已读取 10 条'));
    await user.click(screen.getByRole('button', { name: '再加载 10 条决策' }));
    expect(await screen.findByText('展开已完成决策历史 · 已读取 11 条')).toBeVisible();
    expect(screen.getByText('等待后台检查')).toBeVisible();
    expect(screen.queryByText('决策被阻断')).not.toBeInTheDocument();
    expect(within(latest).getByText(first.items[0].source.observation_id)).toBeVisible();
    expect(calls[1]).toContain('cursor=page-two');
    expect(screen.queryByRole('button', { name: '再加载 10 条决策' })).not.toBeInTheDocument();
  });
  it('keeps dated old records on page failure and retries only the failed cursor', async () => {
    const account = accountFixture();
    const first = decisionHistory(account, [decisionRecord()]);
    first.next_cursor = 'page-two';
    const next = decisionHistory(account, [decisionRecord(1)]);
    next.watermarks = first.watermarks;
    let failure = true;
    const calls: string[] = [];
    const { user } = setup(async (input) => {
      const path = String(input);
      calls.push(path);
      return path.includes('cursor=')
        ? failure
          ? response(next, 503)
          : response(next)
        : response(first);
    }, account);
    await screen.findByText('本次无需下单');
    await user.click(screen.getByText('展开已完成决策历史 · 已读取 1 条'));
    await user.click(screen.getByRole('button', { name: '再加载 10 条决策' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('旧读取记录');
    expect(screen.getByText('本次无需下单')).toBeVisible();
    failure = false;
    await user.click(screen.getByRole('button', { name: '重试决策区块' }));
    await screen.findByText('展开已完成决策历史 · 已读取 2 条');
    expect(calls.filter((path) => !path.includes('cursor=')).length).toBe(1);
    expect(calls.filter((path) => path.includes('cursor=')).length).toBe(2);
  });
  it('does not append a different context and preserves the old fixed history explicitly', async () => {
    const account = accountFixture();
    const first = decisionHistory(account, [decisionRecord()]);
    first.next_cursor = 'page-two';
    const next = decisionHistory(account, [decisionRecord(1)]);
    next.context = 'other-context';
    const { user } = setup(
      async (input) => response(String(input).includes('cursor=') ? next : first),
      account,
    );
    await screen.findByText('本次无需下单');
    await user.click(screen.getByText('展开已完成决策历史 · 已读取 1 条'));
    await user.click(screen.getByRole('button', { name: '再加载 10 条决策' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('未混入其他批次');
    expect(screen.getByText('展开已完成决策历史 · 已读取 1 条')).toBeVisible();
    expect(screen.queryByText(next.items[0].source.observation_id)).not.toBeInTheDocument();
  });
  it('keeps a failed refresh dated and atomically replaces history only on successful refresh', async () => {
    const account = accountFixture();
    let current = decisionHistory(account, [decisionRecord()]);
    let status = 200;
    const { user } = setup(async () => response(current, status), account);
    const latest = await screen.findByRole('article', { name: '最近完成决策' });
    expect(within(latest).getByText('目标仓位已满足')).toBeVisible();
    status = 503;
    await user.click(screen.getByRole('button', { name: '刷新决策' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('旧读取记录');
    expect(within(latest).getByText('目标仓位已满足')).toBeVisible();
    current = decisionHistory(account, [decisionRecord(0, 'submitted')]);
    current.context = 'new-context';
    status = 200;
    await user.click(screen.getByRole('button', { name: '刷新决策' }));
    await waitFor(() =>
      expect(within(latest).getByRole('heading', { name: '已提交订单' })).toBeVisible(),
    );
    expect(screen.queryByText('目标仓位已满足')).not.toBeInTheDocument();
  });
  it('withdraws all cached records on forbidden access instead of retaining source evidence', async () => {
    const account = accountFixture();
    const report = decisionHistory(account, [decisionRecord()]);
    let status = 200;
    const { user } = setup(async () => response(report, status), account);
    const latest = await screen.findByRole('article', { name: '最近完成决策' });
    expect(within(latest).getByText('目标仓位已满足')).toBeVisible();
    status = 403;
    await user.click(screen.getByRole('button', { name: '刷新决策' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('不允许展示');
    expect(screen.queryByText('本次无需下单')).not.toBeInTheDocument();
    expect(screen.queryByText(report.items[0].source.observation_id)).not.toBeInTheDocument();
  });
  it('refreshes completed results every minute at an unchanged financial revision', async () => {
    vi.useFakeTimers();
    const account = accountFixture();
    let report = decisionHistory(account);
    let requests = 0;
    setup(async () => {
      requests++;
      return response(report);
    }, account);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(screen.getByText(/尚无已完成的消费结果/)).toBeVisible();
    report = decisionHistory(account, [decisionRecord()]);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(screen.getByText('本次无需下单')).toBeVisible();
    expect(requests).toBe(2);
    expect(account.revision).toBe(3);
  });
  it('cancels the old identity request and never renders its late result after account switch', async () => {
    const one = accountFixture();
    const two = accountFixture('fixture-second');
    two.currency = 'USD';
    two.rules.currency = 'USD';
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let oldSignal: AbortSignal | undefined;
    const { select } = setup(async (input, init) => {
      if (String(input).includes(one.id)) {
        oldSignal = init?.signal as AbortSignal;
        await held;
        return response(decisionHistory(one, [decisionRecord()]));
      }
      return response(decisionHistory(two));
    }, one);
    await waitFor(() => expect(oldSignal).toBeDefined());
    select(two);
    expect(await screen.findByText(/尚无已完成的消费结果/)).toBeVisible();
    expect(oldSignal!.aborted).toBe(true);
    await act(async () => {
      release();
      await held;
    });
    expect(screen.queryByText('目标仓位已满足')).not.toBeInTheDocument();
  });
  it('updates the current result at one minute while retaining an already paged historical waterline', async () => {
    vi.useFakeTimers();
    const account = accountFixture();
    const first = decisionHistory(account, [decisionRecord()]);
    first.next_cursor = 'page-two';
    const second = decisionHistory(account, [decisionRecord(1)]);
    second.watermarks = first.watermarks;
    let head = first;
    setup(async (input) => response(String(input).includes('cursor=') ? second : head), account);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    fireEvent.click(screen.getByText('展开已完成决策历史 · 已读取 1 条'));
    fireEvent.click(screen.getByRole('button', { name: '再加载 10 条决策' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(screen.getByText('展开已完成决策历史 · 已读取 2 条')).toBeVisible();
    head = decisionHistory(account, [decisionRecord(-1, 'submitted')]);
    head.checked_at = '2026-09-22T12:00:00Z';
    head.context = 'new-head';
    head.watermarks.receipt_sequence = 2;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    const latest = screen.getByRole('article', { name: '最近完成决策' });
    expect(within(latest).getByRole('heading', { name: '已提交订单' })).toBeVisible();
    expect(screen.getByText('展开已完成决策历史 · 已读取 2 条')).toBeVisible();
    expect(screen.getByText(/历史列表仍保持原固定水位/)).toBeVisible();
    expect(screen.getByText(first.items[0].source.observation_id)).toBeInTheDocument();
    expect(account.revision).toBe(3);
  });
  it('withdraws cached history and the current result when a paginated request becomes forbidden', async () => {
    const account = accountFixture();
    const first = decisionHistory(account, [decisionRecord()]);
    first.next_cursor = 'page-two';
    const { user } = setup(
      async (input) => response(first, String(input).includes('cursor=') ? 403 : 200),
      account,
    );
    await screen.findByText('本次无需下单');
    await user.click(screen.getByText('展开已完成决策历史 · 已读取 1 条'));
    await user.click(screen.getByRole('button', { name: '再加载 10 条决策' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('不允许展示');
    expect(screen.queryByRole('article', { name: '最近完成决策' })).not.toBeInTheDocument();
    expect(screen.queryByText(first.items[0].source.observation_id)).not.toBeInTheDocument();
  });
  it('cancels an in-flight append on account switch without mixing fixed history', async () => {
    const one = accountFixture();
    const two = accountFixture('fixture-second');
    const first = decisionHistory(one, [decisionRecord()]);
    first.next_cursor = 'page-two';
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let pageSignal: AbortSignal | undefined;
    const { select, user } = setup(async (input, init) => {
      if (String(input).includes('cursor=')) {
        pageSignal = init?.signal as AbortSignal;
        await held;
        const next = decisionHistory(one, [decisionRecord(1)]);
        return response(next);
      }
      return response(String(input).includes(one.id) ? first : decisionHistory(two));
    }, one);
    await screen.findByText('本次无需下单');
    await user.click(screen.getByText('展开已完成决策历史 · 已读取 1 条'));
    fireEvent.click(screen.getByRole('button', { name: '再加载 10 条决策' }));
    await waitFor(() => expect(pageSignal).toBeDefined());
    select(two);
    expect(await screen.findByText(/尚无已完成的消费结果/)).toBeVisible();
    expect(pageSignal!.aborted).toBe(true);
    await act(async () => {
      release();
      await held;
    });
    expect(screen.queryByText('展开已完成决策历史 · 已读取 2 条')).not.toBeInTheDocument();
  });
});
