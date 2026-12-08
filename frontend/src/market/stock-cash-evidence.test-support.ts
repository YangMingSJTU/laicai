// Synthetic display DTO only; never imported by application code or used as source facts.
import { createHash, webcrypto } from 'node:crypto';
import { vi } from 'vitest';
import {
  STOCK_CASH_EVIDENCE_ID,
  STOCK_CASH_NOTICE_URLS,
  STOCK_CASH_REPORT_URL,
  STOCK_CASH_REVISION_URL,
  type StockCashEvidenceResponse,
  type StockCashNotice,
} from './stock-cash-evidence-api';

const canonical = (value: unknown): string => {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  if (typeof value === 'object' && value !== null) {
    const row = value as Record<string, unknown>;
    return (
      '{' +
      Object.keys(row)
        .sort()
        .map((key) => JSON.stringify(key) + ':' + canonical(row[key]))
        .join(',') +
      '}'
    );
  }
  return JSON.stringify(value);
};
export function sealStockCashFixture(value: StockCashEvidenceResponse): StockCashEvidenceResponse {
  if (value.state !== 'stored') return value;
  const facts = Object.fromEntries(
    (['interim_notice', 'annual_notice', 'revision', 'confirmation'] as const).map((key) => {
      const row = { ...value.evidence[key] } as Record<string, unknown>;
      delete row.received_at;
      return [key, row];
    }),
  );
  value.snapshot_id = createHash('sha256')
    .update(
      canonical({
        contract: 'stock-cash-evidence-semantic/v1',
        instrument_id: STOCK_CASH_EVIDENCE_ID,
        facts,
      }),
      'utf8',
    )
    .digest('hex');
  return value;
}
export function stockCashEvidenceFixture(): Extract<
  StockCashEvidenceResponse,
  { state: 'stored' }
> {
  const notice = (annual: boolean): StockCashNotice => ({
    contract: 'stock-cash-implementation-notice/v1',
    source_id: 'moutai-cash-implementation-notice/v1',
    parser_version: '600519-cash-notice/v1',
    instrument_id: STOCK_CASH_EVIDENCE_ID,
    issuer_name: '贵州茅台酒股份有限公司',
    notice_id: annual ? '临2026-027' : '临2025-053',
    published_on: annual ? '2026-06-22' : '2025-12-11',
    fiscal_year: 2025,
    fiscal_period: annual ? 'annual' : 'interim',
    scheduled_record_date: annual ? '2026-06-25' : '2025-12-18',
    scheduled_ex_date: annual ? '2026-06-26' : '2025-12-19',
    scheduled_payment_date: annual ? '2026-06-26' : '2025-12-19',
    gross_cash_per_ex_date_share: annual ? '28.02423' : '23.957',
    currency: 'CNY',
    cash_unit: 'yuan_per_ex_date_share',
    differential_distribution: false,
    terms_status: 'implementation_notice',
    implementation_status: 'unverified',
    payment_status: 'unverified',
    economic_coverage: 'unverified',
    document_url: STOCK_CASH_NOTICE_URLS[annual ? 'annual' : 'interim'][0],
    document_sha256: (annual ? 'b' : 'a').repeat(64),
    document_size: 1000,
    received_at: annual ? '2026-10-24T01:00:02.1234567Z' : '2026-10-24T01:00:01.1234567Z',
  });
  const response: Extract<StockCashEvidenceResponse, { state: 'stored' }> = {
    contract: 'stock-cash-evidence-read/v1',
    scope: 'real',
    instrument_id: STOCK_CASH_EVIDENCE_ID,
    checked_at: '2026-10-24T01:00:06Z',
    state: 'stored',
    snapshot_id: '0'.repeat(64),
    receipt_id: 'f'.repeat(64),
    receipt_ordinal: 1,
    recorded_at: '2026-10-24T01:00:05Z',
    started_at: '2026-10-24T01:00:00.1234567Z',
    completed_at: '2026-10-24T01:00:04.1234567Z',
    evidence: {
      contract: 'stock-cash-evidence-projection/v1',
      purpose: 'display_only',
      economic_coverage: 'unverified',
      yield_ttm: null,
      interim_notice: notice(false),
      annual_notice: notice(true),
      revision: {
        contract: 'stock-cash-revision-notice/v1',
        source_id: 'moutai-cash-revision-notice/v1',
        parser_version: '600519-cash-revision/v1',
        instrument_id: STOCK_CASH_EVIDENCE_ID,
        issuer_name: '贵州茅台酒股份有限公司',
        notice_id: '临2026-022',
        published_on: '2026-06-03',
        fiscal_year: 2025,
        fiscal_period: 'annual',
        prior_basis_on: '2026-03-31',
        board_approved_on: '2026-04-15',
        cancellation_on: '2026-05-28',
        original_cash_per_share: '27.993',
        original_total_shares: 1252270215,
        original_excluded_shares: 794176,
        original_eligible_shares: 1251476039,
        original_intended_total_cash: '35032568759.73',
        cancelled_shares: 2188614,
        adjusted_cash_per_share: '28.02423',
        adjusted_total_shares: 1250081601,
        adjusted_excluded_shares: 0,
        adjusted_eligible_shares: 1250081601,
        adjusted_rounded_total_cash: '35032574305.19',
        currency: 'CNY',
        cash_unit: 'yuan_per_share',
        terms_status: 'revision_notice',
        implementation_status: 'unverified',
        payment_status: 'unverified',
        economic_coverage: 'unverified',
        document_url: STOCK_CASH_REVISION_URL,
        document_sha256: 'c'.repeat(64),
        document_size: 1001,
        received_at: '2026-10-24T01:00:03.1234567Z',
      },
      confirmation: {
        contract: '600519-cash-report-confirmation/v1',
        instrument_id: STOCK_CASH_EVIDENCE_ID,
        report_year: 2025,
        fiscal_year: 2025,
        fiscal_period: 'interim',
        reported_cash_per_10_shares: '239.57',
        implemented_on: '2025-12-19',
        implementation_status: 'reported_completed',
        implementation_precision: 'day',
        payment_status: 'unverified',
        economic_coverage: 'unverified',
        document_published_on: null,
        document_url: STOCK_CASH_REPORT_URL,
        document_sha256: 'd'.repeat(64),
        document_size: 2000,
        received_at: '2026-10-24T01:00:04.1234567Z',
      },
    },
  };
  sealStockCashFixture(response);
  return response;
}
export const stockCashEvidenceEmpty = (): StockCashEvidenceResponse => ({
  contract: 'stock-cash-evidence-read/v1',
  scope: 'real',
  instrument_id: STOCK_CASH_EVIDENCE_ID,
  checked_at: '2026-10-24T01:00:06Z',
  state: 'not_collected',
  snapshot_id: null,
  receipt_id: null,
  receipt_ordinal: null,
  recorded_at: null,
  started_at: null,
  completed_at: null,
  evidence: null,
});
export const installStockCashCrypto = () => vi.stubGlobal('crypto', webcrypto);
export const stockCashResponse = (value: unknown = stockCashEvidenceFixture(), status = 200) =>
  new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
