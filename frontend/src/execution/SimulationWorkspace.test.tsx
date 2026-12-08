import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SimulationWorkspace } from './SimulationWorkspace';
import {
  accountFixture,
  accountList,
  accountService,
  registeredAccountFixture,
} from './accounts.test-support';
import { parseAccount, parseAccounts } from './accounts-api';
vi.mock('./SimulationReadiness', () => ({
  SimulationReadiness: () => <section>自动数据门槛区块</section>,
}));
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});
function setup(service = accountService(), fixture = true, extraQuery = '') {
  window.history.replaceState(
    {},
    '',
    (fixture ? '/?page=simulation&simulation_scope=fixture' : '/?page=simulation') + extraQuery,
  );
  vi.stubGlobal('fetch', service.fetch);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <SimulationWorkspace onBack={() => {}} />
    </QueryClientProvider>,
  );
  return { ...view, service, client };
}
describe('account workspace', () => {
  it('shows real blocked empty and readiness by default without fixture numbers', async () => {
    setup(accountService(), false);
    expect(await screen.findByText('尚无实验账户')).toBeVisible();
    expect(screen.getByText('自动数据门槛区块')).toBeVisible();
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(screen.queryByText(/TEST 隔离验收账户/)).not.toBeInTheDocument();
  });
  it('labels fixture mode above partial/pending facts and does not invent NAV', async () => {
    setup();
    expect(await screen.findByText('89,990.00')).toBeVisible();
    expect(screen.getByText('84,990.00')).toBeVisible();
    expect(screen.getByText(/TEST 隔离验收账户/)).toBeVisible();
    expect(screen.getByText('部分成交 · 余量取消')).toBeVisible();
    expect(screen.getByText('待证据确认')).toBeVisible();
    expect(screen.getByText(/资金仍占用/)).toBeVisible();
    expect(screen.queryByText('1.0000')).not.toBeInTheDocument();
    expect(screen.queryByText('自动数据门槛区块')).not.toBeInTheDocument();
  });
  it.each(['accepted', 'pending'] as const)(
    'keeps the stopped confirmation warning prominent for an %s order without clearing funds',
    async (status) => {
      const account = accountFixture();
      const order = account.orders[1];
      order.status = status;
      order.confirmation = {
        status: 'failed',
        reason_code: 'CONFIRMATION_FAILED',
        attempt: 3,
        next_attempt_at: null,
        updated_at: account.checked_at,
      };
      setup(accountService([account]));
      const card = await screen.findByRole('article', { name: `订单 ${order.id}` });
      expect(within(card).getByRole('alert')).toHaveTextContent(
        '自动确认已停止，需要排查后台确认任务',
      );
      expect(within(card).getByRole('alert')).toHaveTextContent('资金仍占用');
      expect(within(card).getByText('5,000.00')).toBeVisible();
      expect(within(card).queryByText('已全部成交')).not.toBeInTheDocument();
      expect(within(card).queryByText('已取消', { exact: true })).not.toBeInTheDocument();
      expect(account.frozen_cash).toBe('5000');
      expect(account.events).toHaveLength(2);
    },
  );
  it('does not call an active confirmation retry stopped or warn for an already final order', async () => {
    const account = accountFixture();
    account.orders[0].confirmation = {
      status: 'failed',
      reason_code: 'CONFIRMATION_FAILED',
      attempt: 3,
      next_attempt_at: null,
      updated_at: account.checked_at,
    };
    account.orders[1].confirmation!.status = 'failed';
    setup(accountService([account]));
    await screen.findByText('89,990.00');
    expect(screen.queryByText(/自动确认已停止，需要排查后台确认任务/)).not.toBeInTheDocument();
  });
  it('switches frozen algorithms and publication versions without leaking currency or revision labels', async () => {
    const cny = accountFixture();
    cny.strategy_release.version = 2;
    const usd = accountFixture('fixture-usd');
    usd.name = '动量观察 · USD隔离验收';
    usd.release_id = 'fixture-usd-release';
    usd.strategy_release = {
      ...usd.strategy_release,
      id: usd.release_id,
      algorithm_id: 'price-momentum',
      version: 4,
      config_hash: '3'.repeat(64),
      code_hash: '4'.repeat(64),
    };
    usd.revision = 19;
    usd.currency = 'USD';
    usd.rules.currency = 'USD';
    usd.cash = '1234';
    usd.available_cash = '1000';
    usd.frozen_cash = '234';
    usd.instrument_id = 'TEST:USD';
    for (const item of [...usd.positions, ...usd.orders]) item.instrument_id = usd.instrument_id;
    for (const event of usd.events)
      if (event.instrument_id) event.instrument_id = usd.instrument_id;
    const service = accountService([cny, usd]);
    setup(service);
    expect(await screen.findByText('冻结策略：双均线趋势 · 发布 v2')).toBeVisible();
    const user = userEvent.setup();
    await user.click(screen.getByText('查看费用、执行约束与版本标识'));
    expect(screen.getByText('策略发布时间')).toBeVisible();
    expect(screen.getByText(cny.strategy_release.config_hash)).toBeVisible();
    expect(screen.getByText(cny.strategy_release.code_hash)).toBeVisible();
    expect(screen.getByText('账户对象修订号')).toBeVisible();
    expect(screen.getByText(/两者不是同一版本/)).toBeVisible();
    const cnyTarget = new URL(
      screen.getByRole('link', { name: '查看策略' }).getAttribute('href')!,
      window.location.href,
    );
    expect(Object.fromEntries(cnyTarget.searchParams)).toEqual({
      page: 'strategies',
      strategy_from: 'simulation',
      simulation_scope: 'fixture',
      release: cny.release_id,
      release_scope: 'fixture',
      release_instrument: cny.instrument_id,
    });
    await user.selectOptions(screen.getByRole('combobox'), usd.id);
    expect(await screen.findByText('冻结策略：价格动量 · 发布 v4')).toBeVisible();
    expect(screen.queryByText('冻结策略：双均线趋势 · 发布 v2')).not.toBeInTheDocument();
    const summary = within(screen.getByRole('region', { name: usd.name }));
    expect(summary.getByText('USD')).toBeVisible();
    expect(summary.queryByText('CNY')).not.toBeInTheDocument();
    expect(summary.getByText('1,234.00')).toBeVisible();
    expect(summary.queryByText('89,990.00')).not.toBeInTheDocument();
    await user.click(screen.getByText('查看费用、执行约束与版本标识'));
    expect(screen.getByText(usd.strategy_release.config_hash)).toBeVisible();
    expect(screen.queryByText(cny.strategy_release.config_hash)).not.toBeInTheDocument();
    const revisionLabel = screen.getByText('账户对象修订号');
    expect(revisionLabel.parentElement).toHaveTextContent('19');
    const usdTarget = new URL(
      screen.getByRole('link', { name: '查看策略' }).getAttribute('href')!,
      window.location.href,
    );
    const current = new URLSearchParams(window.location.search);
    expect(Object.fromEntries(usdTarget.searchParams)).toEqual({
      ...Object.fromEntries(current),
      page: 'strategies',
      strategy_from: 'simulation',
      release: usd.release_id,
      release_scope: 'fixture',
      release_instrument: usd.instrument_id,
    });
  });
  it('preserves canonical account, archive and list context in the exact strategy version link', async () => {
    const id = 'b1234567-1234-1234-1234-123456789abc';
    const account = accountFixture(id);
    account.release_id = '10000000-0000-4000-8000-000000000001';
    account.strategy_release.id = account.release_id;
    const service = accountService([account]);
    const list = await service
      .fetch('/api/v1/simulations/accounts?scope=fixture&include_archived=true')
      .then((response) => response.json());
    setup(
      service,
      true,
      `&account=${id}&include_archived=1&accounts_context=${encodeURIComponent(list.context)}`,
    );
    await screen.findByText('89,990.00');
    const target = new URL(
      screen.getByRole('link', { name: '查看策略' }).getAttribute('href')!,
      window.location.href,
    );
    expect(Object.fromEntries(target.searchParams)).toEqual({
      page: 'strategies',
      strategy_from: 'simulation',
      simulation_scope: 'fixture',
      account: id,
      include_archived: '1',
      accounts_context: list.context,
      release: account.release_id,
      release_scope: 'fixture',
      release_instrument: account.instrument_id,
    });
  });
  it('has explicit loading and fixture empty states', async () => {
    const service = accountService([]);
    setup(service);
    expect(screen.getByText('正在读取账户列表…')).toBeVisible();
    expect(await screen.findByText('尚无 TEST 验收账户')).toBeVisible();
  });
  it('expands the exact submitted registered observation on the same page with distinct revision labels', async () => {
    const account = registeredAccountFixture();
    setup(accountService([account]));
    await screen.findByText('89,990.00');
    expect(
      screen.getByText(account.source_context[0].registered_observation!.id),
    ).not.toBeVisible();
    await userEvent.setup().click(screen.getByText('展开输入快照与策略决策依据'));
    expect(screen.getByText(account.source_context[0].registered_observation!.id)).toBeVisible();
    expect(screen.getByText(account.source_context[0].observation_id)).toBeVisible();
    expect(screen.getByText('00000000-0000-4000-8000-000000000017 · 第 2 次')).toBeVisible();
    expect(screen.getByText('观察生成 / 登记时间')).toBeVisible();
    expect(screen.getByText('冻结消费证据指纹')).toBeVisible();
    expect(screen.getByText(/不是订单截止或执行日期/)).toBeVisible();
    expect(screen.getByText(/不是纯观察输出指纹/)).toBeVisible();
    expect(screen.getByText('研究实例修订号（非账户修订号）').parentElement).toHaveTextContent(
      '17',
    );
    expect(screen.getByText(/不代表当前最新观察/)).toBeVisible();
    for (const key of ['input_hash', 'result_hash', 'contract_hash'] as const)
      expect(
        screen.getByText(account.source_context[0].registered_observation![key]),
      ).toBeVisible();
    expect(window.location.search).toContain('page=simulation');
    expect(screen.queryByRole('link', { name: /注册观察/ })).not.toBeInTheDocument();
  });
  it('labels a manual source with no registered receipt instead of manufacturing a current observation', async () => {
    setup();
    await screen.findByText('89,990.00');
    await userEvent.setup().click(screen.getByText('展开输入快照与策略决策依据'));
    expect(screen.getByText('未记录注册观察；仅显示已保存的输入快照来源。')).toBeVisible();
    expect(screen.queryByText('观察输入指纹')).not.toBeInTheDocument();
    expect(screen.queryByText('研究实例修订号（非账户修订号）')).not.toBeInTheDocument();
  });
  it('rejects a malformed registered source before displaying account amounts or order provenance', async () => {
    const account = registeredAccountFixture();
    account.source_context[0].registered_observation!.input_hash = 'untrusted-private-input';
    setup(accountService([account]));
    expect(await screen.findByRole('alert')).toHaveTextContent('未显示不可信金额');
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(
      screen.queryByText(account.source_context[0].registered_observation!.id),
    ).not.toBeInTheDocument();
    expect(screen.queryByText('untrusted-private-input')).not.toBeInTheDocument();
  });
  it('shows service limitations verbatim without changing account facts', async () => {
    const a = accountFixture();
    const limitation = '资产估值与收益以各自固定报告及明确区间为准。';
    a.limitations = [limitation, '此 TEST 来源仍然仅用于隔离验收。'];
    const service = accountService([a]);
    setup(service);
    await screen.findByText('89,990.00');
    expect(screen.getByText(limitation)).toBeInTheDocument();
    expect(screen.getByText('此 TEST 来源仍然仅用于隔离验收。')).toBeInTheDocument();
    expect(service.state.items[0].limitations).toEqual([
      limitation,
      '此 TEST 来源仍然仅用于隔离验收。',
    ]);
  });
  it('shows list error instead of seeded balances', async () => {
    const service = accountService();
    service.state.failList = true;
    setup(service);
    expect(await screen.findByRole('alert')).toHaveTextContent('暂时无法读取');
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
  });
  it('does not replace incompatible history with a zero balance', async () => {
    const value = accountFixture();
    Object.assign(value, {
      health: 'incompatible',
      reason_code: 'FROZEN_ENVIRONMENT_UNAVAILABLE',
      desired_state: null,
      revision: null,
      cash: null,
      available_cash: null,
      frozen_cash: null,
      order_count: null,
    });
    const service = accountService([value]);
    service.state.failDetail = true;
    setup(service);
    expect(await screen.findByText('账户读取失败')).toBeVisible();
    expect(screen.getByRole('option', { name: /版本不可用/ })).toBeInTheDocument();
    expect(screen.queryByText('0.00')).not.toBeInTheDocument();
  });
  it('closes confirmation on acceptance, keeps navigation usable and sends revision', async () => {
    const service = accountService();
    let release!: () => void;
    service.state.pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '暂停账户' }));
    expect(screen.getByText(/已锁定或待证据确认的订单保留/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    expect(screen.queryByRole('group', { name: '确认账户操作' })).not.toBeInTheDocument();
    expect(await screen.findByText(/正在提交操作/)).toBeVisible();
    expect(screen.getByRole('combobox', { name: '查看账户' })).toBeEnabled();
    expect(service.calls.find((c) => c.method === 'POST')?.body).toMatchObject({
      state: 'paused',
      expected_revision: 3,
      confirmed: true,
    });
    expect(service.calls.find((c) => c.method === 'POST')?.url).toContain(
      '/fixture-account-1/state?scope=fixture',
    );
    release();
    expect(await screen.findByText('已暂停')).toBeVisible();
    expect(await screen.findByRole('button', { name: '检查恢复条件' })).toBeEnabled();
  });
  it('shows permanent-stop consequences and revision conflict without silent retry', async () => {
    const service = accountService();
    service.state.conflict = true;
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '永久停止' }));
    expect(screen.getByText(/停止后不能恢复运行/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('账户状态已变化');
    expect(service.calls.filter((c) => c.method === 'POST')).toHaveLength(1);
    expect(screen.getByText('期望运行')).toBeVisible();
  });
  it('withdrawal is separately confirmed and targets its order only', async () => {
    const value = accountFixture();
    value.orders[1].status = 'accepted';
    value.orders[1].can_cancel = true;
    const service = accountService([value]);
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '撤销此订单' }));
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    expect(await screen.findByText('已取消')).toBeVisible();
    expect(service.calls.find((c) => c.method === 'POST')?.url).toContain(
      '/orders/order-pending/cancel?scope=fixture',
    );
  });
  it('archive affects list visibility and can be restored inline', async () => {
    const value = accountFixture();
    value.desired_state = 'paused';
    const { service } = setup(accountService([value]));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '归档账户' }));
    expect(screen.getByText(/只改变列表可见性/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    await waitFor(() => expect(service.state.items[0].archived).toBe(true));
    await user.click(screen.getByRole('checkbox', { name: '显示已归档' }));
    await user.click(await screen.findByRole('button', { name: '取消归档' }));
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    await waitFor(() => expect(service.state.items[0].archived).toBe(false));
    expect(service.state.items[0].desired_state).toBe('paused');
  });
  it('requires pause or permanent stop before archive, including the mock API', async () => {
    const { service } = setup();
    const user = userEvent.setup();
    const archive = await screen.findByRole('button', { name: '归档账户' });
    expect(archive).toBeDisabled();
    expect(screen.getByText('请先暂停或永久停止账户，再归档。')).toBeVisible();
    await user.click(archive);
    expect(screen.queryByRole('group', { name: '确认账户操作' })).not.toBeInTheDocument();
    const response = await service.fetch(
      '/api/v1/simulations/accounts/fixture-account-1/visibility?scope=fixture',
      {
        method: 'PUT',
        body: JSON.stringify({ archived: true }),
      },
    );
    expect(response.status).toBe(409);
    expect(service.state.items[0].archived).toBe(false);
    expect(service.state.items[0].revision).toBe(3);
  });
  it('preserves large ledger amounts and all supported fractional share digits', async () => {
    const value = accountFixture();
    value.cash = '999999999999999999.01';
    value.available_cash = '999999999999994999.01';
    value.positions[0].quantity = '9007199254740993.123456789012';
    value.fees = '1.005';
    setup(accountService([value]));
    expect(await screen.findByText('999,999,999,999,999,999.01')).toBeVisible();
    expect(screen.getByText('999,999,999,999,994,999.01')).toBeVisible();
    expect(screen.getByText('9,007,199,254,740,993.123456789012 份')).toBeVisible();
    expect(screen.getByText('1.01')).toBeVisible();
    expect(screen.queryByText('1,000,000,000,000,000,000.00')).not.toBeInTheDocument();
  });
  it('rounds signed decimal ledger deltas without binary artifacts or negative zero', async () => {
    const value = accountFixture();
    value.events[0].cash = '-1.005';
    value.events[0].frozen = '-0.004';
    setup(accountService([value]));
    await screen.findByText('89,990.00');
    await userEvent.setup().click(screen.getByText('展开 2 条账本事实'));
    expect(screen.getByText(/现金 -1\.01 · 冻结 0\.00 · 数量/)).toBeVisible();
  });
  it('does not let a late pre-mutation GET overwrite the accepted account revision', async () => {
    const service = accountService();
    const original = service.fetch;
    let holdRead = false;
    let releaseRead!: () => void;
    let releaseMutation!: () => void;
    let readStarted!: () => void;
    const started = new Promise<void>((resolve) => {
      readStarted = resolve;
    });
    service.state.pending = new Promise<void>((resolve) => {
      releaseMutation = resolve;
    });
    service.fetch = async (input, init) => {
      const response = await original(input, init);
      if (
        holdRead &&
        (init?.method ?? 'GET') === 'GET' &&
        String(input).includes('/fixture-account-1?')
      ) {
        holdRead = false;
        readStarted();
        await new Promise<void>((resolve) => {
          releaseRead = resolve;
        });
      }
      return response;
    };
    const { client } = setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '暂停账户' }));
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    const queryKey = ['service', 'simulation-account', 'fixture', 'fixture-account-1'];
    holdRead = true;
    let refetch!: Promise<void>;
    await act(async () => {
      refetch = client.refetchQueries({ queryKey, exact: true });
      await started;
    });
    await act(async () => {
      releaseMutation();
    });
    expect(await screen.findByText('已暂停')).toBeVisible();
    await act(async () => {
      releaseRead();
      await refetch;
    });
    expect(screen.getByText('已暂停')).toBeVisible();
    expect(screen.queryByText('期望运行')).not.toBeInTheDocument();
    expect(client.getQueryData(queryKey)).toMatchObject({
      account: { revision: 4, desired_state: 'paused' },
      readEpoch: expect.any(Number),
    });
  });
  it('keeps a late mutation response isolated after switching to another account', async () => {
    const second = accountFixture('fixture-account-2');
    second.name = '第二账户';
    second.cash = second.available_cash = '10';
    second.frozen_cash = '0';
    const service = accountService([accountFixture(), second]);
    let release!: () => void;
    service.state.pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { client } = setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '暂停账户' }));
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    expect(screen.getByRole('combobox')).toBeEnabled();
    await user.selectOptions(screen.getByRole('combobox'), second.id);
    expect(await screen.findByRole('heading', { name: '第二账户' })).toBeVisible();
    await act(async () => {
      release();
    });
    await waitFor(() =>
      expect(
        client.getQueryData(['service', 'simulation-account', 'fixture', 'fixture-account-1']),
      ).toMatchObject({ account: { desired_state: 'paused' }, readEpoch: expect.any(Number) }),
    );
    expect(screen.getByRole('heading', { name: '第二账户' })).toBeVisible();
    expect(screen.getByText('期望运行')).toBeVisible();
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(
      client.getQueryData(['service', 'simulation-account', 'fixture', second.id]),
    ).toMatchObject({
      account: { desired_state: 'running', revision: 3, cash: '10' },
      readEpoch: expect.any(Number),
    });
  });
  it('hides failed refreshed balances without replacing them by zero', async () => {
    const { service } = setup();
    await screen.findByText('89,990.00');
    service.state.failDetail = true;
    await userEvent.setup().click(screen.getByRole('button', { name: '刷新账户' }));
    expect(await screen.findByText('账户读取失败')).toBeVisible();
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(screen.queryByText('0.00')).not.toBeInTheDocument();
  });
  it('switches account without reusing old balances', async () => {
    const second = accountFixture('fixture-account-2');
    second.name = '第二账户';
    second.cash = '10';
    const service = accountService([accountFixture(), second]);
    setup(service);
    await screen.findByText('89,990.00');
    fireEvent.change(screen.getByRole('combobox'), { target: { value: second.id } });
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: '第二账户' })).toBeVisible();
  });
  it('keeps ledger and source details in the same page', async () => {
    setup();
    const user = userEvent.setup();
    await screen.findByText('89,990.00');
    await user.click(screen.getByText('展开 2 条账本事实'));
    expect(screen.getByText('order_accepted', { selector: 'strong' })).toBeVisible();
    const order = within(screen.getByRole('article', { name: '订单 order-partial' }));
    await user.click(order.getByText('时间与执行依据'));
    expect(order.getByText('实际确认')).toBeVisible();
    expect(window.location.search).toContain('simulation_scope=fixture');
  });
  it.each([undefined, null])(
    'shows an unspecified frozen order limit for %s without changing history',
    async (quantity) => {
      const account = accountFixture();
      if (quantity !== undefined) account.rules.max_order_quantity = quantity;
      const original = structuredClone(account);
      const service = accountService([account]);
      setup(service);
      await screen.findByText('89,990.00');
      await userEvent.setup().click(screen.getByText('查看费用、执行约束与版本标识'));
      const rule = screen.getByText('单笔申报上限').closest('div')!;
      expect(within(rule).getByText('未指定')).toBeVisible();
      expect(within(rule).queryByText('0')).not.toBeInTheDocument();
      expect(service.state.items[0]).toEqual(original);
      expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    },
  );
  it('shows an explicit frozen quantity limit separately from historical liquidity facts', async () => {
    const account = accountFixture();
    account.rules.max_order_quantity = '1000000';
    const service = accountService([account]);
    setup(service);
    await screen.findByText('89,990.00');
    await userEvent.setup().click(screen.getByText('查看费用、执行约束与版本标识'));
    const rule = screen.getByText('单笔申报上限').closest('div')!;
    expect(within(rule).getByText('1000000')).toBeVisible();
    expect(screen.getByText(/不是流动性上限，也不代表成交保证/)).toBeVisible();
    expect(service.state.items[0].orders[0].liquidity_cap).toBe('1000');
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
  });
  it('clears fixture financial state on same-page scope navigation', async () => {
    setup();
    await screen.findByText('89,990.00');
    act(() => {
      window.history.pushState({}, '', '/?page=simulation');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(await screen.findByText('尚无实验账户')).toBeVisible();
  });
  it('warns that a capped list is not the complete account history', async () => {
    const service = accountService();
    const original = service.fetch;
    service.fetch = async (input, init) => {
      if (String(input).includes('/accounts?'))
        return new Response(
          JSON.stringify({ ...accountList(), has_more: true, next_cursor: 'next-page' }),
        );
      return original(input, init);
    };
    setup(service);
    expect(await screen.findByText(/并非全部历史账户/)).toBeVisible();
  });
});
describe('account API trust boundary', () => {
  it.each(['cash', 'frozen_cash', 'available_cash', 'fees', 'initial_cash'])(
    'rejects numeric rather than decimal-string %s',
    (key) => {
      const value = accountFixture() as unknown as Record<string, unknown>;
      value[key] = 0;
      expect(() => parseAccount(value, 'fixture', 'fixture-account-1')).toThrow();
    },
  );
  it.each(['real', 'fixture'])('rejects opposite mode identities under %s', (scope) => {
    const value = accountFixture();
    if (scope === 'fixture') value.instrument_id = 'XSHG:510300';
    expect(() =>
      parseAccounts(accountList([value], scope as 'real' | 'fixture'), scope as 'real' | 'fixture'),
    ).toThrow();
  });
  it('rejects wrong detail identity, coerced booleans and nested foreign positions', () => {
    expect(() => parseAccount(accountFixture(), 'fixture', 'different-id')).toThrow();
    const value = accountFixture();
    value.positions[0].instrument_id = 'XSHG:510300';
    expect(() => parseAccount(value, 'fixture', value.id)).toThrow();
    const other = accountFixture() as unknown as Record<string, unknown>;
    other.archived = 'false';
    expect(() => parseAccount(other, 'fixture', 'fixture-account-1')).toThrow();
  });
  it('rejects naive timestamps and missing valuation markers', () => {
    const value = accountFixture();
    value.orders[0].submitted_at = '2026-09-20T08:00:00';
    expect(() => parseAccount(value, 'fixture', value.id)).toThrow();
    const other = accountFixture() as unknown as Record<string, unknown>;
    delete other.valuation;
    expect(() => parseAccount(other, 'fixture', 'fixture-account-1')).toThrow();
  });
  it('rejects unknown confirmation status and stringified has_more', () => {
    const value = accountFixture();
    value.orders[0].confirmation!.status = 'pretend_success';
    expect(() => parseAccount(value, 'fixture', value.id)).toThrow();
    expect(() => parseAccounts({ ...accountList(), has_more: 'false' }, 'fixture')).toThrow();
  });
});

describe('account history navigation', () => {
  const manyAccounts = () =>
    Array.from({ length: 56 }, (_, index) => ({
      ...accountFixture(`fixture-account-${index + 1}`),
      name: `观察账户 ${index + 1}`,
    }));
  it('loads beyond50 on the same page and restores a selected direct account with the fixed context', async () => {
    const service = accountService(manyAccounts());
    const first = setup(service);
    const user = userEvent.setup();
    expect(await screen.findByRole('option', { name: '观察账户 50 · CNY' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: '观察账户 56 · CNY' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '加载更多账户' }));
    expect(await screen.findByRole('option', { name: '观察账户 56 · CNY' })).toBeInTheDocument();
    await user.selectOptions(
      screen.getByRole('combobox', { name: '查看账户' }),
      'fixture-account-56',
    );
    expect(await screen.findByRole('heading', { name: '观察账户 56' })).toBeVisible();
    const saved = new URLSearchParams(window.location.search);
    expect(saved.get('account')).toBe('fixture-account-56');
    expect(saved.get('accounts_context')).toBeTruthy();
    const context = saved.get('accounts_context')!;
    first.unmount();
    service.state.items.unshift({ ...accountFixture('newer-account'), name: '后来新增账户' });
    setup(service, true, `&account=fixture-account-56&accounts_context=${context}`);
    expect(await screen.findByRole('heading', { name: '观察账户 56' })).toBeVisible();
    expect(screen.queryByRole('option', { name: '后来新增账户 · CNY' })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: /直达账户/ })).toBeInTheDocument();
    expect(service.calls.filter((entry) => entry.url.includes('/accounts?')).at(-1)?.url).toContain(
      `context=${context}`,
    );
    expect(service.calls.every((entry) => entry.method === 'GET')).toBe(true);
  });
  it('restores archived selection and filter from a direct link', async () => {
    const archived = accountFixture('archived-account');
    archived.archived = true;
    archived.desired_state = 'paused';
    archived.name = '归档观察账户';
    setup(
      accountService([accountFixture(), archived]),
      true,
      '&account=archived-account&include_archived=1',
    );
    expect(await screen.findByRole('heading', { name: '归档观察账户' })).toBeVisible();
    expect(screen.getByRole('checkbox', { name: '显示已归档' })).toBeChecked();
    expect(screen.getByText('已暂停 · 已归档')).toBeVisible();
  });
  it('does not silently replace a missing direct account with the first available account', async () => {
    const service = accountService();
    setup(service, true, '&account=missing-account');
    expect(await screen.findByText('账户读取失败')).toBeVisible();
    expect(screen.getByText(/找不到此账户/)).toBeVisible();
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    expect(service.calls.some((entry) => /\/fixture-account-1\?/.test(entry.url))).toBe(false);
  });
  it('shows malformed direct account links explicitly without a detail probe', async () => {
    const service = accountService();
    setup(service, true, '&account=');
    expect(await screen.findByText(/账户链接无效/)).toBeVisible();
    expect(service.calls.every((entry) => entry.url.includes('/accounts?'))).toBe(true);
    expect(screen.queryByText('89,990.00')).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('combobox', { name: '查看账户' })).toBeEnabled());
    await userEvent
      .setup()
      .selectOptions(screen.getByRole('combobox', { name: '查看账户' }), 'fixture-account-1');
    expect(await screen.findByText('89,990.00')).toBeVisible();
    expect(screen.queryByText(/账户链接无效/)).not.toBeInTheDocument();
  });
  it('clears an invalid restored context only when the user refreshes the list', async () => {
    const service = accountService();
    setup(service, true, '&accounts_context=unknown-context');
    expect(await screen.findByRole('alert')).toHaveTextContent('上下文无效');
    expect(window.location.search).toContain('accounts_context=');
    await userEvent.setup().click(screen.getByRole('button', { name: '刷新账户列表' }));
    expect(await screen.findByText('89,990.00')).toBeVisible();
    expect(window.location.search).not.toContain('accounts_context=');
  });
  it('makes membership changes explicit without continuing stale controls', async () => {
    const service = accountService(manyAccounts());
    setup(service);
    const user = userEvent.setup();
    await screen.findByText('89,990.00');
    service.state.items[0].archived = true;
    await user.click(screen.getByRole('button', { name: '加载更多账户' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('列表成员已变化');
    expect(screen.getByRole('combobox', { name: '查看账户' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: '永久停止' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '刷新账户列表' }));
    expect(await screen.findByRole('heading', { name: '观察账户 2' })).toBeVisible();
  });
  it('drops context on filter changes and after accepted lifecycle writes', async () => {
    const service = accountService(manyAccounts());
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '加载更多账户' }));
    expect(window.location.search).toContain('accounts_context=');
    await user.click(screen.getByRole('checkbox', { name: '显示已归档' }));
    await screen.findByText('89,990.00');
    expect(window.location.search).toContain('include_archived=1');
    expect(window.location.search).not.toContain('accounts_context=');
    await user.click(screen.getByRole('button', { name: '加载更多账户' }));
    expect(window.location.search).toContain('accounts_context=');
    await user.click(screen.getByRole('button', { name: '暂停账户' }));
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    expect(await screen.findByText('已暂停')).toBeVisible();
    expect(window.location.search).not.toContain('accounts_context=');
    const lastList = service.calls.filter((entry) => entry.url.includes('/accounts?')).at(-1)!;
    expect(new URL(lastList.url).searchParams.has('context')).toBe(false);
    expect(screen.queryByRole('option', { name: '观察账户 56 · CNY' })).not.toBeInTheDocument();
  });
  it('restores same-scope account selection after browser history navigation', async () => {
    const second = accountFixture('second-account');
    second.name = '第二个直达账户';
    setup(accountService([accountFixture(), second]));
    await screen.findByText('89,990.00');
    act(() => {
      window.history.pushState(
        {},
        '',
        '/?page=simulation&simulation_scope=fixture&account=second-account&include_archived=1',
      );
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(await screen.findByRole('heading', { name: '第二个直达账户' })).toBeVisible();
    expect(screen.getByRole('checkbox', { name: '显示已归档' })).toBeChecked();
  });
  it('retains the selected account and expanded ledger on a transient next-page failure', async () => {
    const service = accountService(manyAccounts());
    const original = service.fetch;
    let failNext = true;
    service.fetch = async (input, init) => {
      if (String(input).includes('cursor=') && failNext) return new Response('{}', { status: 503 });
      return original(input, init);
    };
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByText('展开 2 条账本事实'));
    await user.click(screen.getByRole('button', { name: '加载更多账户' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('已读取的账户不受影响');
    expect(screen.getByText('89,990.00')).toBeVisible();
    expect(screen.getByText('order_accepted', { selector: 'strong' })).toBeVisible();
    expect(screen.getByRole('button', { name: '永久停止' })).toBeEnabled();
    failNext = false;
    await user.click(screen.getByRole('button', { name: '重试加载更多' }));
    expect(await screen.findByRole('option', { name: '观察账户 56 · CNY' })).toBeInTheDocument();
    expect(screen.getByText('order_accepted', { selector: 'strong' })).toBeVisible();
  });
  it('does not let a late next page overwrite a newer account selection in the URL', async () => {
    const service = accountService(manyAccounts());
    const original = service.fetch;
    let release!: () => void;
    service.fetch = async (input, init) => {
      if (String(input).includes('cursor='))
        await new Promise<void>((done) => {
          release = done;
        });
      return original(input, init);
    };
    setup(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: '加载更多账户' }));
    await user.selectOptions(
      screen.getByRole('combobox', { name: '查看账户' }),
      'fixture-account-2',
    );
    expect(await screen.findByRole('heading', { name: '观察账户 2' })).toBeVisible();
    await act(async () => release());
    await screen.findByRole('option', { name: '观察账户 56 · CNY' });
    expect(new URLSearchParams(window.location.search).get('account')).toBe('fixture-account-2');
    expect(screen.getByRole('heading', { name: '观察账户 2' })).toBeVisible();
  });
});
