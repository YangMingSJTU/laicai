// Synthetic DTOs for isolated UI tests only; never imported by application code.
import type { EmptyOverview, Instrument } from './api';
import {
  STOCK_EVIDENCE_URLS,
  STOCK_PROFILE_EMPTY_REASON,
  STOCK_PROFILE_ID,
  STOCK_PROFILE_REASON,
  STOCK_SOURCE_PARSERS,
  type StockEvidence,
  type StockProfileResponse,
  type StockParserVersion,
  type StockSourceContract,
  type StockSourceId,
} from './stock-profile-api';

export const STOCK_TEST_INSTRUMENT: Instrument = {
  id: STOCK_PROFILE_ID,
  symbol: '600519',
  venue: 'XSHG',
  name: '贵州茅台',
  asset_type: 'stock',
  currency: 'CNY',
  timezone: 'Asia/Shanghai',
  verification_status: 'unverified',
  capabilities: {
    profile: {
      status: 'available',
      reason_code: 'STOCK_DISPLAY_PROFILE',
      reason: STOCK_PROFILE_REASON,
    },
    daily_bars: {
      status: 'not_connected',
      reason_code: 'STOCK_HISTORY_UNREVIEWED',
      reason: '股票历史尚未开放。',
    },
    distributions: {
      status: 'disabled',
      reason_code: 'STOCK_DISTRIBUTIONS_NOT_APPROVED',
      reason: '仅展示来源报告的分红记录；实施、支付及完整公司行动覆盖均未核验。',
    },
    research: {
      status: 'disabled',
      reason_code: 'STOCK_RESEARCH_DISABLED',
      reason: '股票资料不授予研究许可。',
    },
    simulation: {
      status: 'disabled',
      reason_code: 'STOCK_SIMULATION_DISABLED',
      reason: '股票资料不授予模拟许可。',
    },
  },
};
export const stockEmptyOverview = (): EmptyOverview => ({
  instrument: structuredClone(STOCK_TEST_INSTRUMENT),
  data_mode: 'unavailable',
  quote: null,
  metrics: [],
  strategy: null,
  quality: {
    status: 'not_connected',
    reason_code: 'STOCK_HISTORY_UNREVIEWED',
    reason: '股票历史尚未开放。',
  },
  view_context: { id: 'stock-empty-context', instrument_id: STOCK_PROFILE_ID },
});
export function stockEvidence(
  source_id: StockSourceId,
  received_at = '2026-10-20T06:59:00.123456Z',
  parser_version: StockParserVersion = '600519-display-profile/v3',
): StockEvidence {
  return {
    source_id,
    parser_version,
    evidence_url: STOCK_EVIDENCE_URLS[source_id],
    body_sha256: 'b'.repeat(64),
    received_at,
  };
}
const value = (amount: string) => ({ value: amount, unknown_reason: null });
export function stockProfileFixture(
  source_contract: StockSourceContract = 'stock-profile/v3',
): Extract<StockProfileResponse, { data_mode: 'real' }> {
  const parser_version = STOCK_SOURCE_PARSERS[source_contract];
  const evidence = (source: StockSourceId, received?: string) =>
    stockEvidence(source, received, parser_version);
  return {
    contract: 'stock-profile-read/v3',
    current_source_contract: 'stock-profile/v3',
    instrument_id: STOCK_PROFILE_ID,
    data_mode: 'real',
    quality: {
      status: 'partial',
      reason_code: 'STOCK_DISPLAY_PROFILE',
      reason: STOCK_PROFILE_REASON,
    },
    profile: {
      snapshot_id: 'a'.repeat(64),
      contract: 'stock-profile-projection/v2',
      source_contract,
      instrument_id: STOCK_PROFILE_ID,
      asset_type: 'stock',
      currency: 'CNY',
      timezone: 'Asia/Shanghai',
      data_mode: 'real',
      parser_version,
      received_at: '2026-10-20T07:00:00.123456Z',
      company: {
        full_name: '贵州茅台酒股份有限公司',
        short_name: '贵州茅台',
        listing_date: '2001-08-27',
        market_board: '主板A',
        region: '贵州省',
        industry: '酒、饮料和精制茶制造业',
        industry_classification: '中国上市公司协会行业分类',
        industry_updated_on: null,
        industry_date_unknown_reason: 'not_reported',
        evidence: evidence('sse-stock-company/v1'),
        identity_evidence: evidence('baostock-stock-basic/v1'),
      },
      shares: {
        as_of: '2026-10-20',
        reported_total: value('125008.16'),
        unit: 'ten_thousand_shares',
        precision: 'rounded_two_decimal_places',
        exact_total_shares: null,
        market_cap_cny: null,
        evidence: evidence('sse-stock-shares/v1'),
      },
      quote: {
        trade_date: '2026-10-19',
        price_basis: 'unadjusted',
        adjustment_flag: '3',
        currency: 'CNY',
        close: value('1324.9700'),
        price_unit: 'yuan_per_share',
        pe_ttm: value('20.339427'),
        pb_mrq: value('6.592227'),
        valuation_unit: 'times',
        volume: value('3972894'),
        volume_unit: 'shares',
        turnover: value('0.317800'),
        turnover_unit: 'percent',
        evidence: evidence('baostock-stock-quote/v1'),
      },
      financials: {
        queried_year: 2026,
        queried_quarter: 2,
        period_end: '2026-06-30',
        published_on: '2026-08-15',
        reporting_basis: 'source_reported',
        currency: 'CNY',
        monetary_unit: 'yuan',
        revenue: value('92278072083.210000'),
        revenue_basis: 'main_business_revenue',
        net_profit: value('46033330566.780000'),
        eps_ttm: value('65.142936'),
        eps_ttm_unit: 'yuan_per_share',
        roe_average: value('0.179543'),
        roe_average_unit: 'ratio',
        evidence: evidence('baostock-stock-profit/v1'),
      },
      industry: {
        name: '酒、饮料和精制茶制造业',
        code: 'C15',
        classification: '证监会行业分类',
        updated_on: '2026-10-19',
        unknown_reason: null,
        evidence: evidence('baostock-stock-industry/v1'),
      },
      distributions: {
        records: [
          ['2026-06-25', '2026-06-26', '28.02423'],
          ['2025-12-18', '2025-12-19', '23.957'],
          ['2025-06-25', '2025-06-26', '27.673'],
          ['2024-12-19', '2024-12-20', '23.882'],
          ['2024-06-18', '2024-06-19', '30.876'],
        ].map(([record_date, ex_date, gross_cash_per_share]) => ({
          record_date,
          ex_date,
          announced_on: null,
          announced_unknown_reason: 'not_reported',
          payment_date: null,
          payment_unknown_reason: 'not_reported',
          gross_cash_per_share,
          net_cash_per_share: { value: null, unknown_reason: 'tax_treatment_varies' },
          currency: 'CNY',
          cash_unit: 'yuan_per_share',
          status: 'reported',
          implementation_status: 'unverified',
          payment_status: 'unverified',
        })),
        total_reported: 9,
        page: 1,
        page_size: 5,
        coverage: 'partial',
        ttm_yield: { value: null, unknown_reason: 'coverage_unverified' },
        evidence: evidence('sse-stock-distributions/v1'),
      },
    },
    latest_receipt: {
      receipt_id: 'c'.repeat(64),
      received_at: '2026-10-20T08:00:00.654321+00:00',
      evidence_digest: 'd'.repeat(64),
      evidence: (Object.keys(STOCK_EVIDENCE_URLS) as StockSourceId[])
        .sort()
        .map((source) => evidence(source, '2026-10-20T07:59:00.654321+00:00')),
    },
  };
}
export const stockUnavailable = (): StockProfileResponse => ({
  contract: 'stock-profile-read/v3',
  current_source_contract: 'stock-profile/v3',
  instrument_id: STOCK_PROFILE_ID,
  data_mode: 'unavailable',
  quality: {
    status: 'not_connected',
    reason_code: 'STOCK_PROFILE_NOT_COLLECTED',
    reason: STOCK_PROFILE_EMPTY_REASON,
  },
  profile: null,
  latest_receipt: null,
});
