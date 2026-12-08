import { apiFetch } from '../platform/api-fetch';
import { coverageDay, coverageMicros } from './market-coverage-api';

export const STOCK_SHARE_EVIDENCE_ID = 'XSHG:600519';
export const STOCK_SHARE_BOARD_URL =
  'https://www.moutaichina.com/mtgf/articleFileDir/2026-06/12/d7a4edcf1975466585f4c631bfa3296f.pdf';
export const STOCK_SHARE_REPORT_URL =
  'https://www.moutaichina.com/mtgf/articleFileDir/2026-08/17/4e7fcb11527a431daae2e84ef6f5864f.pdf';
type Source = {
  instrument_id: typeof STOCK_SHARE_EVIDENCE_ID;
  issuer_name: '贵州茅台酒股份有限公司';
  unit: 'share';
  date_precision: 'day';
  share_history_coverage: 'unverified';
  holder_conversion_coverage: 'unverified';
  document_url: string;
  document_sha256: string;
  document_size: number;
  received_at: string;
};
export type StockShareCancellation = Source & {
  contract: 'stock-share-cancellation-confirmation/v1';
  source_id: 'moutai-share-cancellation/v1';
  parser_version: '600519-share-board/v1';
  notice_id: '临2026-025';
  meeting_on: string;
  published_on: string;
  cancelled_on: string;
  prior_total_shares: string;
  cancelled_shares: string;
  result_total_shares: string;
  confirmation_status: 'reported_completed';
  registration_completion: 'unverified';
};
export type StockShareReport = Source & {
  contract: 'stock-share-report-fact/v1';
  source_id: 'moutai-share-report/v1';
  parser_version: '600519-share-report/v1';
  report_period_start: string;
  report_period_end: string;
  prior_as_of: string;
  prior_total_shares: string;
  reported_cancelled_shares: string;
  period_end_total_shares: string;
  main_table_period_end_total: string;
  main_table_prior_total: string;
  referenced_notice_id: '临2026-021';
  referenced_notice_published_on: string;
  cancelled_on: null;
  cancellation_status: 'reported_completed';
  document_published_on: null;
};
export type StockShareEvidenceProjection = {
  contract: 'stock-share-evidence-projection/v1';
  purpose: 'display_only';
  cancellation: StockShareCancellation;
  report: StockShareReport;
  share_history_coverage: 'unverified';
  holder_conversion_coverage: 'unverified';
};
export type StockShareReceipt = {
  id: string;
  ordinal: number;
  recorded_at: string;
  started_at: string;
  completed_at: string;
  document_received_at: { board: string; interim: string };
};
export type StockShareSemanticInput = {
  contract: 'stock-share-evidence-semantic/v1';
  instrument_id: typeof STOCK_SHARE_EVIDENCE_ID;
  facts: {
    cancellation: Omit<StockShareCancellation, 'received_at'>;
    report: Omit<StockShareReport, 'received_at'>;
  };
};
type Envelope = {
  contract: 'stock-share-evidence-read/v1';
  instrument_id: typeof STOCK_SHARE_EVIDENCE_ID;
  checked_at: string;
  source_clock_basis: 'latest_receipt';
};
export type StockShareEvidenceResponse = Envelope &
  (
    | {
        state: 'not_collected';
        snapshot_id: null;
        first_receipt: null;
        latest_receipt: null;
        evidence: null;
        semantic_input: null;
      }
    | {
        state: 'stored';
        snapshot_id: string;
        first_receipt: StockShareReceipt;
        latest_receipt: StockShareReceipt;
        evidence: StockShareEvidenceProjection;
        semantic_input: StockShareSemanticInput;
      }
  );
export class StockShareEvidenceApiError extends Error {
  constructor(
    public readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    public readonly status: number,
  ) {
    super('STOCK_SHARE_EVIDENCE_' + code);
    this.name = 'StockShareEvidenceApiError';
  }
}
export const stockShareEvidenceKey = (id: string) =>
  ['market', 'stock-share-evidence', 'real', id] as const;
const fail = (): never => {
  throw new StockShareEvidenceApiError('INVALID_RESPONSE', 502);
};
const exact = (value: unknown, keys: readonly string[]): value is Record<string, unknown> =>
  typeof value === 'object' &&
  value !== null &&
  !Array.isArray(value) &&
  Reflect.ownKeys(value).length === keys.length &&
  keys.every((key) => Object.hasOwn(value, key));
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const integer = (value: unknown, maximum = Number.MAX_SAFE_INTEGER): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 1 && value <= maximum;
/** Preserve all seven original UTC fractional digits when comparing source receipts. */
export function stockShareEvidenceTicks(value: unknown): bigint | null {
  if (
    typeof value !== 'string' ||
    !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,7})?(?:Z|\+00:00)$/.test(value)
  )
    return null;
  const base = coverageMicros(value.slice(0, 19) + 'Z');
  return base === null
    ? null
    : base * 10n + BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(7, '0'));
}
const clock = (value: unknown) => stockShareEvidenceTicks(value) ?? fail();
const localDay = (value: unknown) =>
  new Date(Number(clock(value) / 10_000n) + 8 * 3600_000).toISOString().slice(0, 10);
function shares(value: unknown): bigint {
  if (typeof value !== 'string' || !/^[1-9]\d{0,15}$/.test(value)) return fail();
  const number = BigInt(value);
  return number <= 10n ** 15n ? number : fail();
}
const sourceKeys = [
  'instrument_id',
  'issuer_name',
  'unit',
  'date_precision',
  'share_history_coverage',
  'holder_conversion_coverage',
  'document_url',
  'document_sha256',
  'document_size',
  'received_at',
];
function source(value: Record<string, unknown>, maximum: number) {
  if (
    value.instrument_id !== STOCK_SHARE_EVIDENCE_ID ||
    value.issuer_name !== '贵州茅台酒股份有限公司' ||
    value.unit !== 'share' ||
    value.date_precision !== 'day' ||
    value.share_history_coverage !== 'unverified' ||
    value.holder_conversion_coverage !== 'unverified' ||
    !hash(value.document_sha256) ||
    !integer(value.document_size, maximum)
  )
    return fail();
  clock(value.received_at);
}
function cancellation(value: unknown): StockShareCancellation {
  if (
    !exact(value, [
      ...sourceKeys,
      'contract',
      'source_id',
      'parser_version',
      'notice_id',
      'meeting_on',
      'published_on',
      'cancelled_on',
      'prior_total_shares',
      'cancelled_shares',
      'result_total_shares',
      'confirmation_status',
      'registration_completion',
    ]) ||
    value.contract !== 'stock-share-cancellation-confirmation/v1' ||
    value.source_id !== 'moutai-share-cancellation/v1' ||
    value.parser_version !== '600519-share-board/v1' ||
    value.notice_id !== '临2026-025' ||
    value.meeting_on !== '2026-06-11' ||
    value.published_on !== '2026-06-12' ||
    value.confirmation_status !== 'reported_completed' ||
    value.registration_completion !== 'unverified' ||
    value.document_url !== STOCK_SHARE_BOARD_URL ||
    !coverageDay(value.cancelled_on) ||
    value.cancelled_on < '2026-01-01' ||
    value.cancelled_on > value.meeting_on
  )
    return fail();
  source(value, 1024 * 1024);
  if (
    value.published_on > localDay(value.received_at) ||
    shares(value.prior_total_shares) - shares(value.cancelled_shares) !==
      shares(value.result_total_shares)
  )
    return fail();
  return value as StockShareCancellation;
}
function report(value: unknown): StockShareReport {
  if (
    !exact(value, [
      ...sourceKeys,
      'contract',
      'source_id',
      'parser_version',
      'report_period_start',
      'report_period_end',
      'prior_as_of',
      'prior_total_shares',
      'reported_cancelled_shares',
      'period_end_total_shares',
      'main_table_period_end_total',
      'main_table_prior_total',
      'referenced_notice_id',
      'referenced_notice_published_on',
      'cancelled_on',
      'cancellation_status',
      'document_published_on',
    ]) ||
    value.contract !== 'stock-share-report-fact/v1' ||
    value.source_id !== 'moutai-share-report/v1' ||
    value.parser_version !== '600519-share-report/v1' ||
    value.report_period_start !== '2026-01-01' ||
    value.report_period_end !== '2026-06-30' ||
    value.prior_as_of !== '2025-12-31' ||
    value.referenced_notice_id !== '临2026-021' ||
    value.referenced_notice_published_on !== '2026-05-28' ||
    value.cancelled_on !== null ||
    value.cancellation_status !== 'reported_completed' ||
    value.document_published_on !== null ||
    value.document_url !== STOCK_SHARE_REPORT_URL
  )
    return fail();
  source(value, 2 * 1024 * 1024);
  if (
    value.report_period_end > localDay(value.received_at) ||
    shares(value.prior_total_shares) - shares(value.reported_cancelled_shares) !==
      shares(value.period_end_total_shares) ||
    value.main_table_period_end_total !== value.period_end_total_shares + '.00' ||
    value.main_table_prior_total !== value.prior_total_shares + '.00'
  )
    return fail();
  return value as StockShareReport;
}
function receipt(value: unknown, checked: bigint): StockShareReceipt {
  if (
    !exact(value, [
      'id',
      'ordinal',
      'recorded_at',
      'started_at',
      'completed_at',
      'document_received_at',
    ]) ||
    !hash(value.id) ||
    !integer(value.ordinal) ||
    !exact(value.document_received_at, ['board', 'interim'])
  )
    return fail();
  const start = clock(value.started_at),
    board = clock(value.document_received_at.board),
    interim = clock(value.document_received_at.interim),
    end = clock(value.completed_at),
    recorded = clock(value.recorded_at);
  if (
    !(
      start <= board &&
      board <= interim &&
      interim <= end &&
      end <= recorded &&
      recorded <= checked
    ) ||
    end - start > 500_000_000n ||
    recorded - end > 3_000_000_000n
  )
    return fail();
  return value as StockShareReceipt;
}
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
export function stockShareSemanticInput(
  evidence: StockShareEvidenceProjection,
): StockShareSemanticInput {
  const facts = Object.fromEntries(
    (['cancellation', 'report'] as const).map((key) => {
      const row = { ...evidence[key] } as Record<string, unknown>;
      delete row.received_at;
      return [key, row];
    }),
  );
  return {
    contract: 'stock-share-evidence-semantic/v1',
    instrument_id: STOCK_SHARE_EVIDENCE_ID,
    facts,
  } as StockShareSemanticInput;
}
export function parseStockShareEvidence(value: unknown, id: string): StockShareEvidenceResponse {
  if (id !== STOCK_SHARE_EVIDENCE_ID) throw new StockShareEvidenceApiError('INVALID_OPTIONS', 422);
  try {
    if (
      !exact(value, [
        'contract',
        'instrument_id',
        'checked_at',
        'state',
        'snapshot_id',
        'source_clock_basis',
        'first_receipt',
        'latest_receipt',
        'evidence',
        'semantic_input',
      ]) ||
      value.contract !== 'stock-share-evidence-read/v1' ||
      value.instrument_id !== id ||
      value.source_clock_basis !== 'latest_receipt'
    )
      return fail();
    const checked = clock(value.checked_at);
    if (value.state === 'not_collected') {
      if (
        !['snapshot_id', 'first_receipt', 'latest_receipt', 'evidence', 'semantic_input'].every(
          (key) => value[key] === null,
        )
      )
        return fail();
      return value as StockShareEvidenceResponse;
    }
    if (value.state !== 'stored' || !hash(value.snapshot_id)) return fail();
    const first = receipt(value.first_receipt, checked),
      latest = receipt(value.latest_receipt, checked);
    if (
      first.id === latest.id
        ? canonical(first) !== canonical(latest)
        : first.ordinal >= latest.ordinal ||
          clock(first.recorded_at) >= clock(latest.recorded_at) ||
          clock(first.completed_at) >= clock(latest.started_at)
    )
      return fail();
    const evidence = value.evidence;
    if (
      !exact(evidence, [
        'contract',
        'purpose',
        'cancellation',
        'report',
        'share_history_coverage',
        'holder_conversion_coverage',
      ]) ||
      evidence.contract !== 'stock-share-evidence-projection/v1' ||
      evidence.purpose !== 'display_only' ||
      evidence.share_history_coverage !== 'unverified' ||
      evidence.holder_conversion_coverage !== 'unverified'
    )
      return fail();
    const left = cancellation(evidence.cancellation),
      right = report(evidence.report);
    if (
      left.prior_total_shares !== right.prior_total_shares ||
      left.cancelled_shares !== right.reported_cancelled_shares ||
      left.result_total_shares !== right.period_end_total_shares ||
      left.cancelled_on < right.report_period_start ||
      left.cancelled_on > right.report_period_end ||
      left.document_size + right.document_size > 2 * 1024 * 1024 ||
      left.received_at !== latest.document_received_at.board ||
      right.received_at !== latest.document_received_at.interim ||
      localDay(first.document_received_at.board) < left.published_on ||
      localDay(first.document_received_at.interim) < right.report_period_end ||
      canonical(value.semantic_input) !==
        canonical(stockShareSemanticInput(evidence as StockShareEvidenceProjection))
    )
      return fail();
    return value as StockShareEvidenceResponse;
  } catch {
    return fail();
  }
}
/** Recompute only public semantic input, never the opaque private receipt digest or PDF bytes. */
export async function verifyStockShareEvidenceSnapshot(
  value: StockShareEvidenceResponse,
): Promise<void> {
  if (value.state !== 'stored') return;
  try {
    const bytes = await crypto.subtle.digest(
      'SHA-256',
      new TextEncoder().encode(canonical(value.semantic_input)),
    );
    const digest = Array.from(new Uint8Array(bytes), (byte) =>
      byte.toString(16).padStart(2, '0'),
    ).join('');
    if (digest !== value.snapshot_id) return fail();
  } catch {
    return fail();
  }
}
export async function getStockShareEvidence(
  id: string,
  signal?: AbortSignal,
): Promise<StockShareEvidenceResponse> {
  if (id !== STOCK_SHARE_EVIDENCE_ID) throw new StockShareEvidenceApiError('INVALID_OPTIONS', 422);
  signal?.throwIfAborted();
  try {
    const response = await apiFetch(
      `/api/v1/instruments/${encodeURIComponent(id)}/stock-share-evidence`,
      {
        method: 'GET',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
        signal,
      },
    );
    signal?.throwIfAborted();
    if (!response.ok) throw new StockShareEvidenceApiError('UNAVAILABLE', response.status);
    let value: unknown;
    try {
      value = await response.json();
    } catch {
      return fail();
    }
    signal?.throwIfAborted();
    const parsed = parseStockShareEvidence(value, id);
    await verifyStockShareEvidenceSnapshot(parsed);
    signal?.throwIfAborted();
    return parsed;
  } catch (error) {
    signal?.throwIfAborted();
    if (error instanceof StockShareEvidenceApiError) throw error;
    throw new StockShareEvidenceApiError('UNAVAILABLE', 0);
  }
}
