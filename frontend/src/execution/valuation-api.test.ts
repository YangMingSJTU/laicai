import { describe, expect, it } from 'vitest';
import { accountFixture } from './accounts.test-support';
import { initialValuationPage, parseValuationReports } from './valuation-api';
import { incompleteReport, valuationPage, valuationReport } from './valuation.test-support';

const account = () => accountFixture();
describe('fixed valuation report trust boundary', () => {
  it('accepts complete and incomplete reports with explicitly later knowledge', () => {
    const a = account();
    expect(parseValuationReports(valuationPage(a), a, 'fixture').items[0].components.equity).toBe(
      '100580',
    );
    expect(
      parseValuationReports(valuationPage(a, [incompleteReport(a)]), a, 'fixture').items[0]
        .components.equity,
    ).toBeNull();
  });
  it.each([
    ['account_id', 'other'],
    ['instrument_id', 'TEST:OTHER'],
    ['data_mode', 'real'],
    ['currency', 'USD'],
    ['current_revision', '3'],
    ['current_revision', true],
    ['current_revision', -1],
    ['has_more', 'false'],
    ['next_cursor', 'orphan'],
    ['latest_report_id', '0'.repeat(64)],
    ['job', {}],
  ])('rejects wrong envelope %s', (field, value) => {
    const a = account();
    expect(() =>
      parseValuationReports({ ...valuationPage(a), [field]: value }, a, 'fixture'),
    ).toThrow();
  });
  it('requires a page-account refresh when the server head is newer', () => {
    const a = account();
    expect(() =>
      parseValuationReports({ ...valuationPage(a), current_revision: 4 }, a, 'fixture'),
    ).toThrow('VALUATION_ACCOUNT_NEWER');
  });
  it.each([
    ['report_id', 'bad'],
    ['contract', 'account-valuation/v2'],
    ['account_id', 'other'],
    ['instrument_id', 'XSHG:510300'],
    ['currency', 'USD'],
    ['data_mode', 'real'],
    ['account_revision', '2'],
    ['account_revision', 4],
    ['account_revision', -1],
    ['account_state_hash', 'unknown'],
    ['binding_hash', 'b'.repeat(64)],
    ['status', 'ready'],
    ['as_of', '2026-09-20T09:00:00'],
    ['known_at', '2026-09-20T17:02:00+08:00'],
    ['as_of', '2026-02-30T00:00:00Z'],
    ['published_at', '2026-09-20T09:01:00Z'],
    ['known_at', '2026-09-20T08:59:00Z'],
  ])('rejects wrong fixed report %s', (field, value) => {
    const a = account();
    const report = { ...valuationReport(a), [field]: value };
    expect(() =>
      parseValuationReports(valuationPage(a, [report] as never), a, 'fixture'),
    ).toThrow();
  });
  it.each([
    'cash',
    'frozen_cash',
    'available_cash',
    'fees',
    'held_market_value',
    'receivables',
    'payables',
    'equity',
  ])('does not coerce financial field %s', (field) => {
    const a = account();
    const report = valuationReport(a);
    Object.assign(report.components, { [field]: 0 });
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
  });
  it('requires same revision state hash but accepts explicitly older account state', () => {
    const a = account();
    const report = valuationReport(a);
    report.account_revision = a.revision!;
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
    report.account_state_hash = a.state_hash;
    expect(parseValuationReports(valuationPage(a, [report]), a, 'fixture').items).toHaveLength(1);
  });
  it('never treats fixture reports as a real account valuation', () => {
    const a = account();
    a.data_mode = 'real';
    a.instrument_id = 'XSHG:510300';
    const report = valuationReport(a);
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'real')).toThrow();
    expect(parseValuationReports(valuationPage(a, []), a, 'real').items).toEqual([]);
  });
  it.each(['snapshot_id', 'bar_id', 'input_hash'])('requires frozen source hash %s', (field) => {
    const a = account();
    const report = valuationReport(a);
    Object.assign(report.sources[0], { [field]: 'not-a-hash' });
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
  });
  it('binds each priced position to an existing same-instrument bar receipt', () => {
    const a = account();
    const report = valuationReport(a);
    report.positions[0].source_ref = '9'.repeat(64);
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
    report.positions[0].source_ref = report.sources[0].bar_id;
    report.sources[0].instrument_id = 'TEST:OTHER';
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
  });
  it.each(['known-price', 'stale-price'])('keeps traceable %s in an incomplete report', (kind) => {
    const a = account();
    const report = incompleteReport(a);
    const priced = valuationReport(a);
    report.sources = priced.sources;
    report.positions[0].source_ref = priced.positions[0].source_ref;
    if (kind === 'known-price') report.positions[0].unit_price = priced.positions[0].unit_price;
    else report.sources[0].price_as_of = '2026-09-20T08:00:00Z';
    expect(parseValuationReports(valuationPage(a, [report]), a, 'fixture').items[0]).toEqual(
      report,
    );
    report.positions[0].source_ref = '9'.repeat(64);
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
  });
  it('does not accept a price without a receipt or complete position without market value', () => {
    const a = account();
    const incomplete = incompleteReport(a);
    incomplete.positions[0].unit_price = '10';
    expect(() => parseValuationReports(valuationPage(a, [incomplete]), a, 'fixture')).toThrow();
    const complete = valuationReport(a);
    complete.positions[0].market_value = null;
    expect(() => parseValuationReports(valuationPage(a, [complete]), a, 'fixture')).toThrow();
  });
  it('rejects mixed, repeated or partial price facts', () => {
    const a = account();
    const report = valuationReport(a);
    report.positions[0].unit_price = null;
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
    const duplicate = valuationReport(a);
    duplicate.sources.push({ ...duplicate.sources[0] });
    expect(() => parseValuationReports(valuationPage(a, [duplicate]), a, 'fixture')).toThrow();
    const foreign = valuationReport(a);
    foreign.positions[0].instrument_id = 'TEST:OTHER';
    expect(() => parseValuationReports(valuationPage(a, [foreign]), a, 'fixture')).toThrow();
  });
  it('compares report and receipt chronology at microsecond precision', () => {
    const a = account();
    const report = valuationReport(a);
    report.known_at = '2026-09-20T09:02:00.000001Z';
    report.published_at = '2026-09-20T09:02:00.000000Z';
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
    report.published_at = '2026-09-20T09:02:00.000003Z';
    report.sources[0].recorded_at = '2026-09-20T09:02:00.000002Z';
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
  });
  it('does not accept future prices relative to fixed as_of', () => {
    const a = account();
    const report = valuationReport(a);
    report.sources[0].price_as_of = '2026-09-20T09:00:00.000001Z';
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
  });
  it('requires incomplete reasons and null aggregate market value/equity', () => {
    const a = account();
    const report = incompleteReport(a);
    report.components.equity = '0';
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
    report.components.equity = null;
    report.reasons = [];
    expect(() => parseValuationReports(valuationPage(a, [report]), a, 'fixture')).toThrow();
    const complete = valuationReport(a);
    complete.reasons = [{ code: 'MISSING', message: 'Missing', instrument_id: null }];
    expect(() => parseValuationReports(valuationPage(a, [complete]), a, 'fixture')).toThrow();
  });
  it('accepts explicit zero for a cash-only complete report, not missing prices', () => {
    const a = account();
    const report = valuationReport(a);
    report.positions = [];
    report.sources = [];
    report.components.held_market_value = '0';
    expect(
      parseValuationReports(valuationPage(a, [report]), a, 'fixture').items[0].components
        .held_market_value,
    ).toBe('0');
  });
  it('allows server head changes within page revision while pinning the report watermark', () => {
    const a = account();
    const first = valuationReport(a);
    const second = valuationReport(a, '2'.repeat(64));
    const page = {
      ...initialValuationPage,
      cursor: 'next',
      latest: first.report_id,
      reports: [first.report_id],
    };
    const body = {
      ...valuationPage(a, [second]),
      current_revision: 2,
      latest_report_id: first.report_id,
    };
    expect(parseValuationReports(body, a, 'fixture', page).current_revision).toBe(2);
    body.current_revision = 3;
    expect(parseValuationReports(body, a, 'fixture', page).current_revision).toBe(3);
  });
  it('rejects changed latest IDs, repeated reports and non-progressing cursor pages', () => {
    const a = account();
    const first = valuationReport(a);
    const second = valuationReport(a, '2'.repeat(64));
    const page = {
      cursor: 'next',
      latest: first.report_id,
      reports: [first.report_id],
      cursors: ['prior'],
    };
    const body = valuationPage(a, [second]);
    expect(() => parseValuationReports(body, a, 'fixture', page)).toThrow();
    body.latest_report_id = first.report_id;
    body.items = [first];
    expect(() => parseValuationReports(body, a, 'fixture', page)).toThrow();
    body.items = [second];
    body.has_more = true;
    for (const cursor of ['next', 'prior']) {
      body.next_cursor = cursor;
      expect(() => parseValuationReports(body, a, 'fixture', page)).toThrow();
    }
  });
});
