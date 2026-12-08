/** Synthetic zero-state contracts; no actual source or lifecycle permission. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { accountFixture } from './accounts.test-support';
import { benchmarkReport } from './benchmark-test-support';
import { parseBenchmark } from './benchmark-api';
import { BenchmarkAccount } from './BenchmarkAccount';
import { AccountComparison } from './AccountComparison';

afterEach(() => vi.unstubAllGlobals());
function fixture() {
  const account = accountFixture();
  account.desired_state = 'created';
  account.revision = 0;
  account.order_count = 0;
  account.orders = [];
  account.positions = [];
  account.events = [];
  account.source_context = [];
  account.cash = account.available_cash = account.initial_cash;
  account.frozen_cash = account.fees = '0';
  const report = benchmarkReport(account);
  if (report.status !== 'linked') throw new Error('Explicit linked fixture required');
  report.pair.plan = null;
  Object.assign(report.pair.account, {
    revision: 0,
    cash: account.initial_cash,
    available_cash: account.initial_cash,
    frozen_cash: '0',
    fees: '0',
    orders: [],
    positions: [],
    corporate: { receivables: '0', payables: '0', net_dividend_paid: '0', dividend_tax_paid: '0' },
  });
  return { account, report };
}
describe('unstarted independent benchmark', () => {
  it('compares equal exact capital across different decimal representations', () => {
    const { account, report } = fixture();
    account.initial_cash = '100000.00';
    report.pair.account.initial_cash = '100000.000';
    report.pair.account.cash = '100000';
    report.pair.account.available_cash = '100000.0';
    expect(parseBenchmark(report, account, 'fixture')).toBe(report);
  });
  it.each(['created', 'running', 'paused'] as const)(
    'uses its own zero state instead of an external %s label',
    (state) => {
      const { account, report } = fixture();
      account.desired_state = state;
      expect(parseBenchmark(report, account, 'fixture')).toBe(report);
    },
  );
  it.each(['revision', 'orders', 'positions', 'fees', 'frozen', 'cash', 'corporate'])(
    'rejects null plan with noninitial %s',
    (field) => {
      const { account, report } = fixture();
      const b = report.pair.account;
      if (field === 'revision') b.revision = 1;
      else if (field === 'orders') b.orders = benchmarkReport(account).pair!.account.orders;
      else if (field === 'positions')
        b.positions = [{ instrument_id: account.instrument_id, quantity: '100', cost: '1000' }];
      else if (field === 'fees') b.fees = '0.01';
      else if (field === 'frozen') b.frozen_cash = '1';
      else if (field === 'cash') b.cash = '99999';
      else b.corporate.net_dividend_paid = '0.01';
      expect(() => parseBenchmark(report, account, 'fixture')).toThrow();
    },
  );
  it('keeps a populated plan strict when its first order is missing', () => {
    const { account } = fixture();
    const report = benchmarkReport(account);
    if (report.status !== 'linked') throw new Error();
    report.pair.account.orders = [];
    expect(() => parseBenchmark(report, account, 'fixture')).toThrow();
  });
  it.each(['baseline', 'comparison'])(
    'shows explicit unstarted %s without manufactured return or report reads',
    async (view) => {
      const { account, report } = fixture();
      const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(report)));
      vi.stubGlobal('fetch', fetch);
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      render(
        <QueryClientProvider client={client}>
          {view === 'baseline' ? (
            <BenchmarkAccount account={account} scope="fixture" />
          ) : (
            <AccountComparison account={account} scope="fixture" />
          )}
        </QueryClientProvider>,
      );
      await screen.findByText(
        view === 'baseline' ? '独立基准已创建，尚未开始' : /独立基准尚未开始，暂无可显示的比较收益/,
      );
      expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
      expect(fetch).toHaveBeenCalledTimes(1);
      expect(String(fetch.mock.calls[0][0])).toContain('/benchmark?scope=fixture');
    },
  );
});
