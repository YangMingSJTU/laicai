import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AccountValuation } from './AccountValuation';
import { SimulationWorkspace } from './SimulationWorkspace';
import { accountFixture } from './accounts.test-support';
import {
  incompleteReport,
  valuationPage,
  valuationReport,
  valuationService,
} from './valuation.test-support';
vi.mock('./SimulationReadiness', () => ({
  SimulationReadiness: () => <div>真实模式数据门槛</div>,
}));
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});
function setup(service = valuationService(), workspace = false) {
  vi.stubGlobal('fetch', service.fetch);
  window.history.replaceState({}, '', '/?page=simulation&simulation_scope=fixture');
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const content = (account = service.state.items[0]) => (
    <QueryClientProvider client={client}>
      {workspace ? (
        <SimulationWorkspace onBack={() => {}} />
      ) : (
        <AccountValuation account={account} scope={account.data_mode} />
      )}
    </QueryClientProvider>
  );
  const view = render(content());
  return {
    ...view,
    service,
    client,
    user: userEvent.setup(),
    change: (account = service.state.items[0]) => view.rerender(content(account)),
  };
}
const area = () => within(screen.getByRole('region', { name: '资产估值' }));
describe('independent asset valuation card', () => {
  it('separates report components, timestamps, source and old revision without deriving returns', async () => {
    setup();
    expect(await screen.findByText('100,580.00')).toBeVisible();
    expect(screen.getAllByText('10,500.00')[0]).toBeVisible();
    expect(
      screen.getByText('报告依据账户版本 r2；上方当前账本为 r3，两者不是同一时点的金额。'),
    ).toBeVisible();
    expect(screen.getByText('TEST:valuation-close/v1')).toBeVisible();
    expect(screen.getByText('证据获知截止')).toBeVisible();
    expect(screen.queryByText(/累计收益|单位净值|超额收益|基准收益/)).not.toBeInTheDocument();
    expect(screen.queryByText('1.0058')).not.toBeInTheDocument();
  });
  it('preserves Decimal precision through the shared formatter', async () => {
    const service = valuationService();
    const report = service.valuation.pages.get('fixture-account-1')![0].items[0];
    report.components.equity = '999999999999999999.015';
    report.components.cash = '999999999999999999.01';
    report.positions[0].quantity = '9007199254740993.123456789012';
    const { user } = setup(service);
    expect(await screen.findByText('999,999,999,999,999,999.02')).toBeVisible();
    await user.click(screen.getByText('展开报告持仓与价格依据'));
    expect(screen.getByText('9,007,199,254,740,993.123456789012 份')).toBeVisible();
  });
  it('shows missing price and incomplete reasons without inventing zero equity', async () => {
    const service = valuationService();
    const a = service.state.items[0];
    service.valuation.pages.set(a.id, [valuationPage(a, [incompleteReport(a)])]);
    const { user } = setup(service);
    expect(await screen.findByText('估值不完整')).toBeVisible();
    expect(screen.getByText('报告不完整，暂不可得')).toBeVisible();
    expect(screen.getByText('VALUATION_PRICE_MISSING · TEST:ACCOUNT')).toBeVisible();
    expect(screen.getAllByText('89,990.00')[0]).toBeVisible();
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
    await user.click(screen.getByText('展开报告持仓与价格依据'));
    expect(screen.getByText('缺失，未以零替代')).toBeVisible();
    expect(screen.getAllByText('—')).toHaveLength(3);
  });
  it('distinguishes empty/blocked background jobs from zero-valued assets', async () => {
    const service = valuationService();
    const a = service.state.items[0];
    const page = valuationPage(a, []);
    page.job = {
      status: 'blocked',
      reason_code: 'VALUATION_SOURCE_UNAPPROVED',
      last_checked_at: null,
      next_check_at: null,
    };
    service.valuation.pages.set(a.id, [page]);
    setup(service);
    expect(await screen.findByText('尚无报告，后台估值已阻断')).toBeVisible();
    expect(screen.getByText('VALUATION_SOURCE_UNAPPROVED')).toBeVisible();
    expect(screen.queryByText('0.00')).not.toBeInTheDocument();
  });
  it('retains a known price receipt without exposing an incomplete market total', async () => {
    const service = valuationService();
    const a = service.state.items[0];
    const report = incompleteReport(a);
    const priced = valuationReport(a);
    report.sources = priced.sources;
    report.positions[0].unit_price = '10.5';
    report.positions[0].source_ref = priced.positions[0].source_ref;
    service.valuation.pages.set(a.id, [valuationPage(a, [report])]);
    const { user } = setup(service);
    expect(await screen.findByText('估值不完整')).toBeVisible();
    await user.click(screen.getByText('展开报告持仓与价格依据'));
    expect(screen.getByText('10.5')).toBeVisible();
    expect(screen.queryByText('10,500.00')).not.toBeInTheDocument();
    expect(screen.queryByText('估值报告读取失败')).not.toBeInTheDocument();
    expect(screen.getAllByText('—')).toHaveLength(3);
  });
  it('does not hide current account cash when the independent report fails', async () => {
    const service = valuationService();
    service.valuation.fail = true;
    setup(service, true);
    expect(await screen.findByText('估值报告读取失败')).toBeVisible();
    expect(screen.getByText('89,990.00')).toBeVisible();
    expect(screen.getByText('84,990.00')).toBeVisible();
    expect(screen.getByText('部分成交 · 余量取消')).toBeVisible();
  });
  it('hides a previous report after refresh failure and recovers only from a new read', async () => {
    const { service, user } = setup();
    await screen.findByText('100,580.00');
    service.valuation.fail = true;
    await user.click(screen.getByRole('button', { name: '刷新估值报告' }));
    expect(await screen.findByText('估值报告读取失败')).toBeVisible();
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
    service.valuation.fail = false;
    await user.click(screen.getByRole('button', { name: '重新读取报告' }));
    expect(await screen.findByText('100,580.00')).toBeVisible();
  });
  it('loads a fixed report set and switches history inside the same card', async () => {
    const service = valuationService();
    const a = service.state.items[0];
    const first = valuationReport(a);
    const old = incompleteReport(a);
    old.account_revision = 1;
    old.as_of = '2026-09-20T08:00:00Z';
    const page = valuationPage(a, [first]);
    page.has_more = true;
    page.next_cursor = 'fixture-page-1';
    service.valuation.pages.set(a.id, [
      page,
      { ...valuationPage(a, [old]), latest_report_id: first.report_id },
    ]);
    const { user } = setup(service);
    await screen.findByText('100,580.00');
    await user.click(screen.getByText('展开历史估值报告 · 已载入 1 份'));
    expect(screen.getByText(/并非全部历史/)).toBeVisible();
    await user.click(screen.getByRole('button', { name: '加载更多历史报告' }));
    expect(await screen.findByText('展开历史估值报告 · 已载入 2 份')).toBeVisible();
    await user.click(await screen.findByRole('button', { name: /r1 · 不完整/ }));
    expect(screen.getByText('历史固定报告 · CNY')).toBeVisible();
    expect(screen.getByText('估值不完整')).toBeVisible();
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(service.calls.at(-1)?.url).toContain('cursor=fixture-page-1');
    expect(window.location.search).toContain('page=simulation');
  });
  it('hides amounts if a later page changes the fixed latest report identity', async () => {
    const service = valuationService();
    const a = service.state.items[0];
    const first = valuationPage(a);
    first.has_more = true;
    first.next_cursor = 'fixture-page-1';
    service.valuation.pages.set(a.id, [first, valuationPage(a, [incompleteReport(a)])]);
    const { user } = setup(service);
    await screen.findByText('100,580.00');
    await user.click(screen.getByText('展开历史估值报告 · 已载入 1 份'));
    await user.click(screen.getByRole('button', { name: '加载更多历史报告' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('未通过账户、来源或版本校验');
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
  });
  it('requests an account refresh rather than showing a newer-revision report', async () => {
    const service = valuationService();
    service.valuation.pages.get('fixture-account-1')![0].current_revision = 4;
    setup(service);
    expect(await screen.findByRole('alert')).toHaveTextContent('请先刷新上方账户');
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
  });
  it('isolates late report responses after account or scope changes', async () => {
    const first = accountFixture();
    const second = accountFixture('fixture-account-2');
    second.name = '第二账户';
    const service = valuationService([first, second]);
    let release!: () => void;
    service.valuation.pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { user } = setup(service, true);
    await waitFor(() =>
      expect(
        service.calls.some((call) => call.url.includes('fixture-account-1/valuation-reports')),
      ).toBe(true),
    );
    service.valuation.pending = null;
    service.valuation.pages.set(second.id, [valuationPage(second, [])]);
    await user.selectOptions(screen.getByRole('combobox'), second.id);
    expect(await screen.findByText('尚无固定估值报告')).toBeVisible();
    await act(async () => {
      release();
    });
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
    act(() => {
      window.history.pushState({}, '', '/?page=simulation');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(await screen.findByText('尚无实验账户')).toBeVisible();
    expect(screen.queryByRole('region', { name: '资产估值' })).not.toBeInTheDocument();
  });
  it('drops in-flight report reads on an accepted account write', async () => {
    const service = valuationService();
    let release!: () => void;
    service.valuation.pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { user } = setup(service, true);
    await waitFor(() =>
      expect(service.calls.some((call) => call.url.includes('/valuation-reports'))).toBe(true),
    );
    await user.click(screen.getByRole('button', { name: '暂停账户' }));
    service.valuation.pending = null;
    service.valuation.pages.set('fixture-account-1', [
      { ...valuationPage(service.state.items[0], []), current_revision: 4 },
    ]);
    await user.click(screen.getByRole('button', { name: '确认操作' }));
    expect(await screen.findByText('已暂停')).toBeVisible();
    expect(await screen.findByText('尚无固定估值报告')).toBeVisible();
    await act(async () => {
      release();
    });
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
  });
  it('binds query identity to the current account revision', async () => {
    const { service, change } = setup();
    await screen.findByText('100,580.00');
    let release!: () => void;
    service.valuation.pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    service.state.items[0] = { ...service.state.items[0], revision: 4 };
    service.valuation.pages.set('fixture-account-1', [valuationPage(service.state.items[0], [])]);
    change();
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
    await act(async () => {
      release();
    });
    expect(await screen.findByText('尚无固定估值报告')).toBeVisible();
  });
  it('ignores extra future performance fields rather than exposing premature metrics', async () => {
    const service = valuationService();
    Object.assign(service.valuation.pages.get('fixture-account-1')![0].items[0], {
      nav: '1.0058',
      return: '0.0058',
      benchmark: '1.0001',
    });
    setup(service);
    await screen.findByText('100,580.00');
    expect(area().queryByText('1.0058')).not.toBeInTheDocument();
    expect(area().queryByText('0.0058')).not.toBeInTheDocument();
    expect(area().queryByText('1.0001')).not.toBeInTheDocument();
  });
  it('has a distinct initial loading state without seeded amounts', async () => {
    const service = valuationService();
    let release!: () => void;
    service.valuation.pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    setup(service);
    expect(screen.getByText('正在读取固定估值报告…')).toBeVisible();
    expect(screen.queryByText('100,580.00')).not.toBeInTheDocument();
    await act(async () => {
      release();
    });
    expect(await screen.findByText('100,580.00')).toBeVisible();
  });
});
