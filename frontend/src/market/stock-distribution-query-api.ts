import { apiFetch } from '../platform/api-fetch';
/** Display-only fixed-query history. Neither enumeration nor hashes prove payment. */
export const STOCK_QUERY_ID = 'XSHG:600519';
export const STOCK_QUERY_SCOPE_HASH =
  'd3d46a4433f68fee55b8b6c5cea21608e0dfd6dfbf3d25f8ccd06f92795ca1f9';
export const STOCK_QUERY_REASON =
  '仅完整枚举本次固定查询的来源记录；实施、支付、完整经济历史及TTM覆盖均未核验。';
export const STOCK_QUERY_EMPTY_REASON = '尚未保存独立分红查询；空列表不代表无分红或完整历史。';
export const STOCK_QUERY_SCOPE = [
  ['sqlId', 'COMMON_SSE_CP_GPJCTPZ_GPLB_LRFP_FH_L'],
  ['isPagination', 'true'],
  ['COMPANY_CODE', '600519'],
  ['IS_STAR', '0'],
  ['CONDITION_ZBA', '1'],
  ['CONDITION_ZBB', ''],
] as const;
export const STOCK_QUERY_RAW_FIELDS = [
  'A_AFTR_TAX_DIV',
  'A_BEFR_TAX_DIV',
  'A_DIV_DATE',
  'A_DIV_TOT',
  'A_REG_DATE',
  'A_STOCK_CODE',
  'A_STOCK_VOL',
  'B_AFTR_TAX_DIV',
  'B_BEFR_TAX_DIV',
  'B_DIV_DATE',
  'B_DIV_TOT',
  'B_REG_DATE',
  'B_STOCK_CODE',
  'B_STOCK_VOL',
  'COMPANY_ABBR',
  'COMPANY_CODE',
  'EXCHANGE_RATE',
  'FULL_NAME',
  'ISSUE_VOL',
  'NUM',
  'OPEN_PRICE',
  'PRE_CLOSE_PRICE',
] as const;

export type StockQueryItem = {
  position: number;
  record_date: string;
  ex_date: string;
  gross_cash_per_share: string;
  currency: 'CNY';
  cash_unit: 'yuan_per_share';
  raw_fields: [string, string | null][];
  status: 'reported';
  implementation_status: 'unverified';
  payment_status: 'unverified';
};
export type StockQueryContext = {
  snapshot_id: string;
  receipt_id: string;
  query_scope_hash: typeof STOCK_QUERY_SCOPE_HASH;
  limit: number;
  offset: number;
};
type QueryTimes = { started_at: string; completed_at: string; recorded_at: string };
export type StockQuerySnapshot = QueryTimes & {
  id: string;
  source_contract: 'sse-stock-distribution-query/v1';
  parser_version: '600519-distribution-query/v1';
  query_scope: [string, string][];
  total_reported: number;
  listing_complete_for_query: true;
  economic_history_complete: 'unverified';
  ttm_coverage: 'unverified';
  ttm_cash_per_share: null;
  ttm_yield: null;
  server_snapshot_atomicity: 'unverified';
};
export type StockQueryEvidencePage = {
  page_no: number;
  total: number;
  request_url: string;
  raw_sha256: string;
  raw_size: number;
  received_at: string;
  metadata_digest: string;
};
export type StockQueryReceipt = QueryTimes & {
  id: string;
  ordinal: number;
  rounds: { number: number; pages: StockQueryEvidencePage[] }[];
};
type QueryBase = {
  contract: 'stock-distribution-query-read/v1';
  instrument_id: typeof STOCK_QUERY_ID;
  checked_at: string;
};
export type StockQueryPage = QueryBase & {
  data_mode: 'real';
  quality: { status: 'partial'; reason_code: 'STOCK_DISTRIBUTION_QUERY_LISTING'; reason: string };
  context: StockQueryContext;
  snapshot: StockQuerySnapshot;
  receipt: StockQueryReceipt;
  items: StockQueryItem[];
  next_cursor: string | null;
};
export type StockQueryEmpty = QueryBase & {
  data_mode: 'unavailable';
  quality: {
    status: 'not_collected';
    reason_code: 'STOCK_DISTRIBUTION_QUERY_NOT_COLLECTED';
    reason: string;
  };
  context: null;
  snapshot: null;
  receipt: null;
  items: [];
  next_cursor: null;
};
export type StockQueryResponse = StockQueryPage | StockQueryEmpty;
export type StockQueryRequest = { cursor: string; previous: StockQueryPage };
export class StockQueryApiError extends Error {
  constructor(
    public code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    public status: number,
  ) {
    super(code);
    this.name = 'StockQueryApiError';
  }
}
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: unknown, fields: string[]): v is Record<string, unknown> =>
  object(v) && Object.keys(v).length === fields.length && fields.every((k) => k in v);
const hash = (v: unknown): v is string =>
  typeof v === 'string' && v.length === 64 && /^[0-9a-f]{64}$/.test(v);
const integer = (v: unknown, lo: number, hi: number): v is number =>
  Number.isSafeInteger(v) && Number(v) >= lo && Number(v) <= hi;
const canonical = (v: unknown): string =>
  JSON.stringify(v, (_key, item) =>
    object(item)
      ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : item,
  );
const same = (a: unknown, b: unknown) => canonical(a) === canonical(b);
const scope = (v: unknown): boolean =>
  Array.isArray(v) &&
  v.length === 6 &&
  v.every(
    (pair, index) =>
      Array.isArray(pair) &&
      pair.length === 2 &&
      pair[0] === STOCK_QUERY_SCOPE[index][0] &&
      pair[1] === STOCK_QUERY_SCOPE[index][1],
  );
function day(v: unknown): v is string {
  return (
    typeof v === 'string' &&
    v.length === 10 &&
    /^\d{4}-\d{2}-\d{2}$/.test(v) &&
    Number.isFinite(Date.parse(v)) &&
    new Date(v).toISOString().slice(0, 10) === v
  );
}
function utc(v: unknown): v is string {
  return (
    typeof v === 'string' &&
    v.trim() === v &&
    /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(v) &&
    day(v.slice(0, 10)) &&
    Number.isFinite(Date.parse(v))
  );
}
export function stockQueryMicros(v: string): bigint {
  const fraction = v.match(/\.(\d+)/)?.[1] ?? '';
  return BigInt(Date.parse(v)) * 1000n + BigInt(fraction.padEnd(6, '0').slice(3));
}
function cash(v: unknown): v is string {
  if (
    typeof v !== 'string' ||
    v.trim() !== v ||
    v.length > 1024 ||
    !/^(?:0|[1-9]\d{0,4})(?:\.\d+)?$/.test(v)
  )
    return false;
  const [whole, part = ''] = v.split('.');
  const effective = part.replace(/0+$/, '');
  if (effective.length > 12) return false;
  const scaled = BigInt(whole + effective.padEnd(12, '0'));
  return scaled > 0n && scaled <= 10_000n * 10n ** 12n;
}
const scaledCash = (v: string) => {
  const [whole, part = ''] = v.split('.');
  return BigInt(whole + part.replace(/0+$/, '').padEnd(12, '0'));
};
const times = (v: Record<string, unknown>): boolean =>
  utc(v.started_at) &&
  utc(v.completed_at) &&
  utc(v.recorded_at) &&
  v.started_at.startsWith('2026-') &&
  v.completed_at.startsWith('2026-') &&
  stockQueryMicros(v.started_at) <= stockQueryMicros(v.completed_at) &&
  stockQueryMicros(v.completed_at) - stockQueryMicros(v.started_at) <= 45_000_000n &&
  stockQueryMicros(v.completed_at) <= stockQueryMicros(v.recorded_at) &&
  stockQueryMicros(v.recorded_at) - stockQueryMicros(v.completed_at) <= 120_000_000n;
export function stockQueryPageUrl(page: number): string {
  return `https://query.sse.com.cn/commonQuery.do?${STOCK_QUERY_SCOPE.map(([k, v]) => `${k}=${v}`).join('&')}&pageHelp.pageSize=5&pageHelp.pageNo=${page}&pageHelp.beginPage=${page}&pageHelp.endPage=${page}&pageHelp.cacheSize=1`;
}
function item(v: unknown): v is StockQueryItem {
  if (
    !exact(v, [
      'position',
      'record_date',
      'ex_date',
      'gross_cash_per_share',
      'currency',
      'cash_unit',
      'raw_fields',
      'status',
      'implementation_status',
      'payment_status',
    ]) ||
    !integer(v.position, 1, 40) ||
    !day(v.record_date) ||
    !day(v.ex_date) ||
    v.record_date < '2001-08-27' ||
    v.record_date > v.ex_date ||
    !cash(v.gross_cash_per_share) ||
    v.currency !== 'CNY' ||
    v.cash_unit !== 'yuan_per_share' ||
    v.status !== 'reported' ||
    v.implementation_status !== 'unverified' ||
    v.payment_status !== 'unverified' ||
    !Array.isArray(v.raw_fields) ||
    v.raw_fields.length < 22 ||
    v.raw_fields.length > 64
  )
    return false;
  const pairs = v.raw_fields;
  if (
    !pairs.every(
      (p) =>
        Array.isArray(p) &&
        p.length === 2 &&
        typeof p[0] === 'string' &&
        p[0].trim() === p[0] &&
        /^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(p[0]) &&
        (p[1] === null || (typeof p[1] === 'string' && p[1].length <= 1024)),
    )
  )
    return false;
  const keys = pairs.map((p: [string, unknown]) => p[0]);
  if (
    !same(keys, [...new Set(keys)].sort()) ||
    !STOCK_QUERY_RAW_FIELDS.every((k) => keys.includes(k))
  )
    return false;
  const raw = Object.fromEntries(pairs) as Record<string, string | null>;
  return (
    STOCK_QUERY_RAW_FIELDS.every((k) => typeof raw[k] === 'string') &&
    raw.COMPANY_CODE === '600519' &&
    raw.A_STOCK_CODE === '600519' &&
    raw.COMPANY_ABBR === '贵州茅台' &&
    raw.NUM === String(v.position) &&
    raw.A_REG_DATE === v.record_date.replaceAll('-', '') &&
    raw.A_DIV_DATE === v.ex_date.replaceAll('-', '') &&
    cash(raw.A_BEFR_TAX_DIV) &&
    scaledCash(raw.A_BEFR_TAX_DIV) === scaledCash(v.gross_cash_per_share)
  );
}
function cursor(v: unknown, context: StockQueryContext, offset: number): v is string {
  if (typeof v !== 'string' || !/^[A-Za-z0-9_-]{1,2048}$/.test(v)) return false;
  try {
    const decoded = JSON.parse(atob(v.replaceAll('-', '+').replaceAll('_', '/')));
    if (
      !exact(decoded, [
        'contract',
        'instrument_id',
        'snapshot_id',
        'receipt_id',
        'query_scope_hash',
        'limit',
        'offset',
        'checksum',
      ]) ||
      decoded.contract !== 'stock-distribution-query-cursor/v1' ||
      decoded.instrument_id !== STOCK_QUERY_ID ||
      decoded.snapshot_id !== context.snapshot_id ||
      decoded.receipt_id !== context.receipt_id ||
      decoded.query_scope_hash !== STOCK_QUERY_SCOPE_HASH ||
      decoded.limit !== context.limit ||
      decoded.offset !== offset ||
      !integer(offset, 1, 39) ||
      !hash(decoded.checksum)
    )
      return false;
    return (
      btoa(canonical(decoded)).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '') === v
    );
  } catch {
    return false;
  }
}
function valid(v: unknown, limit: number, page?: StockQueryRequest): v is StockQueryResponse {
  if (
    !exact(v, [
      'contract',
      'instrument_id',
      'data_mode',
      'checked_at',
      'quality',
      'context',
      'snapshot',
      'receipt',
      'items',
      'next_cursor',
    ]) ||
    v.contract !== 'stock-distribution-query-read/v1' ||
    v.instrument_id !== STOCK_QUERY_ID ||
    !utc(v.checked_at) ||
    !exact(v.quality, ['status', 'reason_code', 'reason']) ||
    !Array.isArray(v.items)
  )
    return false;
  if (v.data_mode === 'unavailable')
    return (
      !page &&
      v.quality.status === 'not_collected' &&
      v.quality.reason_code === 'STOCK_DISTRIBUTION_QUERY_NOT_COLLECTED' &&
      v.quality.reason === STOCK_QUERY_EMPTY_REASON &&
      v.context === null &&
      v.snapshot === null &&
      v.receipt === null &&
      v.items.length === 0 &&
      v.next_cursor === null
    );
  if (
    v.data_mode !== 'real' ||
    v.quality.status !== 'partial' ||
    v.quality.reason_code !== 'STOCK_DISTRIBUTION_QUERY_LISTING' ||
    v.quality.reason !== STOCK_QUERY_REASON ||
    !exact(v.context, ['snapshot_id', 'receipt_id', 'query_scope_hash', 'limit', 'offset']) ||
    !hash(v.context.snapshot_id) ||
    !hash(v.context.receipt_id) ||
    v.context.query_scope_hash !== STOCK_QUERY_SCOPE_HASH ||
    v.context.limit !== limit ||
    !integer(v.context.offset, 0, 39) ||
    !exact(v.snapshot, [
      'id',
      'source_contract',
      'parser_version',
      'query_scope',
      'total_reported',
      'started_at',
      'completed_at',
      'recorded_at',
      'listing_complete_for_query',
      'economic_history_complete',
      'ttm_coverage',
      'ttm_cash_per_share',
      'ttm_yield',
      'server_snapshot_atomicity',
    ]) ||
    v.snapshot.id !== v.context.snapshot_id ||
    v.snapshot.source_contract !== 'sse-stock-distribution-query/v1' ||
    v.snapshot.parser_version !== '600519-distribution-query/v1' ||
    !scope(v.snapshot.query_scope) ||
    !integer(v.snapshot.total_reported, 1, 40) ||
    !times(v.snapshot) ||
    v.snapshot.listing_complete_for_query !== true ||
    v.snapshot.economic_history_complete !== 'unverified' ||
    v.snapshot.ttm_coverage !== 'unverified' ||
    v.snapshot.ttm_cash_per_share !== null ||
    v.snapshot.ttm_yield !== null ||
    v.snapshot.server_snapshot_atomicity !== 'unverified' ||
    !exact(v.receipt, ['id', 'ordinal', 'started_at', 'completed_at', 'recorded_at', 'rounds']) ||
    v.receipt.id !== v.context.receipt_id ||
    !integer(v.receipt.ordinal, 1, Number.MAX_SAFE_INTEGER) ||
    !times(v.receipt) ||
    !Array.isArray(v.receipt.rounds) ||
    v.receipt.rounds.length !== 2
  )
    return false;
  const ctx = v.context as StockQueryContext,
    snap = v.snapshot as StockQuerySnapshot,
    rec = v.receipt as StockQueryReceipt;
  if (
    stockQueryMicros(snap.started_at) > stockQueryMicros(rec.started_at) ||
    stockQueryMicros(snap.completed_at) > stockQueryMicros(rec.completed_at) ||
    stockQueryMicros(snap.recorded_at) > stockQueryMicros(rec.recorded_at) ||
    stockQueryMicros(rec.recorded_at) > stockQueryMicros(v.checked_at) ||
    ctx.offset >= snap.total_reported
  )
    return false;
  let bytes = 0,
    previousTime = stockQueryMicros(rec.started_at);
  for (let round = 0; round < 2; round++) {
    const turn = rec.rounds[round];
    if (
      !exact(turn, ['number', 'pages']) ||
      turn.number !== round + 1 ||
      !Array.isArray(turn.pages) ||
      turn.pages.length !== Math.ceil(snap.total_reported / 5)
    )
      return false;
    for (let index = 0; index < turn.pages.length; index++) {
      const proof = turn.pages[index];
      if (
        !exact(proof, [
          'page_no',
          'total',
          'request_url',
          'raw_sha256',
          'raw_size',
          'received_at',
          'metadata_digest',
        ]) ||
        proof.page_no !== index + 1 ||
        proof.total !== snap.total_reported ||
        proof.request_url !== stockQueryPageUrl(index + 1) ||
        !hash(proof.raw_sha256) ||
        !hash(proof.metadata_digest) ||
        !integer(proof.raw_size, 1, 65536) ||
        !utc(proof.received_at) ||
        !proof.received_at.startsWith('2026-') ||
        stockQueryMicros(proof.received_at) < previousTime ||
        stockQueryMicros(proof.received_at) > stockQueryMicros(rec.completed_at)
      )
        return false;
      if (round && proof.metadata_digest !== rec.rounds[0].pages[index].metadata_digest)
        return false;
      previousTime = stockQueryMicros(proof.received_at);
      bytes += proof.raw_size;
    }
  }
  if (
    bytes > 524288 ||
    v.items.length !== Math.min(limit, snap.total_reported - ctx.offset) ||
    !v.items.every(item)
  )
    return false;
  const items = v.items as StockQueryItem[];
  for (let index = 0; index < items.length; index++) {
    const row = items[index];
    if (row.position !== ctx.offset + index + 1) return false;
    const proof = rec.rounds[0].pages[Math.floor((row.position - 1) / 5)];
    const localDay = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(
      new Date(proof.received_at),
    );
    const originalDay = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(
      new Date(snap.completed_at),
    );
    if (
      row.ex_date > localDay ||
      row.ex_date > originalDay ||
      (index > 0 && items[index - 1].ex_date < row.ex_date)
    )
      return false;
  }
  const end = ctx.offset + items.length;
  if (end < snap.total_reported ? !cursor(v.next_cursor, ctx, end) : v.next_cursor !== null)
    return false;
  if (!page) return ctx.offset === 0;
  const prior = page.previous,
    last = prior.items.at(-1);
  return (
    page.cursor === prior.next_cursor &&
    cursor(page.cursor, prior.context, ctx.offset) &&
    same(snap, prior.snapshot) &&
    same(rec, prior.receipt) &&
    !!last &&
    ctx.snapshot_id === prior.context.snapshot_id &&
    ctx.receipt_id === prior.context.receipt_id &&
    ctx.offset === prior.context.offset + prior.items.length &&
    items[0].ex_date <= last.ex_date &&
    stockQueryMicros(v.checked_at) >= stockQueryMicros(prior.checked_at)
  );
}
export const stockQueryKey = (id: string) => ['market', 'stock-distribution-query', id] as const;
export function parseStockQuery(
  value: unknown,
  id: string,
  limit = 5,
  page?: StockQueryRequest,
): StockQueryResponse {
  if (id !== STOCK_QUERY_ID || !integer(limit, 1, 20))
    throw new StockQueryApiError('INVALID_OPTIONS', 422);
  if (
    page &&
    (!page.previous?.context ||
      page.previous.context.limit !== limit ||
      page.previous.next_cursor !== page.cursor)
  )
    throw new StockQueryApiError('INVALID_OPTIONS', 422);
  try {
    if (!valid(value, limit, page)) throw new StockQueryApiError('INVALID_RESPONSE', 502);
    return value;
  } catch {
    throw new StockQueryApiError('INVALID_RESPONSE', 502);
  }
}
export async function getStockQuery(
  id: string,
  signal?: AbortSignal,
  page?: StockQueryRequest,
  limit = 5,
): Promise<StockQueryResponse> {
  if (
    id !== STOCK_QUERY_ID ||
    !integer(limit, 1, 20) ||
    (page &&
      (!page.previous?.context ||
        page.previous.context.limit !== limit ||
        page.previous.next_cursor !== page.cursor))
  )
    throw new StockQueryApiError('INVALID_OPTIONS', 422);
  signal?.throwIfAborted();
  const params = new URLSearchParams({ limit: String(limit) });
  if (page) params.set('cursor', page.cursor);
  try {
    const response = await apiFetch(
      `/api/v1/instruments/${encodeURIComponent(id)}/stock-distributions?${params}`,
      {
        method: 'GET',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
        signal,
      },
    );
    signal?.throwIfAborted();
    if (!response.ok) throw new StockQueryApiError('UNAVAILABLE', response.status);
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      throw new StockQueryApiError('INVALID_RESPONSE', 502);
    }
    signal?.throwIfAborted();
    return parseStockQuery(body, id, limit, page);
  } catch (error) {
    signal?.throwIfAborted();
    if (error instanceof StockQueryApiError) throw error;
    throw new StockQueryApiError('UNAVAILABLE', 0);
  }
}
