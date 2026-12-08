import { describe, expect, it, vi, afterEach } from 'vitest';
import { accountFixture } from './accounts.test-support';
import { getCorporateActions, parseCorporateActions } from './corporate-api';
import { corporateAction, corporateReport } from './corporate-test-support';

afterEach(() => vi.unstubAllGlobals());
const setup = (phase: Parameters<typeof corporateAction>[1] = 'accrued') => {
  const account = accountFixture();
  const item = corporateAction(account, phase);
  const report = corporateReport(account, [item]);
  return { account, item, report, parse: () => parseCorporateActions(report, account, 'fixture') };
};
describe('corporate action projection trust boundary', () => {
  it.each(['scheduled', 'recorded', 'accrued', 'paid', 'split'] as const)(
    'accepts %s and preserves exact financial strings',
    (phase) => {
      const { parse, report } = setup(phase);
      expect(parse()).toEqual(report);
    },
  );
  it.each([
    ['contract', 'account-corporate-actions/v2'],
    ['account_id', 'other'],
    ['instrument_id', 'TEST:OTHER'],
    ['currency', 'USD'],
    ['data_mode', 'real'],
    ['account_revision', '3'],
    ['account_revision', -1],
    ['account_revision', true],
    ['account_state_hash', 'c'.repeat(64)],
    ['checked_at', '2026-02-30T00:00:00Z'],
  ])('rejects wrong envelope %s', (key, value) => {
    const { report, parse } = setup();
    Object.assign(report, { [key]: value });
    expect(parse).toThrow('CORPORATE_RESPONSE_INVALID');
  });
  it.each([2, 4])('rejects unmatched revision %s without presenting stale finances', (revision) => {
    const { report, parse } = setup();
    report.account_revision = revision;
    expect(parse).toThrow('CORPORATE_REVISION_CHANGED');
  });
  it('never accepts fixture facts in real scope or real identity', () => {
    const { report, account } = setup();
    expect(() => parseCorporateActions(report, account, 'real')).toThrow();
    account.instrument_id = report.instrument_id = 'XSHG:510300';
    expect(() => parseCorporateActions(report, account, 'fixture')).toThrow();
  });
  it.each([
    'receivables',
    'payables',
    'gross_dividend_accrued',
    'dividend_tax_accrued',
    'net_dividend_paid',
    'dividend_tax_paid',
  ])('does not coerce total %s', (key) => {
    const { report, parse } = setup();
    Object.assign(report.totals, { [key]: 0 });
    expect(parse).toThrow();
    Object.assign(report.totals, { [key]: '-1' });
    expect(parse).toThrow();
  });
  it('requires valid coverage and job time fields without inferring empty coverage', () => {
    const { report, parse } = setup();
    report.coverage.covered_from = null;
    expect(parse).toThrow();
    report.coverage.covered_through = null;
    expect(parse).toThrow();
    report.coverage.status = 'unknown';
    expect(parse().coverage.status).toBe('unknown');
    Object.assign(report.job!, { next_check_at: null });
    expect(parse).toThrow();
  });
  it.each(['terms_hash', 'source.receipt_id', 'source.input_hash'])(
    'requires frozen identity %s',
    (key) => {
      const { item, parse } = setup();
      if (key === 'terms_hash') item.terms_hash = 'invalid';
      else Object.assign(item.source!, { [key.split('.')[1]]: 'invalid' });
      expect(parse).toThrow();
    },
  );
  it('rejects future source chronology at microsecond precision', () => {
    const { item, parse } = setup();
    item.source!.available_at = '2026-09-20T08:01:00.000001Z';
    item.source!.recorded_at = '2026-09-20T08:01:00.000000Z';
    expect(parse).toThrow();
  });
  it.each(['number', 'negative', 'above-one'])('rejects invalid withholding rate %s', (variant) => {
    const { item, parse } = setup();
    Object.assign(item.dividend!, {
      withholding_rate:
        variant === 'number' ? 0.1 : variant === 'negative' ? '-0.1' : '1.0000000000000001',
    });
    expect(parse).toThrow();
  });
  it('requires the kind-specific payload and valid action stage', () => {
    const { item, parse } = setup();
    item.financial_stage = 'applied';
    expect(parse).toThrow();
    item.financial_stage = 'accrued';
    item.split = setup('split').item.split;
    expect(parse).toThrow();
  });
  it('requires all ordered dividend stages at the declared economic dates', () => {
    const { item, parse } = setup();
    item.stages.reverse();
    expect(parse).toThrow();
    item.stages.reverse();
    item.dividend!.pay_at = item.dividend!.record_at;
    expect(parse).toThrow();
  });
  it('binds stage evidence to an actual account ledger event', () => {
    const { item, parse } = setup();
    item.stages[0].event_id = 'unknown-event';
    expect(parse).toThrow();
    item.stages[0].event_id = 'fill-one';
    expect(parse).toThrow();
  });
  it('does not attach an action to another dividend claim', () => {
    const { item, parse } = setup();
    item.dividend!.claim_id = 'dividend:another-action';
    expect(parse).toThrow();
  });
  it('allows history to exceed one source coverage batch without silently truncating it', () => {
    const { account, report, parse } = setup('scheduled');
    report.items = Array.from({ length: 1001 }, (_, index) =>
      corporateAction(account, 'scheduled', `history-${index}`),
    );
    expect(parse().items).toHaveLength(1001);
  });
  it('rejects timestamps that disagree with the matching ledger event', () => {
    const { item, parse } = setup();
    item.stages[0].booked_at = '2026-09-20T08:31:00.000001Z';
    expect(parse).toThrow();
  });
  it('does not invent booked timestamps or pending zero amounts', () => {
    const { item, parse } = setup('scheduled');
    item.dividend!.gross_receivable = '0';
    expect(parse).toThrow();
    item.dividend!.gross_receivable = null;
    item.stages[0].booked_at = '2026-09-20T08:31:00Z';
    expect(parse).toThrow();
  });
  it('preserves booked facts when a subsequent action stage is blocked', () => {
    const { item, parse } = setup();
    item.financial_stage = 'blocked';
    item.reason_code = 'ACTION_PAYMENT_UNCONFIRMED';
    expect(parse().items[0].dividend!.gross_receivable).toBe('100');
    expect(parse().items[0].stages[1].event_id).not.toBeNull();
    item.reason_code = null;
    expect(parse).toThrow();
  });
  it.each(['0', '-1', 'NaN'])('rejects nonpositive split ratio %s', (ratio) => {
    const { item, parse } = setup('split');
    item.split!.ratio = ratio;
    expect(parse).toThrow();
  });
  it('accepts exact fractional amounts without coercion or cash substitution', () => {
    const { item, parse } = setup('split');
    item.split!.quantity_after = '9007199254740993.123456789012';
    item.split!.fractional_status = 'unsupported';
    item.financial_stage = 'blocked';
    item.reason_code = 'ACTION_FRACTIONAL_UNSUPPORTED';
    expect(parse().items[0].split!.quantity_after).toBe(item.split!.quantity_after);
  });
  it('rejects duplicate actions and duplicated ledger claims', () => {
    const { report, item, parse } = setup();
    report.items.push({ ...item });
    expect(parse).toThrow();
    report.items[1].action_id = 'other-action';
    expect(parse).toThrow();
  });
  it('sends only a read with no-store and an abort signal', async () => {
    const { account, report } = setup();
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(report), { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    const signal = new AbortController().signal;
    expect(await getCorporateActions(account, 'fixture', signal)).toEqual(report);
    expect(fetch).toHaveBeenCalledWith(
      `/api/v1/simulations/accounts/${account.id}/corporate-actions?scope=fixture`,
      { cache: 'no-store', signal },
    );
  });
});
