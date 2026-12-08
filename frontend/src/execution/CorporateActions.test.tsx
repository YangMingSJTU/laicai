import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CorporateActions } from './CorporateActions';
import { SimulationWorkspace } from './SimulationWorkspace';
import { accountFixture } from './accounts.test-support';
import { corporateAction, corporateReport, corporateService } from './corporate-test-support';
vi.mock('./SimulationReadiness', () => ({
  SimulationReadiness: () => <div>真实模式数据门槛</div>,
}));
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, '', '/');
});
function setup(service = corporateService(), workspace = false) {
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
        <CorporateActions
          key={`${account.id}:${account.data_mode}:${version}`}
          account={account}
          scope={account.data_mode}
          readVersion={version}
        />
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
const area = () => within(screen.getByRole('region', { name: '公司行动' }));
describe('same-page corporate action card', () => {
  it('uses independent sibling keys for valuation and corporate projections', async () => {
    const warnings = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      setup(corporateService(), true);
      await screen.findByText('应收已确认');
      expect(screen.getByRole('region', { name: '资产估值' })).toBeVisible();
      expect(screen.getByRole('region', { name: '公司行动' })).toBeVisible();
      expect(
        warnings.mock.calls.some((args) =>
          args.some((value) => String(value).includes('same key')),
        ),
      ).toBe(false);
    } finally {
      warnings.mockRestore();
    }
  });
  it('shows accrued balances and inline three-stage evidence without treating them as cash', async () => {
    const { user } = setup();
    expect(await screen.findByText('应收已确认')).toBeVisible();
    expect(
      within(screen.getByText('未到账应收').closest('div')!).getByText('100.00'),
    ).toBeVisible();
    expect(within(screen.getByText('预提税应付').closest('div')!).getByText('10.00')).toBeVisible();
    expect(screen.getByText(/交易费用不包含分红预提税/)).toBeVisible();
    await user.click(screen.getByText('展开分红阶段与依据'));
    expect(screen.getByText('1,000 份')).toBeVisible();
    expect(screen.getByText('除息应收 / 预提税')).toBeVisible();
    expect(screen.getByText('实际入账 尚未发生')).toBeVisible();
    expect(screen.getByText('TEST:corporate-source')).toBeVisible();
    expect(screen.queryByText(/累计收益|单位净值|基准收益/)).not.toBeInTheDocument();
  });
  it('keeps unbooked dividend amounts unavailable instead of zero', async () => {
    const service = corporateService();
    const account = service.state.items[0];
    service.corporate.reports.set(
      account.id,
      corporateReport(account, [corporateAction(account, 'scheduled', 'future-action')]),
    );
    setup(service);
    expect(await screen.findByText('计划尚未入账')).toBeVisible();
    expect(
      screen.getByText('剩余税前应收 尚未入账 · 剩余预提税应付 尚未入账 · 净额到账 尚未入账'),
    ).toBeVisible();
  });
  it('distinguishes paid net cash and withholding from transaction fees', async () => {
    const service = corporateService();
    const a = service.state.items[0];
    const report = corporateReport(a, [corporateAction(a, 'paid', 'paid-one')]);
    report.totals = {
      receivables: '0',
      payables: '0',
      gross_dividend_accrued: '100',
      dividend_tax_accrued: '10',
      net_dividend_paid: '90',
      dividend_tax_paid: '10',
    };
    service.corporate.reports.set(a.id, report);
    const { user } = setup(service);
    expect(await screen.findByText('分红已到账')).toBeVisible();
    expect(screen.getByText('90.00', { selector: 'dd' })).toBeVisible();
    await user.click(screen.getByText('展开累计核算与覆盖说明'));
    expect(screen.getByText('累计已扣分红税')).toBeVisible();
    expect(a.fees).toBe('10');
  });
  it('shows split quantity and unchanged total cost in the same card', async () => {
    const service = corporateService();
    const a = service.state.items[0];
    service.corporate.reports.set(
      a.id,
      corporateReport(a, [corporateAction(a, 'split', 'split-one')]),
    );
    const { user } = setup(service);
    expect(await screen.findByText('份额已调整')).toBeVisible();
    expect(screen.getByText('数量 1,000 份 → 2,000 份 · 比例 2（新 / 旧）')).toBeVisible();
    await user.click(screen.getByText('展开拆合股详情与依据'));
    expect(screen.getAllByText('10,010.00')).toHaveLength(2);
    expect(screen.getByText('只改变份额，不改变总成本；不视为买卖或收益。')).toBeVisible();
  });
  it('formats large fractional quantities and sub-one ratios exactly', async () => {
    const service = corporateService();
    const a = service.state.items[0];
    const item = corporateAction(a, 'split', 'split-one');
    item.split!.ratio = '0.999999999999999999';
    item.split!.quantity_after = '9007199254740993.123456789012';
    item.split!.fractional_status = 'unsupported';
    item.financial_stage = 'blocked';
    item.reason_code = 'ACTION_FRACTIONAL_UNSUPPORTED';
    service.corporate.reports.set(a.id, corporateReport(a, [item]));
    const { user } = setup(service);
    expect(await screen.findByText('合股')).toBeVisible();
    expect(screen.getByText(/9,007,199,254,740,993.123456789012 份/)).toBeVisible();
    await user.click(screen.getByText('展开拆合股详情与依据'));
    expect(screen.getByText('暂不支持；保留精确份额，不补造现金')).toBeVisible();
  });
  it('does not treat empty unknown coverage as proof of no actions', async () => {
    const service = corporateService();
    const a = service.state.items[0];
    const report = corporateReport(a, []);
    report.coverage = {
      status: 'unknown',
      covered_from: null,
      covered_through: null,
      reason_code: 'COVERAGE_UNPROVEN',
    };
    service.corporate.reports.set(a.id, report);
    setup(service);
    expect(
      await screen.findByText('尚无可展示行动；覆盖未通过，不能认定没有分红或拆合股。'),
    ).toBeVisible();
    expect(screen.queryByText('本次已核验覆盖内没有公司行动记录。')).not.toBeInTheDocument();
  });
  it('retains booked accrual when payment is blocked and shows unknown reason codes safely', async () => {
    const service = corporateService();
    const item = service.corporate.reports.get(service.state.items[0].id)!.items[0];
    item.financial_stage = 'blocked';
    item.reason_code = 'FUTURE_ACTION_CODE';
    setup(service);
    expect(await screen.findByText('处理被阻断')).toBeVisible();
    expect(screen.getByText('FUTURE_ACTION_CODE')).toBeVisible();
    expect(screen.getByText(/税前应收 100.00/)).toBeVisible();
  });
  it('keeps current cash, fees, orders and valuation available on independent failure', async () => {
    const service = corporateService();
    service.corporate.fail = true;
    setup(service, true);
    expect(await screen.findByText('公司行动读取失败')).toBeVisible();
    expect(screen.getByText('89,990.00')).toBeVisible();
    expect(screen.getByText('部分成交 · 余量取消')).toBeVisible();
    expect(screen.getByRole('region', { name: '资产估值' })).toBeVisible();
    expect(screen.getByText('累计交易费用')).toBeVisible();
  });
  it('hides previous action amounts on refresh failure', async () => {
    const { service, user } = setup();
    await screen.findByText('应收已确认');
    service.corporate.fail = true;
    await user.click(screen.getByRole('button', { name: '刷新公司行动' }));
    expect(await screen.findByText('公司行动读取失败')).toBeVisible();
    expect(screen.queryByText('100.00', { selector: 'dd' })).not.toBeInTheDocument();
    service.corporate.fail = false;
    await user.click(screen.getByRole('button', { name: '重新读取公司行动' }));
    expect(await screen.findByText('应收已确认')).toBeVisible();
  });
  it('isolates late account responses by account identity and revision', async () => {
    const a = accountFixture();
    const b = accountFixture('fixture-account-2');
    b.instrument_id = 'TEST:SECOND';
    const service = corporateService([a, b]);
    let release!: () => void;
    service.corporate.pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const { change } = setup(service);
    expect(screen.getByText('正在读取对应账户版本的公司行动…')).toBeVisible();
    service.corporate.pending = null;
    const other = service.corporate.reports.get(b.id)!;
    other.totals.receivables = '7654321';
    change(b);
    expect(await screen.findByText('7,654,321.00')).toBeVisible();
    await act(async () => release());
    expect(
      within(screen.getByText('未到账应收').closest('div')!).queryByText('100.00'),
    ).not.toBeInTheDocument();
    b.revision = 4;
    change(b, 1);
    expect(
      await screen.findByText('账户版本已变化，请先刷新上方账户，再读取公司行动。'),
    ).toBeVisible();
    expect(screen.queryByText('7,654,321.00')).not.toBeInTheDocument();
  });
  it('switches scope without reusing fixture claims', async () => {
    const { change, service } = setup();
    await screen.findByText('应收已确认');
    const real = {
      ...service.state.items[0],
      data_mode: 'real' as const,
      instrument_id: 'XSHG:510300',
    };
    change(real);
    expect(await screen.findByText('公司行动读取失败')).toBeVisible();
    expect(screen.queryByText('应收已确认')).not.toBeInTheDocument();
  });
  it('unmounts the old projection during an account refresh and reads the new generation', async () => {
    const { service, user } = setup(corporateService(), true);
    await screen.findByText('应收已确认');
    const initialReads = service.calls.filter((call) =>
      call.url.includes('/corporate-actions'),
    ).length;
    await user.click(screen.getByRole('button', { name: '刷新账户' }));
    await waitFor(() =>
      expect(
        service.calls.filter((call) => call.url.includes('/corporate-actions')).length,
      ).toBeGreaterThan(initialReads),
    );
    expect(await area().findByText('应收已确认')).toBeVisible();
  });
  it('expands long history locally without a new route or mutation request', async () => {
    const service = corporateService();
    const a = service.state.items[0];
    service.corporate.reports.set(
      a.id,
      corporateReport(
        a,
        Array.from({ length: 8 }, (_, i) => corporateAction(a, 'scheduled', `future-${i}`)),
      ),
    );
    const { user } = setup(service);
    expect(await screen.findAllByText('计划尚未入账')).toHaveLength(5);
    await user.click(screen.getByRole('button', { name: '展开更多公司行动' }));
    expect(screen.getAllByText('计划尚未入账')).toHaveLength(8);
    expect(service.calls.every((call) => call.method === 'GET')).toBe(true);
    expect(window.location.search).toBe('?page=simulation&simulation_scope=fixture');
  });
});
