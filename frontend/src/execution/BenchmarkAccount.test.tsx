import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BenchmarkAccount } from './BenchmarkAccount';
import { SimulationWorkspace } from './SimulationWorkspace';
import { accountFixture } from './accounts.test-support';
import { benchmarkReport, benchmarkService } from './benchmark-test-support';
import type { BenchmarkPair } from './benchmark-api';

vi.mock('./SimulationReadiness', () => ({
  SimulationReadiness: () => <div>真实模式数据门槛</div>,
}));
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});
function setup(service = benchmarkService(), workspace = false) {
  vi.stubGlobal('fetch', service.fetch);
  window.history.replaceState({}, '', '/?page=simulation&simulation_scope=fixture');
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const content = (account = service.state.items[0], version = 0) => (
    <QueryClientProvider client={client}>
      {workspace ? (
        <SimulationWorkspace onBack={() => {}} />
      ) : (
        <BenchmarkAccount account={account} scope={account.data_mode} readVersion={version} />
      )}
    </QueryClientProvider>
  );
  const view = render(content());
  return {
    ...view,
    service,
    client,
    user: userEvent.setup(),
    change: (account = service.state.items[0], version = 0) =>
      view.rerender(content(account, version)),
  };
}
const area = () => within(screen.getByRole('region', { name: '独立基准账户' }));
const pair = (service: ReturnType<typeof benchmarkService>, id = service.state.items[0].id) =>
  service.benchmark.reports.get(id)!.pair as BenchmarkPair;
describe('independent benchmark account card', () => {
  it('shows only independent ledger figures and expands the fixed plan in place', async () => {
    const { user, service } = setup();
    expect(await screen.findByText('80,160.00')).toBeVisible();
    expect(area().getByText('其中可用 80,160.00')).toBeVisible();
    expect(area().queryByText(/可用.*包含冻结/)).not.toBeInTheDocument();
    expect(area().getByText('400', { exact: true })).toBeVisible();
    expect(area().getByText(/不等待策略看多信号/)).toBeVisible();
    expect(area().queryByRole('img')).not.toBeInTheDocument();
    expect(area().queryByRole('link')).not.toBeInTheDocument();
    expect(area().queryByRole('button', { name: /暂停|停止|恢复|归档/ })).not.toBeInTheDocument();
    await user.click(area().getByText('展开基准订单与固定建仓计划'));
    expect(area().getByText('200 / 700')).toBeVisible();
    expect(area().getByText('120', { exact: true })).toBeVisible();
    expect(area().getByText('只用于事前计划，不是成交价。')).toBeVisible();
    expect(area().getByText('确认处理完成')).toBeVisible();
    expect(area().getByText('首单手续费 / 交易税')).toBeVisible();
    await user.click(area().getByText('展开基准成本与公司行动'));
    expect(area().getByText('180.00', { exact: true })).toBeVisible();
    expect(area().getByText(/交易费用不包含分红预提税/)).toBeVisible();
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(window.location.search).toBe('?page=simulation&simulation_scope=fixture');
  });
  it('keeps missing baseline empty rather than creating zero balances', async () => {
    const service = benchmarkService();
    const account = service.state.items[0];
    service.benchmark.reports.set(account.id, {
      ...benchmarkReport(account),
      status: 'not_configured',
      pair: null,
    });
    setup(service);
    expect(await screen.findByText('此账户未预先建立独立基准')).toBeVisible();
    expect(area().getByText(/不能根据后来价格事后补造基准/)).toBeVisible();
    expect(area().queryByText('0.00')).not.toBeInTheDocument();
    expect(area().queryByText('基准现金')).not.toBeInTheDocument();
  });
  it('shows pending frozen cash and explicit waiting-evidence timing', async () => {
    const service = benchmarkService();
    const baseline = pair(service).account;
    Object.assign(baseline, {
      cash: '100000',
      available_cash: '10000',
      frozen_cash: '90000',
      positions: [],
      fees: '0',
    });
    Object.assign(baseline.orders[0], {
      status: 'pending',
      filled_quantity: '0',
      fees: '0',
      reason: 'missing_execution_evidence',
      confirmation: {
        status: 'waiting_evidence',
        reason_code: 'EXECUTION_EVIDENCE_MISSING',
        attempt: 0,
        next_attempt_at: '2026-09-22T09:15:00Z',
        updated_at: '2026-09-22T09:00:00Z',
      },
    });
    const { user } = setup(service);
    expect(await screen.findByText('待证据确认 · 冻结保留', { selector: 'span' })).toBeVisible();
    expect(
      within(area().getByText('基准冻结资金').closest('div')!).getByText('90,000.00'),
    ).toBeVisible();
    expect(area().getByText('当前独立账本无持仓')).toBeVisible();
    await user.click(area().getByText('展开基准订单与固定建仓计划'));
    expect(area().getByText('EXECUTION_EVIDENCE_MISSING')).toBeVisible();
    expect(area().getByText(/09:15:00 UTC/)).toBeVisible();
    expect(area().getByText(/不据此推断 Worker 当前在线/)).toBeVisible();
  });
  it('explains guard evidence wait even while the first order is still accepted', async () => {
    const service = benchmarkService();
    pair(service).account.orders[0].status = 'accepted';
    pair(service).account.orders[0].confirmation!.status = 'waiting_evidence';
    pair(service).account.orders[0].confirmation!.reason_code = 'CORPORATE_EVIDENCE_MISSING';
    const { user } = setup(service);
    expect(await screen.findByText(/后台仍在等待原执行证据/)).toBeVisible();
    await user.click(area().getByText('展开基准订单与固定建仓计划'));
    expect(area().getByText('CORPORATE_EVIDENCE_MISSING')).toBeVisible();
  });
  it('shows loading without old or invented figures', async () => {
    const service = benchmarkService();
    let release!: () => void;
    service.benchmark.pending = new Promise<void>((done) => {
      release = done;
    });
    setup(service);
    expect(area().getByText('正在读取对应账户版本的独立基准…')).toBeVisible();
    expect(area().queryByText('0.00')).not.toBeInTheDocument();
    await act(async () => {
      release();
    });
    expect(await screen.findByText('80,160.00')).toBeVisible();
  });
  it('refresh failure hides stale balances and supports a local retry', async () => {
    const { service, user } = setup();
    await screen.findByText('80,160.00');
    service.benchmark.fail = true;
    await user.click(area().getByRole('button', { name: '刷新独立基准' }));
    expect(await screen.findByText('独立基准读取失败')).toBeVisible();
    expect(area().queryByText('80,160.00')).not.toBeInTheDocument();
    service.benchmark.fail = false;
    await user.click(area().getByRole('button', { name: '重新读取独立基准' }));
    expect(await screen.findByText('80,160.00')).toBeVisible();
  });
  it('fails only this card on identity or revision mismatch', async () => {
    const service = benchmarkService();
    service.benchmark.reports.get(service.state.items[0].id)!.current_revision += 1;
    setup(service, true);
    expect(await screen.findByText('独立基准读取失败')).toBeVisible();
    expect(area().getByText(/请先刷新上方账户/)).toBeVisible();
    expect(screen.getByText('89,990.00')).toBeVisible();
    expect(screen.getByRole('region', { name: '订单与执行' })).toBeVisible();
  });
  it('retains exact decimal display above JavaScript safe integer precision', async () => {
    const account = { ...accountFixture(), initial_cash: '9007199254740993.01' };
    const service = benchmarkService([account]);
    Object.assign(pair(service).account, {
      cash: account.initial_cash,
      available_cash: '9007199254740993',
      frozen_cash: '0.01',
    });
    setup(service);
    await screen.findByText('基准现金');
    expect(
      within(area().getByText('基准现金').closest('div')!).getByText('9,007,199,254,740,993.01'),
    ).toBeVisible();
  });
  it('keeps benchmark independent when the strategy is stopped or archived', async () => {
    const account = { ...accountFixture(), desired_state: 'stopped' as const, archived: true };
    setup(benchmarkService([account]));
    expect(await screen.findByText('80,160.00')).toBeVisible();
    expect(area().queryByRole('button', { name: /暂停|停止|归档|恢复/ })).not.toBeInTheDocument();
  });
  it('isolates late reads across account and scope changes', async () => {
    const first = accountFixture();
    const second = accountFixture('fixture-second');
    second.name = '第二账户';
    const service = benchmarkService([first, second]);
    let release!: () => void;
    service.benchmark.pending = new Promise<void>((done) => {
      release = done;
    });
    const { user } = setup(service, true);
    await waitFor(() =>
      expect(service.calls.some((call) => call.url.includes(`${first.id}/benchmark`))).toBe(true),
    );
    service.benchmark.pending = null;
    service.benchmark.reports.set(second.id, {
      ...benchmarkReport(second),
      status: 'not_configured',
      pair: null,
    });
    await user.selectOptions(screen.getByRole('combobox'), second.id);
    expect(await screen.findByText('此账户未预先建立独立基准')).toBeVisible();
    await act(async () => {
      release();
    });
    expect(area().queryByText('80,160.00')).not.toBeInTheDocument();
    act(() => {
      window.history.pushState({}, '', '/?page=simulation');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(await screen.findByText('尚无实验账户')).toBeVisible();
    expect(screen.queryByRole('region', { name: '独立基准账户' })).not.toBeInTheDocument();
  });
  it('binds refresh, revision and state hash to independent query identities', async () => {
    const { service, change } = setup();
    await screen.findByText('80,160.00');
    const account = { ...service.state.items[0], revision: 4, state_hash: 'e'.repeat(64) };
    service.benchmark.reports.set(account.id, {
      ...benchmarkReport(account),
      status: 'not_configured',
      pair: null,
    });
    change(account, 1);
    expect(await screen.findByText('此账户未预先建立独立基准')).toBeVisible();
    expect(area().queryByText('80,160.00')).not.toBeInTheDocument();
    expect(service.calls.filter((call) => call.url.includes('/benchmark'))).toHaveLength(2);
  });
  it('does not restore an old benchmark read after an accepted strategy command', async () => {
    const service = benchmarkService();
    let release!: () => void;
    service.benchmark.pending = new Promise<void>((done) => {
      release = done;
    });
    const { user } = setup(service, true);
    await waitFor(() =>
      expect(service.calls.some((call) => call.url.includes('/benchmark'))).toBe(true),
    );
    await user.click(screen.getByRole('button', { name: '暂停账户' }));
    service.benchmark.pending = null;
    const updated = { ...service.state.items[0], revision: 4 };
    service.benchmark.reports.set(updated.id, {
      ...benchmarkReport(updated),
      status: 'not_configured',
      pair: null,
    });
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    expect(await screen.findByText('已暂停')).toBeVisible();
    expect(await screen.findByText('此账户未预先建立独立基准')).toBeVisible();
    await act(async () => {
      release();
    });
    expect(area().queryByText('80,160.00')).not.toBeInTheDocument();
  });
  it('places the card after orders and before valuation with distinct sibling keys', async () => {
    const warnings = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      setup(benchmarkService(), true);
      await screen.findByText('80,160.00');
      const orders = screen.getByRole('region', { name: '订单与执行' });
      const baseline = screen.getByRole('region', { name: '独立基准账户' });
      const valuation = screen.getByRole('region', { name: '资产估值' });
      expect(
        orders.compareDocumentPosition(baseline) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(
        baseline.compareDocumentPosition(valuation) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(
        warnings.mock.calls.some((args) =>
          args.some((value) => String(value).includes('same key')),
        ),
      ).toBe(false);
    } finally {
      warnings.mockRestore();
    }
  });
});
