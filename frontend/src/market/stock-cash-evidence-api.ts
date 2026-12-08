import { apiFetch } from '../platform/api-fetch';
import { coverageDay, coverageMicros } from './market-coverage-api';

export const STOCK_CASH_EVIDENCE_ID = 'XSHG:600519';
export const STOCK_CASH_NOTICE_URLS = {
  interim: [
    'https://www.moutaichina.com/mtgf/articleFileDir/2025-12/24/ae7bce82cd4d48328d993c00ac6f6882.pdf',
  ],
  annual: [
    'https://www.moutaichina.com/mtgf/attachDir/2026/06/2026062214215259014.pdf',
    'https://www.moutaichina.com/mtgf/articleFileDir/2026-06/22/f7c1dbdf7142475d84269482757fd72d.pdf',
  ],
} as const;
export const STOCK_CASH_REVISION_URL =
  'https://www.moutaichina.com/mtgf/articleFileDir/2026-06/05/8b46ae8a649943878fa20662da4aa51d.pdf';
export const STOCK_CASH_REPORT_URL =
  'https://www.moutaichina.com/mtgf/articleFileDir/2026-04/17/07cf01cc11a14ea18cfadf9ebe2a4eb3.pdf';

type Document = {
  document_url: string;
  document_sha256: string;
  document_size: number;
  received_at: string;
};
type Unverified = { payment_status: 'unverified'; economic_coverage: 'unverified' };
export type StockCashNotice = Document &
  Unverified & {
    contract: 'stock-cash-implementation-notice/v1';
    source_id: 'moutai-cash-implementation-notice/v1';
    parser_version: '600519-cash-notice/v1';
    instrument_id: typeof STOCK_CASH_EVIDENCE_ID;
    issuer_name: '贵州茅台酒股份有限公司';
    notice_id: string;
    published_on: string;
    fiscal_year: 2025;
    fiscal_period: 'interim' | 'annual';
    scheduled_record_date: string;
    scheduled_ex_date: string;
    scheduled_payment_date: string;
    gross_cash_per_ex_date_share: string;
    currency: 'CNY';
    cash_unit: 'yuan_per_ex_date_share';
    differential_distribution: false;
    terms_status: 'implementation_notice';
    implementation_status: 'unverified';
  };
export type StockCashRevision = Document &
  Unverified & {
    contract: 'stock-cash-revision-notice/v1';
    source_id: 'moutai-cash-revision-notice/v1';
    parser_version: '600519-cash-revision/v1';
    instrument_id: typeof STOCK_CASH_EVIDENCE_ID;
    issuer_name: '贵州茅台酒股份有限公司';
    notice_id: '临2026-022';
    published_on: '2026-06-03';
    fiscal_year: 2025;
    fiscal_period: 'annual';
    prior_basis_on: string;
    board_approved_on: string;
    cancellation_on: string;
    original_cash_per_share: string;
    original_total_shares: number;
    original_excluded_shares: number;
    original_eligible_shares: number;
    original_intended_total_cash: string;
    cancelled_shares: number;
    adjusted_cash_per_share: string;
    adjusted_total_shares: number;
    adjusted_excluded_shares: 0;
    adjusted_eligible_shares: number;
    adjusted_rounded_total_cash: string;
    currency: 'CNY';
    cash_unit: 'yuan_per_share';
    terms_status: 'revision_notice';
    implementation_status: 'unverified';
  };
export type StockCashConfirmation = Document &
  Unverified & {
    contract: '600519-cash-report-confirmation/v1';
    instrument_id: typeof STOCK_CASH_EVIDENCE_ID;
    report_year: 2025;
    fiscal_year: 2025;
    fiscal_period: 'interim';
    reported_cash_per_10_shares: string;
    implemented_on: string;
    implementation_status: 'reported_completed';
    implementation_precision: 'day';
    document_published_on: null;
  };
export type StockCashEvidenceProjection = {
  contract: 'stock-cash-evidence-projection/v1';
  purpose: 'display_only';
  interim_notice: StockCashNotice;
  annual_notice: StockCashNotice;
  revision: StockCashRevision;
  confirmation: StockCashConfirmation;
  economic_coverage: 'unverified';
  yield_ttm: null;
};
type Envelope = {
  contract: 'stock-cash-evidence-read/v1';
  scope: 'real';
  instrument_id: typeof STOCK_CASH_EVIDENCE_ID;
  checked_at: string;
};
export type StockCashEvidenceResponse = Envelope &
  (
    | {
        state: 'not_collected';
        snapshot_id: null;
        receipt_id: null;
        receipt_ordinal: null;
        recorded_at: null;
        started_at: null;
        completed_at: null;
        evidence: null;
      }
    | {
        state: 'stored';
        snapshot_id: string;
        receipt_id: string;
        receipt_ordinal: number;
        recorded_at: string;
        started_at: string;
        completed_at: string;
        evidence: StockCashEvidenceProjection;
      }
  );
export class StockCashEvidenceApiError extends Error {
  constructor(
    public readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    public readonly status: number,
  ) {
    super('STOCK_CASH_EVIDENCE_' + code);
    this.name = 'StockCashEvidenceApiError';
  }
}
export const stockCashEvidenceKey = (id: string) =>
  ['market', 'stock-cash-evidence', 'real', id] as const;
const fail = (): never => {
  throw new StockCashEvidenceApiError('INVALID_RESPONSE', 502);
};
const exact = (value: unknown, keys: readonly string[]): value is Record<string, unknown> =>
  typeof value === 'object' &&
  value !== null &&
  !Array.isArray(value) &&
  Reflect.ownKeys(value).length === keys.length &&
  keys.every((key) => Object.hasOwn(value, key));
const integer = (
  value: unknown,
  minimum: number,
  maximum = Number.MAX_SAFE_INTEGER,
): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= minimum && value <= maximum;
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
/** Compare original seven-digit UTC source clocks in 100ns units, not JS Date precision. */
export function stockCashEvidenceTicks(value: unknown): bigint | null {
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
function clock(value: unknown): bigint {
  return stockCashEvidenceTicks(value) ?? fail();
}
function localDay(value: bigint): string {
  return new Date(Number(value / 10_000n) + 8 * 3600_000).toISOString().slice(0, 10);
}
type Fraction = { n: bigint; d: bigint };
function decimal(value: unknown, maximum: bigint): Fraction {
  if (
    typeof value !== 'string' ||
    !/^(?:0|[1-9]\d{0,18})(?:\.\d{1,8})?$/.test(value) ||
    (value.includes('.') && value.endsWith('0'))
  )
    return fail();
  const [whole, fraction = ''] = value.split('.');
  const n = BigInt(whole + fraction),
    d = 10n ** BigInt(fraction.length);
  if (n <= 0n || n > maximum * d) return fail();
  return { n, d };
}
const sameAmount = (a: Fraction, b: Fraction) => a.n * b.d === b.n * a.d;
const rounded = (value: Fraction, digits: bigint) =>
  (2n * value.n * 10n ** digits + value.d) / (2n * value.d);
const unverified = (value: Record<string, unknown>) =>
  value.payment_status === 'unverified' && value.economic_coverage === 'unverified';
const docKeys = ['document_url', 'document_sha256', 'document_size', 'received_at'];
function document(
  value: Record<string, unknown>,
  start: bigint,
  end: bigint,
  maximum = 2 * 1024 * 1024,
) {
  if (
    !hash(value.document_sha256) ||
    !integer(value.document_size, 1, maximum) ||
    clock(value.received_at) < start ||
    clock(value.received_at) > end
  )
    return fail();
}
function notice(
  value: unknown,
  period: 'interim' | 'annual',
  start: bigint,
  end: bigint,
): StockCashNotice {
  if (
    !exact(value, [
      ...docKeys,
      'contract',
      'source_id',
      'parser_version',
      'instrument_id',
      'issuer_name',
      'notice_id',
      'published_on',
      'fiscal_year',
      'fiscal_period',
      'scheduled_record_date',
      'scheduled_ex_date',
      'scheduled_payment_date',
      'gross_cash_per_ex_date_share',
      'currency',
      'cash_unit',
      'differential_distribution',
      'terms_status',
      'implementation_status',
      'payment_status',
      'economic_coverage',
    ]) ||
    value.contract !== 'stock-cash-implementation-notice/v1' ||
    value.source_id !== 'moutai-cash-implementation-notice/v1' ||
    value.parser_version !== '600519-cash-notice/v1' ||
    value.instrument_id !== STOCK_CASH_EVIDENCE_ID ||
    value.issuer_name !== '贵州茅台酒股份有限公司' ||
    value.fiscal_year !== 2025 ||
    value.fiscal_period !== period ||
    value.notice_id !== (period === 'interim' ? '临2025-053' : '临2026-027') ||
    value.published_on !== (period === 'interim' ? '2025-12-11' : '2026-06-22') ||
    !STOCK_CASH_NOTICE_URLS[period].some((url) => url === value.document_url) ||
    value.currency !== 'CNY' ||
    value.cash_unit !== 'yuan_per_ex_date_share' ||
    value.differential_distribution !== false ||
    value.terms_status !== 'implementation_notice' ||
    value.implementation_status !== 'unverified' ||
    !unverified(value)
  )
    return fail();
  document(value, start, end);
  const dates = [
    value.scheduled_record_date,
    value.scheduled_ex_date,
    value.scheduled_payment_date,
  ];
  if (!dates.every(coverageDay)) return fail();
  const [record, ex, payment] = dates as string[];
  const published = period === 'interim' ? '2025-12-11' : '2026-06-22';
  if (
    !(published <= record && record < ex && ex <= payment) ||
    dates.some((day) => (day as string).slice(0, 4) !== published.slice(0, 4)) ||
    published > localDay(clock(value.received_at))
  )
    return fail();
  decimal(value.gross_cash_per_ex_date_share, 1000n);
  return value as StockCashNotice;
}
function revision(value: unknown, start: bigint, end: bigint): StockCashRevision {
  if (
    !exact(value, [
      ...docKeys,
      'contract',
      'source_id',
      'parser_version',
      'instrument_id',
      'issuer_name',
      'notice_id',
      'published_on',
      'fiscal_year',
      'fiscal_period',
      'prior_basis_on',
      'board_approved_on',
      'cancellation_on',
      'original_cash_per_share',
      'original_total_shares',
      'original_excluded_shares',
      'original_eligible_shares',
      'original_intended_total_cash',
      'cancelled_shares',
      'adjusted_cash_per_share',
      'adjusted_total_shares',
      'adjusted_excluded_shares',
      'adjusted_eligible_shares',
      'adjusted_rounded_total_cash',
      'currency',
      'cash_unit',
      'terms_status',
      'implementation_status',
      'payment_status',
      'economic_coverage',
    ]) ||
    value.contract !== 'stock-cash-revision-notice/v1' ||
    value.source_id !== 'moutai-cash-revision-notice/v1' ||
    value.parser_version !== '600519-cash-revision/v1' ||
    value.instrument_id !== STOCK_CASH_EVIDENCE_ID ||
    value.issuer_name !== '贵州茅台酒股份有限公司' ||
    value.notice_id !== '临2026-022' ||
    value.published_on !== '2026-06-03' ||
    value.fiscal_year !== 2025 ||
    value.fiscal_period !== 'annual' ||
    value.document_url !== STOCK_CASH_REVISION_URL ||
    value.currency !== 'CNY' ||
    value.cash_unit !== 'yuan_per_share' ||
    value.terms_status !== 'revision_notice' ||
    value.implementation_status !== 'unverified' ||
    !unverified(value)
  )
    return fail();
  document(value, start, end);
  const dates = [value.prior_basis_on, value.board_approved_on, value.cancellation_on];
  if (
    !dates.every(coverageDay) ||
    dates.some((day) => (day as string).slice(0, 4) !== '2026') ||
    !(
      String(value.prior_basis_on) <= String(value.board_approved_on) &&
      String(value.board_approved_on) <= String(value.cancellation_on) &&
      String(value.cancellation_on) <= value.published_on
    ) ||
    value.published_on > localDay(clock(value.received_at))
  )
    return fail();
  for (const key of [
    'original_total_shares',
    'original_eligible_shares',
    'cancelled_shares',
    'adjusted_total_shares',
    'adjusted_eligible_shares',
  ])
    if (!integer(value[key], 1, 10 ** 15)) return fail();
  if (!integer(value.original_excluded_shares, 0, 10 ** 15) || value.adjusted_excluded_shares !== 0)
    return fail();
  const v = value as StockCashRevision;
  if (
    v.original_total_shares - v.original_excluded_shares !== v.original_eligible_shares ||
    v.original_total_shares - v.cancelled_shares !== v.adjusted_total_shares ||
    v.adjusted_total_shares !== v.adjusted_eligible_shares
  )
    return fail();
  const original = decimal(v.original_cash_per_share, 1000n),
    intended = decimal(v.original_intended_total_cash, 10n ** 18n),
    adjusted = decimal(v.adjusted_cash_per_share, 1000n),
    total = decimal(v.adjusted_rounded_total_cash, 10n ** 18n);
  if (
    !sameAmount(
      {
        n: rounded({ n: original.n * BigInt(v.original_eligible_shares), d: original.d }, 2n),
        d: 100n,
      },
      intended,
    ) ||
    !sameAmount(
      {
        n: rounded({ n: intended.n, d: intended.d * BigInt(v.adjusted_eligible_shares) }, 5n),
        d: 100000n,
      },
      adjusted,
    ) ||
    !sameAmount(
      {
        n: rounded({ n: adjusted.n * BigInt(v.adjusted_eligible_shares), d: adjusted.d }, 2n),
        d: 100n,
      },
      total,
    )
  )
    return fail();
  return v;
}
function confirmation(value: unknown, start: bigint, end: bigint): StockCashConfirmation {
  if (
    !exact(value, [
      ...docKeys,
      'contract',
      'instrument_id',
      'report_year',
      'fiscal_year',
      'fiscal_period',
      'reported_cash_per_10_shares',
      'implemented_on',
      'implementation_status',
      'implementation_precision',
      'payment_status',
      'economic_coverage',
      'document_published_on',
    ]) ||
    value.contract !== '600519-cash-report-confirmation/v1' ||
    value.instrument_id !== STOCK_CASH_EVIDENCE_ID ||
    value.report_year !== 2025 ||
    value.fiscal_year !== 2025 ||
    value.fiscal_period !== 'interim' ||
    value.implementation_status !== 'reported_completed' ||
    value.implementation_precision !== 'day' ||
    value.document_published_on !== null ||
    value.document_url !== STOCK_CASH_REPORT_URL ||
    !unverified(value) ||
    !coverageDay(value.implemented_on) ||
    !value.implemented_on.startsWith('2025-')
  )
    return fail();
  document(value, start, end, 4 * 1024 * 1024);
  if (
    value.implemented_on > localDay(clock(value.received_at)) ||
    localDay(clock(value.received_at)) <= '2025-12-31'
  )
    return fail();
  decimal(value.reported_cash_per_10_shares, 10000n);
  return value as StockCashConfirmation;
}
export function parseStockCashEvidence(value: unknown, id: string): StockCashEvidenceResponse {
  if (id !== STOCK_CASH_EVIDENCE_ID) throw new StockCashEvidenceApiError('INVALID_OPTIONS', 422);
  try {
    if (
      !exact(value, [
        'contract',
        'scope',
        'instrument_id',
        'checked_at',
        'state',
        'snapshot_id',
        'receipt_id',
        'receipt_ordinal',
        'recorded_at',
        'started_at',
        'completed_at',
        'evidence',
      ]) ||
      value.contract !== 'stock-cash-evidence-read/v1' ||
      value.scope !== 'real' ||
      value.instrument_id !== id
    )
      return fail();
    const checked = clock(value.checked_at);
    const anchors = [
      'snapshot_id',
      'receipt_id',
      'receipt_ordinal',
      'recorded_at',
      'started_at',
      'completed_at',
      'evidence',
    ];
    if (value.state === 'not_collected') {
      if (!anchors.every((key) => value[key] === null)) return fail();
      return value as StockCashEvidenceResponse;
    }
    if (
      value.state !== 'stored' ||
      !hash(value.snapshot_id) ||
      !hash(value.receipt_id) ||
      !integer(value.receipt_ordinal, 1)
    )
      return fail();
    const start = clock(value.started_at),
      end = clock(value.completed_at),
      recorded = clock(value.recorded_at);
    if (
      start > end ||
      end > recorded ||
      recorded > checked ||
      end - start > 550_000_000n ||
      recorded - end > 3_000_000_000n
    )
      return fail();
    const e = value.evidence;
    if (
      !exact(e, [
        'contract',
        'purpose',
        'interim_notice',
        'annual_notice',
        'revision',
        'confirmation',
        'economic_coverage',
        'yield_ttm',
      ]) ||
      e.contract !== 'stock-cash-evidence-projection/v1' ||
      e.purpose !== 'display_only' ||
      e.economic_coverage !== 'unverified' ||
      e.yield_ttm !== null
    )
      return fail();
    const interim = notice(e.interim_notice, 'interim', start, end),
      annual = notice(e.annual_notice, 'annual', start, end),
      revised = revision(e.revision, start, end),
      confirmed = confirmation(e.confirmation, start, end);
    const documents = [interim, annual, revised, confirmed];
    if (
      documents.reduce((total, source) => total + source.document_size, 0) > 4 * 1024 * 1024 ||
      documents.some(
        (source, index) =>
          index > 0 && clock(source.received_at) < clock(documents[index - 1].received_at),
      )
    )
      return fail();
    const perTen = decimal(confirmed.reported_cash_per_10_shares, 10000n);
    if (
      interim.scheduled_ex_date !== confirmed.implemented_on ||
      !sameAmount(decimal(interim.gross_cash_per_ex_date_share, 1000n), {
        n: perTen.n,
        d: perTen.d * 10n,
      }) ||
      annual.published_on <= revised.published_on ||
      !sameAmount(
        decimal(annual.gross_cash_per_ex_date_share, 1000n),
        decimal(revised.adjusted_cash_per_share, 1000n),
      )
    )
      return fail();
    return value as StockCashEvidenceResponse;
  } catch {
    return fail();
  }
}
function canonical(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  if (typeof value === 'object' && value !== null) {
    const object = value as Record<string, unknown>;
    return (
      '{' +
      Object.keys(object)
        .sort()
        .map((key) => JSON.stringify(key) + ':' + canonical(object[key]))
        .join(',') +
      '}'
    );
  }
  return JSON.stringify(value);
}
/** Public semantic facts only; private raw-byte receipt identity remains opaque. */
export async function verifyStockCashEvidenceSnapshot(
  value: StockCashEvidenceResponse,
): Promise<void> {
  if (value.state !== 'stored') return;
  const facts = Object.fromEntries(
    (['interim_notice', 'annual_notice', 'revision', 'confirmation'] as const).map((key) => {
      const fact = { ...value.evidence[key] } as Record<string, unknown>;
      delete fact.received_at;
      return [key, fact];
    }),
  );
  const raw = new TextEncoder().encode(
    canonical({
      contract: 'stock-cash-evidence-semantic/v1',
      instrument_id: STOCK_CASH_EVIDENCE_ID,
      facts,
    }),
  );
  try {
    const hashBytes = await crypto.subtle.digest('SHA-256', raw);
    const hashValue = Array.from(new Uint8Array(hashBytes), (byte) =>
      byte.toString(16).padStart(2, '0'),
    ).join('');
    if (hashValue !== value.snapshot_id) return fail();
  } catch {
    return fail();
  }
}
export async function getStockCashEvidence(
  id: string,
  signal?: AbortSignal,
): Promise<StockCashEvidenceResponse> {
  if (id !== STOCK_CASH_EVIDENCE_ID) throw new StockCashEvidenceApiError('INVALID_OPTIONS', 422);
  signal?.throwIfAborted();
  try {
    const response = await apiFetch(
      `/api/v1/instruments/${encodeURIComponent(id)}/stock-cash-evidence`,
      {
        method: 'GET',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
        signal,
      },
    );
    signal?.throwIfAborted();
    if (!response.ok) throw new StockCashEvidenceApiError('UNAVAILABLE', response.status);
    let value: unknown;
    try {
      value = await response.json();
    } catch {
      return fail();
    }
    signal?.throwIfAborted();
    const parsed = parseStockCashEvidence(value, id);
    await verifyStockCashEvidenceSnapshot(parsed);
    signal?.throwIfAborted();
    return parsed;
  } catch (error) {
    signal?.throwIfAborted();
    if (error instanceof StockCashEvidenceApiError) throw error;
    throw new StockCashEvidenceApiError('UNAVAILABLE', 0);
  }
}
