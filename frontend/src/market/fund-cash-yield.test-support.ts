// Closed synthetic HTTP facts only; never imported by the running application.
import { publishedFixture } from './published.test-support';
import { FUND_CASH_POLICY, type FundCashYield } from './fund-cash-yield-api';

export function cashYieldFixture() {
  const overview = publishedFixture('XSHG:510300', 'a'.repeat(64)).overview;
  overview.instrument = {
    ...overview.instrument,
    symbol: '510300',
    venue: 'XSHG',
    name: '沪深300 ETF',
    verification_status: 'verified',
  };
  overview.data_mode = 'real';
  overview.quote = {
    ...overview.quote,
    id: 'd'.repeat(64),
    trading_date: '2026-10-22',
    close: '5',
    open: '5',
    high: '5.1',
    low: '4.9',
    completed_at: '2026-10-22T09:30:00Z',
    received_at: '2026-10-22T10:00:00Z',
    as_of: '2026-10-22T09:30:00Z',
  };
  overview.view_context = {
    id: `v1:${'a'.repeat(64)}:none:24`,
    instrument_id: overview.instrument.id,
    snapshot_id: 'a'.repeat(64),
    quote_cutoff: '2026-10-22T10:00:00Z',
    strategy_result_id: null,
  };
  const reports = [
    {
      kind: 'annual' as const,
      year: 2025 as const,
      published_on: '2026-03-31',
      document_url:
        'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-03-31/510300_20260331_W6CZ.pdf',
      document_sha256: 'e'.repeat(64),
      document_size: 2653317,
      page_count: 83,
      received_at: '2026-10-23T05:59:51.0000011Z',
    },
    {
      kind: 'interim' as const,
      year: 2026 as const,
      published_on: '2026-08-29',
      document_url:
        'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_2Q86.pdf',
      document_sha256: 'f'.repeat(64),
      document_size: 2322659,
      page_count: 67,
      received_at: '2026-10-23T05:59:52.0000012+00:00',
    },
  ];
  const response: FundCashYield = {
    contract: 'fund-cash-yield/v1',
    instrument_id: 'XSHG:510300',
    data_mode: 'real',
    status: 'ready',
    reason_code: null,
    checked_at: '2026-10-23T06:00:00Z',
    expires_at: '2026-10-23T06:01:00Z',
    view_context: { ...overview.view_context },
    price: {
      bar_id: overview.quote.id,
      date: overview.quote.trading_date,
      close: overview.quote.close,
      cutoff: overview.view_context.quote_cutoff,
      currency: 'CNY',
      basis: 'unadjusted',
      unit: 'fund_unit',
    },
    source: {
      snapshot_id: 'b'.repeat(64),
      receipt_id: 'c'.repeat(64),
      ordinal: '9223372036854775807',
      started_at: '2026-10-23T05:59:50.0000011Z',
      completed_at: '2026-10-23T05:59:55.0000123Z',
      recorded_at: '2026-10-23T05:59:56.000012Z',
      ranges: [
        { start: '2025-01-01', end: '2025-12-31' },
        { start: '2026-01-01', end: '2026-10-22' },
      ],
      row_count: 39,
      pages_per_round: 2,
      reports,
    },
    result: {
      policy_id: FUND_CASH_POLICY,
      coverage_start: '2025-10-01',
      coverage_end: '2026-10-22',
      window_start_exclusive: '2025-10-22',
      window_end_inclusive: '2026-10-22',
      knowledge_cutoff: overview.view_context.quote_cutoff,
      knowledge_rule: 'earlier_quote_cutoff_or_price_day_end',
      cash_per_unit: { numerator: '123', denominator: '1000' },
      yield_ratio: { numerator: '123', denominator: '5000' },
      yield_percent: '2.460000',
      events: [
        {
          id: 'XSHG:510300:2025:distribution:1',
          ex_date: '2025-06-18',
          declared_on: '2025-06-11',
          cash_per_unit: '0.088',
          kind: 'ordinary',
          included: false,
          exclusion_reason: 'outside_window',
          report_url: reports[0].document_url,
        },
        {
          id: 'XSHG:510300:2026:distribution:1',
          ex_date: '2026-01-19',
          declared_on: '2026-01-12',
          cash_per_unit: '0.123',
          kind: 'ordinary',
          included: true,
          exclusion_reason: null,
          report_url: reports[1].document_url,
        },
      ],
    },
    payment_status: 'unverified',
  };
  return { overview, response };
}
