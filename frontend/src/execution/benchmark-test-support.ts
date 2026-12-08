import type { AccountDetail } from './accounts-api';
import type { BenchmarkReport } from './benchmark-api';
import { accountFixture, accountService } from './accounts.test-support';

export function benchmarkReport(account = accountFixture()): BenchmarkReport {
  return {
    contract: 'account-benchmark/v1',
    strategy_account_id: account.id,
    instrument_id: account.instrument_id,
    currency: account.currency,
    data_mode: 'fixture',
    current_revision: account.revision!,
    current_state_hash: account.state_hash,
    checked_at: '2026-09-22T09:00:00.000001Z',
    status: 'linked',
    pair: {
      id: '1'.repeat(64),
      created_at: account.created_at,
      policy: {
        kind: 'independent_buy_and_hold',
        residual: 'retain_cash_no_retry',
        dividends: 'cash_no_reinvestment',
        strategy_lifecycle: 'independent',
      },
      plan: {
        submitted_at: '2026-09-20T08:00:00.000002Z',
        opens_at: '2026-09-21T01:30:00Z',
        closes_at: '2026-09-21T07:00:00Z',
        quantity: '700',
        budget: '90000',
        reference_close: '120',
        history_volume: '2000',
      },
      account: {
        id: `baseline:${account.id}`,
        binding_hash: 'c'.repeat(64),
        revision: 6,
        state_hash: 'd'.repeat(64),
        initial_cash: account.initial_cash,
        cash: '80160',
        available_cash: '80160',
        frozen_cash: '0',
        fees: '20',
        positions: [{ instrument_id: account.instrument_id, quantity: '400', cost: '20020' }],
        orders: [
          {
            id: `baseline-order:${account.id}`,
            status: 'partial_cancelled',
            quantity: '700',
            filled_quantity: '200',
            fees: '20',
            tax: '0',
            opens_at: '2026-09-21T01:30:00Z',
            closes_at: '2026-09-21T07:00:00Z',
            reason: 'budget_or_liquidity_limit',
            confirmation: {
              status: 'succeeded',
              reason_code: null,
              attempt: 1,
              next_attempt_at: null,
              updated_at: '2026-09-21T07:00:01Z',
            },
          },
        ],
        corporate: {
          receivables: '0',
          payables: '0',
          net_dividend_paid: '180',
          dividend_tax_paid: '20',
        },
      },
    },
  };
}
export function benchmarkService(accounts: AccountDetail[] = [accountFixture()]) {
  const service = accountService(accounts);
  const baseFetch = service.fetch;
  const state = {
    reports: new Map(accounts.map((account) => [account.id, benchmarkReport(account)])),
    fail: false,
    pending: null as Promise<void> | null,
  };
  service.fetch = async (input, init) => {
    const url = new URL(String(input), 'http://localhost');
    if (!/^\/api\/v1\/simulations\/accounts\/[^/]+\/benchmark$/.test(url.pathname))
      return baseFetch(input, init);
    service.calls.push({ url: url.toString(), method: init?.method ?? 'GET', body: null });
    if ((init?.method ?? 'GET') !== 'GET') return new Response('{}', { status: 405 });
    const id = decodeURIComponent(url.pathname.split('/accounts/')[1].split('/')[0]);
    const report = state.reports.get(id);
    const response = new Response(JSON.stringify(report ?? {}), {
      status: state.fail || !report ? 503 : 200,
      headers: { 'Content-Type': 'application/json' },
    });
    if (state.pending) await state.pending;
    return response;
  };
  return { ...service, benchmark: state };
}
