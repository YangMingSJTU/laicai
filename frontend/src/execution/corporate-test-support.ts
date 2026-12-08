import type { AccountDetail } from './accounts-api';
import { accountFixture, accountService } from './accounts.test-support';
import type { CorporateAction, CorporateActionsReport } from './corporate-api';

const dates = ['2026-09-20T08:30:00Z', '2026-09-20T09:00:00Z', '2026-09-20T10:00:00Z'];
const booked = ['2026-09-20T08:31:00Z', '2026-09-20T09:01:00Z', '2026-09-20T10:01:00Z'];
export function corporateAction(
  account: AccountDetail,
  phase: 'scheduled' | 'recorded' | 'accrued' | 'paid' | 'split' = 'accrued',
  id = 'fixture-dividend-one',
): CorporateAction {
  const steps = phase === 'split' ? (['split'] as const) : (['record', 'accrue', 'pay'] as const);
  const count = phase === 'split' ? 1 : ['scheduled', 'recorded', 'accrued', 'paid'].indexOf(phase);
  const kinds = {
    record: 'dividend_record',
    accrue: 'dividend_receivable',
    pay: 'dividend_payment',
    split: 'split',
  };
  const stages = steps.map((stage, index) => ({
    stage,
    event_id: index < count ? `${id}:${stage}` : null,
    effective_at: dates[index],
    booked_at: index < count ? booked[index] : null,
  }));
  for (const stage of stages) {
    if (stage.event_id)
      account.events.push({
        event_id: stage.event_id,
        kind: kinds[stage.stage],
        effective_at: stage.effective_at,
        booked_at: stage.booked_at!,
        instrument_id:
          stage.stage === 'record' || stage.stage === 'split' ? account.instrument_id : '',
        claim_id: `dividend:${id}`,
        cash: stage.stage === 'pay' ? '90' : '0',
        frozen: '0',
        quantity: stage.stage === 'split' ? '1000' : '0',
        cost: '0',
        commission: '0',
        tax: '0',
        receivable: stage.stage === 'accrue' ? '100' : stage.stage === 'pay' ? '-100' : '0',
        payable: stage.stage === 'accrue' ? '10' : stage.stage === 'pay' ? '-10' : '0',
        reason: '',
      });
  }
  return {
    action_id: id,
    kind: phase === 'split' ? 'split' : 'cash_dividend',
    terms_hash: '1'.repeat(64),
    financial_stage: phase === 'split' ? 'applied' : phase,
    reason_code: null,
    source: {
      source_id: 'TEST:corporate-source',
      receipt_id: '2'.repeat(64),
      input_hash: '3'.repeat(64),
      available_at: '2026-09-20T08:00:00Z',
      recorded_at: '2026-09-20T08:01:00Z',
    },
    stages,
    dividend:
      phase === 'split'
        ? null
        : {
            record_at: dates[0],
            ex_at: dates[1],
            pay_at: dates[2],
            entitlement_quantity: count ? '1000' : null,
            gross_per_share: '0.1',
            withholding_rate: '0.1',
            gross_receivable: count >= 2 ? (count === 3 ? '0' : '100') : null,
            tax_payable: count >= 2 ? (count === 3 ? '0' : '10') : null,
            net_cash_paid: count === 3 ? '90' : null,
            claim_id: `dividend:${id}`,
          },
    split:
      phase === 'split'
        ? {
            ratio: '2',
            effective_at: dates[0],
            quantity_before: '1000',
            quantity_after: '2000',
            cost_before: '10010',
            cost_after: '10010',
            fractional_status: 'none',
          }
        : null,
  };
}
export function corporateReport(
  account: AccountDetail,
  items: CorporateAction[] = [corporateAction(account)],
): CorporateActionsReport {
  return {
    contract: 'account-corporate-actions/v1',
    account_id: account.id,
    instrument_id: account.instrument_id,
    currency: account.currency,
    data_mode: 'fixture',
    account_revision: account.revision!,
    account_state_hash: account.state_hash,
    checked_at: '2026-09-20T10:03:00Z',
    coverage: {
      status: 'ready',
      covered_from: '2026-09-20T08:00:00Z',
      covered_through: '2026-09-21T08:00:00Z',
      reason_code: null,
    },
    job: {
      status: 'waiting',
      reason_code: null,
      last_checked_at: '2026-09-20T10:03:00Z',
      next_check_at: '2026-09-20T10:04:00Z',
    },
    totals: {
      receivables: '100',
      payables: '10',
      gross_dividend_accrued: '100',
      dividend_tax_accrued: '10',
      net_dividend_paid: '0',
      dividend_tax_paid: '0',
    },
    items,
  };
}
export function corporateService(accounts = [accountFixture()]) {
  const service = accountService(accounts);
  const baseFetch = service.fetch;
  const state = {
    reports: new Map(accounts.map((account) => [account.id, corporateReport(account)])),
    fail: false,
    pending: null as Promise<void> | null,
  };
  service.fetch = async (input, init) => {
    const url = new URL(String(input), 'http://localhost');
    if (!url.pathname.endsWith('/corporate-actions')) return baseFetch(input, init);
    service.calls.push({ url: url.toString(), method: init?.method ?? 'GET', body: null });
    const id = url.pathname.split('/accounts/')[1].split('/')[0];
    const report = state.reports.get(id);
    const response = new Response(JSON.stringify(report ?? {}), {
      status: state.fail || !report ? 503 : 200,
      headers: { 'Content-Type': 'application/json' },
    });
    if (state.pending) await state.pending;
    return response;
  };
  return { ...service, corporate: state };
}
