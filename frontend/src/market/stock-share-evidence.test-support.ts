// Synthetic display DTO only; never used as normal source evidence.
import { createHash, webcrypto } from 'node:crypto';
import { vi } from 'vitest';
import {
  STOCK_SHARE_BOARD_URL,
  STOCK_SHARE_EVIDENCE_ID,
  STOCK_SHARE_REPORT_URL,
  stockShareSemanticInput,
  type StockShareEvidenceResponse,
} from './stock-share-evidence-api';

function canonical(value: unknown): string {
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
}
export function sealStockShareFixture<T extends StockShareEvidenceResponse>(value: T): T {
  if (value.state !== 'stored') return value;
  value.semantic_input = stockShareSemanticInput(value.evidence);
  value.snapshot_id = createHash('sha256')
    .update(canonical(value.semantic_input), 'utf8')
    .digest('hex');
  return value;
}
export function stockShareEvidenceFixture(): Extract<
  StockShareEvidenceResponse,
  { state: 'stored' }
> {
  const common = {
    instrument_id: STOCK_SHARE_EVIDENCE_ID as typeof STOCK_SHARE_EVIDENCE_ID,
    issuer_name: '贵州茅台酒股份有限公司' as const,
    unit: 'share' as const,
    date_precision: 'day' as const,
    share_history_coverage: 'unverified' as const,
    holder_conversion_coverage: 'unverified' as const,
  };
  const receipt = {
    id: 'a'.repeat(64),
    ordinal: 1,
    started_at: '2026-10-26T01:00:00.1234567Z',
    completed_at: '2026-10-26T01:00:03.1234567Z',
    recorded_at: '2026-10-26T01:00:04.1234567Z',
    document_received_at: {
      board: '2026-10-26T01:00:01.1234567Z',
      interim: '2026-10-26T01:00:02.1234567Z',
    },
  };
  const evidence = {
    contract: 'stock-share-evidence-projection/v1' as const,
    purpose: 'display_only' as const,
    share_history_coverage: 'unverified' as const,
    holder_conversion_coverage: 'unverified' as const,
    cancellation: {
      ...common,
      contract: 'stock-share-cancellation-confirmation/v1' as const,
      source_id: 'moutai-share-cancellation/v1' as const,
      parser_version: '600519-share-board/v1' as const,
      notice_id: '临2026-025' as const,
      meeting_on: '2026-06-11',
      published_on: '2026-06-12',
      cancelled_on: '2026-05-28',
      prior_total_shares: '1252270215',
      cancelled_shares: '2188614',
      result_total_shares: '1250081601',
      confirmation_status: 'reported_completed' as const,
      registration_completion: 'unverified' as const,
      document_url: STOCK_SHARE_BOARD_URL,
      document_sha256: 'b'.repeat(64),
      document_size: 144231,
      received_at: receipt.document_received_at.board,
    },
    report: {
      ...common,
      contract: 'stock-share-report-fact/v1' as const,
      source_id: 'moutai-share-report/v1' as const,
      parser_version: '600519-share-report/v1' as const,
      report_period_start: '2026-01-01',
      report_period_end: '2026-06-30',
      prior_as_of: '2025-12-31',
      prior_total_shares: '1252270215',
      reported_cancelled_shares: '2188614',
      period_end_total_shares: '1250081601',
      main_table_period_end_total: '1250081601.00',
      main_table_prior_total: '1252270215.00',
      referenced_notice_id: '临2026-021' as const,
      referenced_notice_published_on: '2026-05-28',
      cancelled_on: null,
      cancellation_status: 'reported_completed' as const,
      document_published_on: null,
      document_url: STOCK_SHARE_REPORT_URL,
      document_sha256: 'c'.repeat(64),
      document_size: 832321,
      received_at: receipt.document_received_at.interim,
    },
  };
  return sealStockShareFixture({
    contract: 'stock-share-evidence-read/v1',
    instrument_id: STOCK_SHARE_EVIDENCE_ID,
    checked_at: '2026-10-26T01:00:05.1234567Z',
    source_clock_basis: 'latest_receipt',
    state: 'stored',
    snapshot_id: '0'.repeat(64),
    first_receipt: structuredClone(receipt),
    latest_receipt: receipt,
    evidence,
    semantic_input: stockShareSemanticInput(evidence),
  });
}
export const stockShareEvidenceEmpty = (): StockShareEvidenceResponse => ({
  contract: 'stock-share-evidence-read/v1',
  instrument_id: STOCK_SHARE_EVIDENCE_ID,
  checked_at: '2026-10-26T01:00:05Z',
  source_clock_basis: 'latest_receipt',
  state: 'not_collected',
  snapshot_id: null,
  first_receipt: null,
  latest_receipt: null,
  evidence: null,
  semantic_input: null,
});
export const installStockShareCrypto = () => vi.stubGlobal('crypto', webcrypto);
export const stockShareResponse = (value: unknown = stockShareEvidenceFixture(), status = 200) =>
  new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
