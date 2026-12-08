import type { OpportunityCharts } from './charts-contract';
import type { Opportunity, OpportunityAnalysis } from './contract';

/** Closed TEST display data; never registered as a real source or financial result. */
export function chartFixture(): OpportunityCharts {
  const bars = Array.from({ length: 61 }, (_, index) => ({
    trading_date: new Date(Date.UTC(2026, 9, 8 + index)).toISOString().slice(0, 10),
    close: ((1000 + index) / 100).toFixed(2),
    amount: String(100000000 + index * 10000),
    ma20: index < 19 ? null : ((2000 + 2 * index - 19) / 200).toFixed(3),
  }));
  return {
    contract: 'opportunity-charts/v1',
    checked_at: '2026-12-08T01:00:00Z',
    analysis_id: 'a'.repeat(64),
    input_hash: 'b'.repeat(64),
    as_of: '2026-12-07',
    input_cutoff: '2026-12-08T00:00:00Z',
    source_id: 'TEST-closed-chart-source',
    price_basis: 'unadjusted',
    public_eligible: true,
    items: [
      {
        candidate_id: 'c'.repeat(64),
        instrument_id: 'STOCK:SH.600001',
        name: 'TEST候选甲',
        reference_close: '10.60',
        ma20: '10.505',
        ma60: '10.305',
        bars,
      },
    ],
  };
}
export function chartBinding(): { analysis: OpportunityAnalysis; candidates: Opportunity[] } {
  const charts = chartFixture();
  return {
    analysis: {
      id: charts.analysis_id,
      input_hash: charts.input_hash,
      as_of: charts.as_of,
      created_at: charts.input_cutoff,
      valid_until: '2026-12-09T07:00:00Z',
      universe_id: 'TEST-chart-pool',
      universe_version: 'v1',
      strategy_id: 'trend-pullback/v1',
      public_eligible: true,
      coverage: {
        universe_count: 1,
        evaluated_count: 1,
        eligible_count: 1,
        insufficient_count: 0,
        excluded_count: 0,
      },
    },
    candidates: [
      {
        id: charts.items[0].candidate_id,
        instrument_id: charts.items[0].instrument_id,
        name: charts.items[0].name,
        rank: 1,
        reference_close: '10.6',
        entry_low: '10.4',
        entry_high: '10.7',
        invalidation_below: '9.5',
        metrics: {
          ma20: '10.505',
          ma60: '10.305',
          return20: '0.02',
          return60: '0.06',
          volatility20: '0.01',
          max_drawdown60: '0',
          average_amount20: '100505000',
        },
        reasons: ['MA20_ABOVE_MA60'],
        risk_flags: ['UNADJUSTED_PRICES'],
        state: 'expired',
        state_reason: 'ANALYSIS_EXPIRED',
        state_valid_until: null,
        quote: null,
      },
    ],
  };
}
