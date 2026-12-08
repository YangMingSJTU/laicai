import type { AccountDetail } from './accounts-api';
import { accountFixture, accountService } from './accounts.test-support';
import type { ValuationReport, ValuationReports } from './valuation-api';

export function valuationReport(account = accountFixture(), id = '1'.repeat(64)): ValuationReport {
  return {
    report_id: id,
    contract: 'account-valuation/v1',
    account_id: account.id,
    instrument_id: account.instrument_id,
    currency: account.currency,
    data_mode: 'fixture',
    account_revision: Math.max(0, account.revision! - 1),
    account_state_hash: 'c'.repeat(64),
    binding_hash: account.binding_hash,
    as_of: '2026-09-20T09:00:00Z',
    known_at: '2026-09-20T09:02:00Z',
    published_at: '2026-09-20T09:03:00Z',
    status: 'complete',
    components: {
      cash: '89990',
      frozen_cash: '0',
      available_cash: '89990',
      fees: '10',
      held_market_value: '10500',
      receivables: '100',
      payables: '10',
      equity: '100580',
    },
    positions: [
      {
        instrument_id: account.instrument_id,
        quantity: '1000',
        cost: '10010',
        unit_price: '10.5',
        market_value: '10500',
        source_ref: '4'.repeat(64),
      },
    ],
    sources: [
      {
        instrument_id: account.instrument_id,
        source_id: 'TEST:valuation-close/v1',
        snapshot_id: '3'.repeat(64),
        bar_id: '4'.repeat(64),
        price_as_of: '2026-09-20T09:00:00Z',
        available_at: '2026-09-20T09:01:00Z',
        recorded_at: '2026-09-20T09:02:00Z',
        input_hash: '5'.repeat(64),
      },
    ],
    reasons: [],
  };
}
export function incompleteReport(account = accountFixture(), id = '2'.repeat(64)): ValuationReport {
  const value = valuationReport(account, id);
  value.status = 'incomplete';
  value.components.held_market_value = null;
  value.components.equity = null;
  value.positions[0].unit_price = null;
  value.positions[0].market_value = null;
  value.positions[0].source_ref = null;
  value.sources = [];
  value.reasons = [
    {
      code: 'VALUATION_PRICE_MISSING',
      message: '该时点没有可核验价格，持仓市值与权益暂不可得。',
      instrument_id: account.instrument_id,
    },
  ];
  return value;
}
export function valuationPage(
  account = accountFixture(),
  items: ValuationReport[] = [valuationReport(account)],
): ValuationReports {
  return {
    account_id: account.id,
    instrument_id: account.instrument_id,
    currency: account.currency,
    data_mode: account.data_mode,
    current_revision: account.revision!,
    latest_report_id: items[0]?.report_id ?? null,
    has_more: false,
    next_cursor: null,
    items,
    job: {
      status: 'waiting',
      reason_code: null,
      last_checked_at: null,
      next_check_at: '2026-09-21T09:00:00Z',
    },
  };
}
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
export function valuationService(accounts: AccountDetail[] = [accountFixture()]) {
  const service = accountService(accounts);
  const accountFetch = service.fetch;
  const values = {
    pages: new Map(accounts.map((account) => [account.id, [valuationPage(account)]])),
    fail: false,
    pending: null as Promise<void> | null,
  };
  service.fetch = async (input, init) => {
    const url = new URL(String(input), 'http://localhost');
    if (!url.pathname.endsWith('/valuation-reports')) return accountFetch(input, init);
    service.calls.push({ url: url.toString(), method: init?.method ?? 'GET', body: null });
    const id = url.pathname.split('/accounts/')[1].split('/')[0];
    const pages = values.pages.get(id);
    const cursor = url.searchParams.get('cursor');
    const index = cursor === null ? 0 : Number(cursor.replace('fixture-page-', ''));
    // Capture the response before a delay, just as an in-flight stale HTTP read.
    const body = pages?.[index];
    const response = values.fail || !body ? json({}, 503) : json(body);
    if (values.pending) await values.pending;
    return response;
  };
  return { ...service, valuation: values };
}
