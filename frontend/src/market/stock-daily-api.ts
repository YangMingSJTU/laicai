import { apiFetch } from '../platform/api-fetch';
import {
  parseMarketCoverage,
  markMarketCoverageReceived,
  type MarketCoverage,
} from './market-coverage-api';
import {
  parseMarketSessionProjection,
  type MarketSessionProjection,
} from './market-session-projection-api';
/** Independent saved display facts. No Observation, research or trading authority. */
export const STOCK_DAILY_ID = 'XSHG:600519';
export const STOCK_DAILY_SOURCE = 'baostock-600519-daily-display/v1';
export const STOCK_DAILY_REVIEW =
  '2b82b9476531ead1584d83bc5c8917162582429503f9d9550fdadb68b8e535c0';
export const STOCK_DAILY_CALENDAR_EVIDENCE =
  '7346bef7fc7d885ac48e5fed68c18807688341e607b549044ad5da3c0fce91a6';
export const STOCK_DAILY_REFS = [
  'https://www.baostock.com/mainContent?file=home.md',
  'https://www.baostock.com/mainContent?file=stockKData.md',
  'https://www.baostock.com/mainContent?file=stockBasic.md',
  'https://www.baostock.com/agreement',
  'https://www.baostock.com/disclaimer',
  'https://www.baostock.com/blacklist',
  'docs/baostock-stock-daily-review-20261021.md',
] as const;
export type StockDailyRow = {
  date: string;
  open: string;
  high: string;
  low: string;
  close: string;
  preclose: string;
  volume: string;
  amount: string;
  trade_status: 'trading' | 'suspended';
  raw_hash: string;
};
export type StockDailyFact = {
  contract: 'stock-daily-display/v1';
  instrument_id: typeof STOCK_DAILY_ID;
  source_id: typeof STOCK_DAILY_SOURCE;
  source_review_hash: string;
  normalization_version: '600519-daily-display/v1';
  price_basis: 'unadjusted';
  currency: 'CNY';
  volume_unit: 'share';
  identity: {
    code: 'sh.600519';
    code_name: '贵州茅台';
    ipoDate: string;
    outDate: '';
    type: '1';
    status: '1';
  };
  range: {
    requested_start: '2026-01-05';
    requested_end: string;
    first_date: string;
    last_date: string;
    count: number;
  };
  calendar: {
    calendar_id: 'baostock-xshg-2026';
    evidence_hash: string;
    raw_hash: string;
    covered_start: string;
    covered_end: string;
  };
  rows: StockDailyRow[];
  source_refs: string[];
};
type Times = { started_at: string; completed_at: string; recorded_at: string };
export type StockDailySnapshot = Times & { id: string; fact: StockDailyFact };
export type StockDailyReceipt = Times & {
  id: string;
  ordinal: number;
  snapshot_id: string;
  evidence_digest: string;
};
export type StockDailyResponse = {
  contract: 'stock-daily-read/v1';
  instrument_id: typeof STOCK_DAILY_ID;
} & (
  | {
      availability: 'ready';
      reason_code: null;
      snapshot: StockDailySnapshot;
      receipt: StockDailyReceipt;
      coverage: MarketCoverage;
      session_projection: MarketSessionProjection | null;
    }
  | {
      availability: 'not_collected';
      reason_code: 'STOCK_DAILY_NOT_COLLECTED';
      snapshot: null;
      receipt: null;
      coverage: null;
      session_projection: null;
    }
);
export type StockDailyReady = Extract<StockDailyResponse, { availability: 'ready' }>;
export type StockDailyAnchors = { snapshot_id: string; receipt_id: string };
export class StockDailyApiError extends Error {
  constructor(
    readonly code: 'INVALID_QUERY' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    readonly status = 0,
  ) {
    super(code);
    this.name = 'StockDailyApiError';
  }
}
export const stockDailyKey = (id: string) => ['service', 'stock-daily', id] as const;
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: unknown, keys: string[]): v is Record<string, unknown> =>
  object(v) && Object.keys(v).length === keys.length && keys.every((key) => Object.hasOwn(v, key));
const hash = (v: unknown): v is string =>
  typeof v === 'string' && v.length === 64 && /^[a-f0-9]{64}$/.test(v);
const invalid = () => new StockDailyApiError('INVALID_RESPONSE', 502);
function utc(v: unknown): v is string {
  return (
    typeof v === 'string' &&
    v === v.trim() &&
    /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(v) &&
    !v.startsWith('0000') &&
    Number.isFinite(Date.parse(v)) &&
    new Date(`${v.slice(0, 19)}Z`).toISOString().slice(0, 19) === v.slice(0, 19)
  );
}
function isoDay(v: unknown): v is string {
  return (
    typeof v === 'string' &&
    v.length === 10 &&
    /^\d{4}-\d\d-\d\d$/.test(v) &&
    Number.isFinite(Date.parse(`${v}T00:00:00Z`)) &&
    new Date(`${v}T00:00:00Z`).toISOString().slice(0, 10) === v
  );
}
const day = (v: unknown): v is string => isoDay(v) && v.startsWith('2026-');
const micros = (v: string) =>
  BigInt(Date.parse(v)) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
export function stockDailyDecimal(v: unknown): v is string {
  return (
    typeof v === 'string' &&
    v === v.trim() &&
    v.length <= 29 &&
    /^(?:0|[1-9]\d{0,17})(?:\.\d{1,10})?$/.test(v)
  );
}
const scaled = (v: string) => {
  const [whole, fraction = ''] = v.split('.');
  return BigInt(whole) * 10_000_000_000n + BigInt(fraction.padEnd(10, '0'));
};
const canonical = (v: unknown): v is string =>
  stockDailyDecimal(v) && (!v.includes('.') || !v.endsWith('0'));
function row(v: unknown): v is StockDailyRow {
  if (
    !exact(v, [
      'date',
      'open',
      'high',
      'low',
      'close',
      'preclose',
      'volume',
      'amount',
      'trade_status',
      'raw_hash',
    ]) ||
    !day(v.date) ||
    !hash(v.raw_hash) ||
    !['trading', 'suspended'].includes(String(v.trade_status)) ||
    !['open', 'high', 'low', 'close', 'preclose', 'amount'].every((key) => canonical(v[key])) ||
    typeof v.volume !== 'string' ||
    v.volume !== v.volume.trim() ||
    v.volume.length > 18 ||
    !/^(?:0|[1-9]\d{0,17})$/.test(v.volume)
  )
    return false;
  const values = v as unknown as StockDailyRow;
  const low = scaled(values.low),
    high = scaled(values.high),
    open = scaled(values.open),
    close = scaled(values.close),
    preclose = scaled(values.preclose);
  if (
    low <= 0n ||
    preclose <= 0n ||
    open < low ||
    close < low ||
    high < open ||
    high < close ||
    scaled(values.volume) % 10_000_000_000n !== 0n
  )
    return false;
  return (
    values.trade_status !== 'suspended' ||
    (scaled(values.volume) === 0n &&
      scaled(values.amount) === 0n &&
      low === high &&
      high === close &&
      close === open &&
      open === preclose)
  );
}
function fact(v: unknown): v is StockDailyFact {
  if (
    !exact(v, [
      'contract',
      'instrument_id',
      'source_id',
      'source_review_hash',
      'normalization_version',
      'price_basis',
      'currency',
      'volume_unit',
      'identity',
      'range',
      'calendar',
      'rows',
      'source_refs',
    ]) ||
    v.contract !== 'stock-daily-display/v1' ||
    v.instrument_id !== STOCK_DAILY_ID ||
    v.source_id !== STOCK_DAILY_SOURCE ||
    v.source_review_hash !== STOCK_DAILY_REVIEW ||
    v.normalization_version !== '600519-daily-display/v1' ||
    v.price_basis !== 'unadjusted' ||
    v.currency !== 'CNY' ||
    v.volume_unit !== 'share'
  )
    return false;
  const identity = v.identity,
    range = v.range,
    calendar = v.calendar;
  if (
    !exact(identity, ['code', 'code_name', 'ipoDate', 'outDate', 'type', 'status']) ||
    identity.code !== 'sh.600519' ||
    identity.code_name !== '贵州茅台' ||
    !isoDay(identity.ipoDate) ||
    identity.ipoDate < '1900-01-01' ||
    identity.ipoDate > '2026-01-05' ||
    identity.outDate !== '' ||
    identity.type !== '1' ||
    identity.status !== '1' ||
    !exact(range, ['requested_start', 'requested_end', 'first_date', 'last_date', 'count']) ||
    range.requested_start !== '2026-01-05' ||
    !day(range.requested_end) ||
    !day(range.first_date) ||
    !day(range.last_date) ||
    !Number.isSafeInteger(range.count) ||
    Number(range.count) < 1 ||
    Number(range.count) > 500 ||
    !exact(calendar, [
      'calendar_id',
      'evidence_hash',
      'raw_hash',
      'covered_start',
      'covered_end',
    ]) ||
    calendar.calendar_id !== 'baostock-xshg-2026' ||
    calendar.evidence_hash !== STOCK_DAILY_CALENDAR_EVIDENCE ||
    !hash(calendar.raw_hash) ||
    calendar.covered_start !== '2026-01-01' ||
    calendar.covered_end !== '2026-12-31'
  )
    return false;
  if (
    !Array.isArray(v.rows) ||
    v.rows.length !== range.count ||
    !v.rows.every(row) ||
    !v.rows.every(
      (item, index) =>
        (index === 0 || item.date > (v.rows as StockDailyRow[])[index - 1].date) &&
        item.date >= String(range.requested_start) &&
        item.date <= String(range.requested_end),
    ) ||
    v.rows[0].date !== range.first_date ||
    v.rows.at(-1)!.date !== range.last_date ||
    calendar.covered_start > range.requested_start ||
    calendar.covered_end < range.requested_end
  )
    return false;
  return (
    Array.isArray(v.source_refs) &&
    v.source_refs.length === STOCK_DAILY_REFS.length &&
    v.source_refs.every((ref, index) => ref === STOCK_DAILY_REFS[index])
  );
}
function times(v: Record<string, unknown>) {
  return (
    utc(v.started_at) &&
    utc(v.completed_at) &&
    utc(v.recorded_at) &&
    new Date(Date.parse(v.started_at) + 8 * 60 * 60 * 1000).getUTCFullYear() === 2026 &&
    new Date(Date.parse(v.completed_at) + 8 * 60 * 60 * 1000).getUTCFullYear() === 2026 &&
    micros(v.started_at) <= micros(v.completed_at) &&
    micros(v.completed_at) <= micros(v.recorded_at) &&
    micros(v.completed_at) - micros(v.started_at) <= 60_000_000n &&
    micros(v.recorded_at) - micros(v.completed_at) <= 300_000_000n
  );
}
function requestEnd(startedAt: string) {
  const local = new Date(Date.parse(startedAt) + 8 * 60 * 60 * 1000);
  if (local.getUTCHours() * 60 + local.getUTCMinutes() < 17 * 60 + 30)
    local.setUTCDate(local.getUTCDate() - 1);
  return local.toISOString().slice(0, 10);
}
export function parseStockDaily(
  value: unknown,
  id = STOCK_DAILY_ID,
  anchors?: StockDailyAnchors,
): StockDailyResponse {
  if (id !== STOCK_DAILY_ID) throw new StockDailyApiError('INVALID_QUERY', 422);
  if (
    !exact(value, [
      'contract',
      'instrument_id',
      'availability',
      'reason_code',
      'snapshot',
      'receipt',
      'coverage',
      'session_projection',
    ]) ||
    value.contract !== 'stock-daily-read/v1' ||
    value.instrument_id !== id
  )
    throw invalid();
  if (value.availability === 'not_collected') {
    if (
      value.reason_code !== 'STOCK_DAILY_NOT_COLLECTED' ||
      value.snapshot !== null ||
      value.receipt !== null ||
      value.coverage !== null ||
      value.session_projection !== null ||
      anchors
    )
      throw invalid();
    return value as StockDailyResponse;
  }
  const snapshot = value.snapshot,
    receipt = value.receipt;
  if (
    value.availability !== 'ready' ||
    value.reason_code !== null ||
    !exact(snapshot, ['id', 'started_at', 'completed_at', 'recorded_at', 'fact']) ||
    !hash(snapshot.id) ||
    !times(snapshot) ||
    !fact(snapshot.fact) ||
    !exact(receipt, [
      'id',
      'ordinal',
      'snapshot_id',
      'started_at',
      'completed_at',
      'recorded_at',
      'evidence_digest',
    ]) ||
    !hash(receipt.id) ||
    receipt.snapshot_id !== snapshot.id ||
    !hash(receipt.evidence_digest) ||
    !Number.isSafeInteger(receipt.ordinal) ||
    Number(receipt.ordinal) < 1 ||
    !times(receipt)
  )
    throw invalid();
  const ready = value as StockDailyReady;
  if (
    micros(ready.snapshot.completed_at) > micros(ready.receipt.completed_at) ||
    micros(ready.snapshot.recorded_at) > micros(ready.receipt.recorded_at) ||
    ready.snapshot.fact.range.requested_end !== requestEnd(ready.snapshot.started_at) ||
    ready.snapshot.fact.range.requested_end !== requestEnd(ready.receipt.started_at) ||
    (anchors && (anchors.snapshot_id !== snapshot.id || anchors.receipt_id !== receipt.id))
  )
    throw invalid();
  const sameTimes = ['started_at', 'completed_at', 'recorded_at'].every(
    (key) => ready.snapshot[key as keyof Times] === ready.receipt[key as keyof Times],
  );
  if (!sameTimes && micros(ready.receipt.started_at) <= micros(ready.snapshot.completed_at))
    throw invalid();
  if (
    ready.receipt.ordinal === 1 &&
    ['started_at', 'completed_at', 'recorded_at'].some(
      (key) => ready.snapshot[key as keyof Times] !== ready.receipt[key as keyof Times],
    )
  )
    throw invalid();
  try {
    const coverage = parseMarketCoverage(ready.coverage, {
      kind: 'stock',
      instrument_id: id,
      snapshot_id: ready.snapshot.id,
      receipt_id: ready.receipt.id,
      receipt_ordinal: ready.receipt.ordinal,
      receipt_completed_at: ready.receipt.completed_at,
      receipt_recorded_at: ready.receipt.recorded_at,
      range: ready.snapshot.fact.range,
      calendar: ready.snapshot.fact.calendar,
    });
    parseMarketSessionProjection(ready.session_projection, coverage);
  } catch {
    throw invalid();
  }
  return ready;
}
const abort = (signal?: AbortSignal) => {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
};
export async function getStockDaily(
  id: string,
  signal?: AbortSignal,
  anchors?: StockDailyAnchors,
): Promise<StockDailyResponse> {
  if (
    id !== STOCK_DAILY_ID ||
    (anchors &&
      (!exact(anchors, ['snapshot_id', 'receipt_id']) ||
        !hash(anchors.snapshot_id) ||
        !hash(anchors.receipt_id)))
  )
    throw new StockDailyApiError('INVALID_QUERY', 422);
  abort(signal);
  const query = anchors ? `?${new URLSearchParams(anchors)}` : '';
  const started = performance.now();
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/instruments/${encodeURIComponent(id)}/stock-daily${query}`, {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch {
    abort(signal);
    throw new StockDailyApiError('UNAVAILABLE');
  }
  abort(signal);
  if (response.status !== 200) throw new StockDailyApiError('UNAVAILABLE', response.status);
  if (
    response.redirected ||
    !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
  )
    throw invalid();
  let value: unknown;
  try {
    const body = await response.text();
    abort(signal);
    if (body.length > 1_048_576) throw invalid();
    value = JSON.parse(body);
  } catch {
    abort(signal);
    throw invalid();
  }
  const parsed = parseStockDaily(value, id, anchors);
  if (parsed.availability === 'ready') {
    try {
      markMarketCoverageReceived(parsed.coverage, started);
    } catch {
      throw invalid();
    }
  }
  return parsed;
}
