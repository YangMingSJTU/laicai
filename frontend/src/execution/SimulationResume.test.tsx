import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SimulationWorkspace } from './SimulationWorkspace';
import { ResumeControl } from './ResumeControl';
import { accountFixture, accountService, resumeFixture } from './accounts.test-support';
vi.mock('./SimulationReadiness', () => ({
  SimulationReadiness: () => <div>真实模式数据门槛</div>,
}));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
  window.history.replaceState({}, '', '/');
});
function paused(id = 'fixture-account-1') {
  const account = accountFixture(id);
  account.desired_state = 'paused';
  account.orders = account.orders.filter((o) => o.status !== 'pending');
  account.order_count = account.orders.length;
  account.frozen_cash = '0';
  account.available_cash = account.cash;
  return account;
}
function setup(service = accountService([paused()])) {
  window.history.replaceState({}, '', '/?page=simulation&simulation_scope=fixture');
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <SimulationWorkspace onBack={() => {}} />
    </QueryClientProvider>,
  );
  return { service, client, user: userEvent.setup() };
}
async function check(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: '检查恢复条件' }));
  await screen.findByText('本次恢复条件已通过，尚未恢复运行。');
}
describe('same-page resume checks', () => {
  it('keeps created distinct from paused and separately confirms its first activation', async () => {
    const account = accountFixture();
    Object.assign(account, {
      desired_state: 'created',
      revision: 0,
      order_count: 0,
      orders: [],
      positions: [],
      events: [],
      source_context: [],
      cash: account.initial_cash,
      available_cash: account.initial_cash,
      frozen_cash: '0',
      fees: '0',
    });
    const { service, user } = setup(accountService([account]));
    expect(await screen.findByText('已创建 · 尚未启用')).toBeVisible();
    expect(screen.queryByRole('button', { name: '暂停账户' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '检查恢复条件' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '检查启用条件' }));
    await screen.findByText('本次启用条件已通过，尚未启用运行。');
    expect(service.calls.some((c) => c.method !== 'GET')).toBe(false);
    await user.click(screen.getByRole('button', { name: '继续启用' }));
    expect(
      screen.getByText(/独立基准按本次已确认方案提交首笔模拟订单，尚不代表成交/),
    ).toBeVisible();
    await user.click(screen.getByRole('button', { name: '确认启用运行' }));
    expect(await screen.findByText('期望运行', { exact: true })).toBeVisible();
    const writes = service.calls.filter((c) => c.method === 'POST');
    expect(writes).toHaveLength(1);
    expect(writes[0].url).toContain('/resume?scope=fixture');
    expect(writes[0].body).toMatchObject({ expected_revision: 0, confirmed: true });
    expect(service.state.items[0].orders).toEqual([]);
  });
  it('checks first, separately confirms, preserves financial facts and registers waiting work', async () => {
    const { service, user } = setup();
    await check(user);
    expect(service.calls.some((c) => c.method !== 'GET')).toBe(false);
    expect(screen.queryByRole('button', { name: '确认恢复运行' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '继续恢复' }));
    expect(screen.getByText(/恢复只登记后续决策窗口，不立即下单/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: '确认恢复运行' }));
    expect(screen.queryByRole('group', { name: '确认恢复运行' })).not.toBeInTheDocument();
    expect(await screen.findByText('期望运行', { exact: true })).toBeVisible();
    expect(await screen.findByText('等待后台检查')).toBeVisible();
    expect(screen.getByText('尚未扫描')).toBeVisible();
    expect(screen.getByText(/尚不能据此确认后台正在运行/)).toBeVisible();
    expect(screen.getAllByText('89,990.00')).toHaveLength(2);
    const write = service.calls.find((c) => c.method === 'POST')!;
    expect(write.url).toContain('/fixture-account-1/resume?scope=fixture');
    expect(write.body).toEqual({
      expected_revision: 3,
      idempotency_key: expect.any(String),
      confirmed: true,
      check_id: 'e'.repeat(64),
    });
    expect(service.state.items[0]).toMatchObject({
      revision: 4,
      cash: '89990',
      frozen_cash: '0',
      order_count: 1,
    });
  });
  it('shows pending-order blockers without any confirmation or state write', async () => {
    const account = accountFixture();
    account.desired_state = 'paused';
    const { service, user } = setup(accountService([account]));
    await user.click(await screen.findByRole('button', { name: '检查恢复条件' }));
    expect(await screen.findByText('暂不能恢复运行')).toBeVisible();
    expect(screen.getByText('有未确认订单或未解决问题，原有冻结资金继续保留。')).toBeVisible();
    expect(screen.getByText('RESUME_ACCOUNT_UNSETTLED')).toBeVisible();
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
    expect(service.calls.some((c) => c.method !== 'GET')).toBe(false);
    expect(screen.getByText('84,990.00')).toBeVisible();
  });
  it('keeps failed checks closed rather than retaining a prior green result', async () => {
    const { service, user } = setup();
    await check(user);
    service.state.failResumeCheck = true;
    await user.click(screen.getByRole('button', { name: '重新检查恢复条件' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('暂时无法读取');
    expect(screen.queryByText('本次恢复条件已通过，尚未恢复运行。')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
  });
  it('requires unarchive first and never offers recovery after permanent stop', async () => {
    const account = paused();
    account.archived = true;
    const { user } = setup(accountService([account]));
    await user.click(screen.getByRole('checkbox', { name: '显示已归档' }));
    expect(await screen.findByText('请先取消归档，再检查恢复条件。')).toBeVisible();
    expect(screen.queryByRole('button', { name: '检查恢复条件' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '永久停止' }));
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    expect(await screen.findByText('已永久停止 · 已归档')).toBeVisible();
    expect(screen.queryByRole('button', { name: '检查恢复条件' })).not.toBeInTheDocument();
  });
  it('invalidates passed checks on refresh and account revision change', async () => {
    const { service, user, client } = setup();
    await check(user);
    await user.click(screen.getByRole('button', { name: '刷新账户' }));
    expect(await screen.findByRole('button', { name: '检查恢复条件' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
    await check(user);
    act(() => {
      client.setQueryData(['service', 'simulation-account', 'fixture', 'fixture-account-1'], {
        account: { ...service.state.items[0], revision: 4 },
        readEpoch: 2,
      });
    });
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole('button', { name: '检查恢复条件' })).toBeEnabled();
  });
  it('cannot reuse a passed check after a revision conflict', async () => {
    const { service, user } = setup();
    await check(user);
    service.state.conflict = true;
    await user.click(screen.getByRole('button', { name: '继续恢复' }));
    await user.click(screen.getByRole('button', { name: '确认恢复运行' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('账户状态已变化');
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '确认恢复运行' })).not.toBeInTheDocument();
    expect(service.calls.filter((c) => c.method === 'POST')).toHaveLength(1);
    expect(screen.getByText('已暂停')).toBeVisible();
  });
  it('discards a late passed check after another control starts', async () => {
    const { service, user } = setup();
    let release!: () => void;
    service.state.checkPending = new Promise<void>((resolve) => {
      release = resolve;
    });
    await user.click(await screen.findByRole('button', { name: '检查恢复条件' }));
    await user.click(screen.getByRole('button', { name: '永久停止' }));
    await act(async () => {
      release();
    });
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '暂不操作' }));
    expect(screen.getByRole('button', { name: '检查恢复条件' })).toBeEnabled();
  });
  it('does not deliver a delayed check to another account or scope', async () => {
    const second = paused('fixture-account-2');
    second.name = '第二账户';
    const { service, user } = setup(accountService([paused(), second]));
    let release!: () => void;
    service.state.checkPending = new Promise<void>((resolve) => {
      release = resolve;
    });
    await user.click(await screen.findByRole('button', { name: '检查恢复条件' }));
    await user.selectOptions(screen.getByRole('combobox'), second.id);
    await act(async () => {
      release();
    });
    expect(await screen.findByRole('heading', { name: '第二账户' })).toBeVisible();
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
    await check(user);
    act(() => {
      window.history.pushState({}, '', '/?page=simulation');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
    expect(await screen.findByText('尚无实验账户')).toBeVisible();
  });
  it('shows missing decision registration without claiming a worker is online', async () => {
    setup(accountService([accountFixture()]));
    expect(await screen.findByText('期望运行')).toBeVisible();
    expect(await screen.findByText('尚未登记')).toBeVisible();
    expect(screen.getByText(/账户状态本身不代表会自动产生订单/)).toBeVisible();
    expect(screen.queryByText('运行中')).not.toBeInTheDocument();
  });
  it.each([
    { state: 'paused' as const, archived: false, label: '已暂停' },
    { state: 'stopped' as const, archived: false, label: '已永久停止' },
    { state: 'paused' as const, archived: true, label: '已归档' },
  ])(
    'explains that $label accounts cannot submit from a retained waiting window',
    async ({ state, archived, label }) => {
      const account = paused();
      const first = resumeFixture(account).first_decision!;
      account.desired_state = state;
      account.archived = archived;
      account.decision_schedule = {
        epoch: 'original-epoch',
        status: 'waiting',
        reason_code: null,
        successor_reason_code: null,
        decision_close: first.closes_at,
        window_start: first.window_start,
        window_end: first.window_end,
        opens_at: first.opens_at,
        last_checked_at: null,
        next_check_at: first.window_start,
        order_id: null,
      };
      const original = structuredClone(account.decision_schedule);
      const { user, service } = setup(accountService([account]));
      if (archived) await user.click(screen.getByRole('checkbox', { name: '显示已归档' }));
      expect(
        await screen.findByText(`账户${label}，已登记窗口不会产生新订单；锁定订单仍按原流程确认。`),
      ).toBeVisible();
      expect(screen.getByText('等待后台检查')).toBeVisible();
      expect(
        screen.queryByText('窗口已登记，等待后台检查；尚不能据此确认后台正在运行。'),
      ).not.toBeInTheDocument();
      expect(service.state.items[0].decision_schedule).toEqual(original);
      expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    },
  );
  it.each(['waiting_input', 'submitted', 'no_trade', 'missed', 'blocked', 'superseded'] as const)(
    'renders explicit persisted schedule outcome %s',
    async (status) => {
      const account = paused();
      const first = resumeFixture(account).first_decision!;
      account.decision_schedule = {
        epoch: 'epoch',
        status,
        reason_code: 'EXPLICIT_REASON',
        successor_reason_code: null,
        decision_close: first.closes_at,
        window_start: first.window_start,
        window_end: first.window_end,
        opens_at: first.opens_at,
        last_checked_at: '2026-09-20T08:00:00Z',
        next_check_at: null,
        order_id: status === 'submitted' ? 'fixture-decision-order' : null,
      };
      const { user } = setup(accountService([account]));
      await user.click(await screen.findByText('查看登记与处理依据'));
      expect(screen.getByText('EXPLICIT_REASON')).toBeVisible();
      expect(screen.getByText('暂无计划')).toBeVisible();
      expect(screen.queryByText('尚未扫描')).not.toBeInTheDocument();
    },
  );
});
describe('monotonic resume expiry', () => {
  function control(lifetime = 1000) {
    const account = paused();
    const report = resumeFixture(account);
    report.valid_until = new Date(Date.parse(report.checked_at) + lifetime).toISOString();
    const onResume = vi.fn();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(report))),
    );
    render(<ResumeControl account={account} scope="fixture" onResume={onResume} />);
    return { onResume, report };
  }
  it('expires the open confirmation with a monotonic timer', async () => {
    vi.useFakeTimers();
    const { onResume } = control();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '检查恢复条件' }));
    });
    fireEvent.click(screen.getByRole('button', { name: '继续恢复' }));
    expect(screen.getByRole('group', { name: '确认恢复运行' })).toBeVisible();
    await act(async () => {
      vi.advanceTimersByTime(1001);
    });
    expect(screen.getByText(/恢复检查已过期/)).toBeVisible();
    expect(screen.queryByRole('group', { name: '确认恢复运行' })).not.toBeInTheDocument();
    expect(onResume).not.toHaveBeenCalled();
  });
  it('rejects a response whose expiry exceeds the original first close', async () => {
    const { report, onResume } = control();
    report.first_decision!.closes_at = new Date(Date.parse(report.checked_at) + 500).toISOString();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '检查恢复条件' }));
    });
    expect(screen.getByRole('alert')).toHaveTextContent('有效期校验');
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
    expect(onResume).not.toHaveBeenCalled();
  });
  it('includes request latency and rejects a response that already expired', async () => {
    const monotonic = vi.spyOn(performance, 'now').mockReturnValue(0);
    const { onResume, report } = control();
    vi.stubGlobal('fetch', async () => {
      monotonic.mockReturnValue(1001);
      return new Response(JSON.stringify(report));
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '检查恢复条件' }));
    });
    expect(screen.getByText(/恢复检查已过期/)).toBeVisible();
    expect(screen.queryByRole('button', { name: '继续恢复' })).not.toBeInTheDocument();
    expect(onResume).not.toHaveBeenCalled();
  });
  it('rechecks time at final click even before an overdue timer fires', async () => {
    const monotonic = vi.spyOn(performance, 'now').mockReturnValue(0);
    const { onResume } = control();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '检查恢复条件' }));
    });
    fireEvent.click(screen.getByRole('button', { name: '继续恢复' }));
    monotonic.mockReturnValue(1001);
    fireEvent.click(screen.getByRole('button', { name: '确认恢复运行' }));
    expect(screen.getByText(/恢复检查已过期/)).toBeVisible();
    expect(onResume).not.toHaveBeenCalled();
  });
});
