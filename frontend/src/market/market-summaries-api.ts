import { apiFetch } from '../platform/api-fetch';
import { isSummaryPrice, marketSummaryChange } from './market-summaries-format';

export const MARKET_SUMMARY_IDS = ['XSHG:510300', 'XSHG:600519'] as const;
export type MarketSummaryComparison = {
  basis: 'prior_completed_close' | 'source_preclose';
  reference_price: string;
  reference_date: string | null;
  change: string;
  change_percent: string;
  direction: 'up' | 'down' | 'flat';
};
export type MarketSummaryQuote = {
  price: string;
  price_basis: 'unadjusted';
  unit: 'fund_unit' | 'share';
  trading_date: string;
  completed_at: string | null;
  received_at: string;
  source_published_at: string | null;
  recorded_at: string | null;
  trade_status: 'trading' | 'suspended' | null;
  comparison: MarketSummaryComparison | null;
  anchors:
    | {
        kind: 'etf_snapshot';
        snapshot_id: string;
        observation_id: string;
        bar_id: string;
        previous_bar_id: string | null;
      }
    | {
        kind: 'stock_daily_receipt';
        snapshot_id: string;
        receipt_id: string;
        receipt_ordinal: number;
        row_hash: string;
      };
};
export type MarketSummaryItem = {
  instrument: {
    id: (typeof MARKET_SUMMARY_IDS)[number];
    symbol: string;
    venue: 'XSHG';
    name: string;
    asset_type: 'etf' | 'stock';
    currency: 'CNY';
    timezone: 'Asia/Shanghai';
  };
  availability: 'ready' | 'not_collected' | 'not_permitted';
  reason_code: null | 'MARKET_SUMMARY_NOT_COLLECTED' | 'MARKET_SUMMARY_NOT_PERMITTED';
  quote: MarketSummaryQuote | null;
  quality: {
    status: 'latest_completed' | 'older_snapshot' | 'unavailable';
    reason_code:
      | 'LATEST_COMPLETED_SESSION'
      | 'LATER_COMPLETED_SESSION'
      | 'CALENDAR_COVERAGE_ENDED'
      | 'NOT_COLLECTED'
      | 'NOT_PERMITTED';
  };
};
export type MarketSummaries = {
  contract: 'market-summaries/v1';
  checked_at: string;
  expires_at: string;
  items: MarketSummaryItem[];
};
export class MarketSummariesApiError extends Error {
  constructor(
    readonly code: 'INVALID_RESPONSE' | 'UNAVAILABLE',
    readonly status = 0,
  ) {
    super(code);
    this.name = 'MarketSummariesApiError';
  }
}
export const marketSummariesKey = ['service', 'market-summaries', 'v1'] as const;
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const exact = (value: unknown, keys: string[]): value is Record<string, unknown> =>
  object(value) &&
  Object.keys(value).length === keys.length &&
  keys.every((key) => Object.hasOwn(value, key));
const hash = (value: unknown): value is string =>
  typeof value === 'string' && value.length === 64 && /^[a-f0-9]{64}$/.test(value);
const day = (value: unknown): value is string =>
  typeof value === 'string' &&
  value.length === 10 &&
  /^\d{4}-\d\d-\d\d$/.test(value) &&
  !value.startsWith('0000') &&
  Number.isFinite(Date.parse(`${value}T00:00:00Z`)) &&
  new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value;
export function summaryMicros(value: unknown): bigint | null {
  if (
    typeof value !== 'string' ||
    value !== value.trim() ||
    !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) ||
    value.startsWith('0000') ||
    !Number.isFinite(Date.parse(value)) ||
    new Date(`${value.slice(0, 19)}Z`).toISOString().slice(0, 19) !== value.slice(0, 19)
  )
    return null;
  return (
    BigInt(Date.parse(value)) * 1000n +
    BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3))
  );
}
const invalid = () => new MarketSummariesApiError('INVALID_RESPONSE', 502);
function comparison(value: unknown, price: string, stock: boolean, tradingDate: string) {
  if (
    !exact(value, [
      'basis',
      'reference_price',
      'reference_date',
      'change',
      'change_percent',
      'direction',
    ]) ||
    value.basis !== (stock ? 'source_preclose' : 'prior_completed_close') ||
    !isSummaryPrice(value.reference_price) ||
    (stock
      ? value.reference_date !== null
      : !day(value.reference_date) || value.reference_date >= tradingDate)
  )
    return false;
  const expected = marketSummaryChange(price, value.reference_price);
  return (
    value.change === expected.change &&
    value.change_percent === expected.change_percent &&
    value.direction === expected.direction
  );
}
function item(value: unknown, id: (typeof MARKET_SUMMARY_IDS)[number], checked: bigint) {
  if (!exact(value, ['instrument', 'availability', 'reason_code', 'quote', 'quality']))
    return false;
  const instrument = value.instrument,
    quality = value.quality,
    stock = id === 'XSHG:600519';
  if (
    !exact(instrument, ['id', 'symbol', 'venue', 'name', 'asset_type', 'currency', 'timezone']) ||
    instrument.id !== id ||
    instrument.symbol !== id.slice(5) ||
    instrument.venue !== 'XSHG' ||
    instrument.asset_type !== (stock ? 'stock' : 'etf') ||
    instrument.currency !== 'CNY' ||
    instrument.timezone !== 'Asia/Shanghai' ||
    typeof instrument.name !== 'string' ||
    instrument.name.trim() !== instrument.name ||
    instrument.name.length < 1 ||
    instrument.name.length > 200 ||
    Array.from(instrument.name).some(
      (character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127,
    ) ||
    !exact(quality, ['status', 'reason_code'])
  )
    return false;
  if (value.availability !== 'ready') {
    const notCollected = value.availability === 'not_collected';
    return (
      (notCollected || value.availability === 'not_permitted') &&
      value.reason_code ===
        (notCollected ? 'MARKET_SUMMARY_NOT_COLLECTED' : 'MARKET_SUMMARY_NOT_PERMITTED') &&
      value.quote === null &&
      quality.status === 'unavailable' &&
      quality.reason_code === (notCollected ? 'NOT_COLLECTED' : 'NOT_PERMITTED')
    );
  }
  if (
    value.reason_code !== null ||
    !(
      (quality.status === 'latest_completed' &&
        quality.reason_code === 'LATEST_COMPLETED_SESSION') ||
      (quality.status === 'older_snapshot' &&
        ['LATER_COMPLETED_SESSION', 'CALENDAR_COVERAGE_ENDED'].includes(
          String(quality.reason_code),
        ))
    )
  )
    return false;
  const quote = value.quote;
  if (
    !exact(quote, [
      'price',
      'price_basis',
      'unit',
      'trading_date',
      'completed_at',
      'received_at',
      'source_published_at',
      'recorded_at',
      'trade_status',
      'comparison',
      'anchors',
    ]) ||
    !isSummaryPrice(quote.price) ||
    quote.price_basis !== 'unadjusted' ||
    quote.unit !== (stock ? 'share' : 'fund_unit') ||
    !day(quote.trading_date)
  )
    return false;
  const received = summaryMicros(quote.received_at),
    published =
      quote.source_published_at === null ? null : summaryMicros(quote.source_published_at);
  if (
    received === null ||
    received > checked ||
    (quote.source_published_at !== null && (published === null || published > received))
  )
    return false;
  const checkedDay = new Date(Number(checked / 1000n) + 8 * 60 * 60 * 1000)
    .toISOString()
    .slice(0, 10);
  const receivedDay = new Date(Number(received / 1000n) + 8 * 60 * 60 * 1000)
    .toISOString()
    .slice(0, 10);
  if (quote.trading_date > checkedDay || quote.trading_date > receivedDay) return false;
  const anchors = quote.anchors;
  if (stock) {
    const recorded = summaryMicros(quote.recorded_at);
    return (
      quote.completed_at === null &&
      quote.source_published_at === null &&
      recorded !== null &&
      received <= recorded &&
      recorded <= checked &&
      ['trading', 'suspended'].includes(String(quote.trade_status)) &&
      comparison(quote.comparison, quote.price, true, quote.trading_date) &&
      exact(anchors, ['kind', 'snapshot_id', 'receipt_id', 'receipt_ordinal', 'row_hash']) &&
      anchors.kind === 'stock_daily_receipt' &&
      hash(anchors.snapshot_id) &&
      hash(anchors.receipt_id) &&
      hash(anchors.row_hash) &&
      Number.isSafeInteger(anchors.receipt_ordinal) &&
      Number(anchors.receipt_ordinal) >= 1
    );
  }
  const completed = summaryMicros(quote.completed_at);
  return (
    completed !== null &&
    completed <= received &&
    (published === null || completed <= published) &&
    quote.recorded_at === null &&
    quote.trade_status === null &&
    exact(anchors, ['kind', 'snapshot_id', 'observation_id', 'bar_id', 'previous_bar_id']) &&
    anchors.kind === 'etf_snapshot' &&
    hash(anchors.snapshot_id) &&
    hash(anchors.observation_id) &&
    hash(anchors.bar_id) &&
    (quote.comparison === null
      ? anchors.previous_bar_id === null
      : comparison(quote.comparison, quote.price, false, quote.trading_date) &&
        hash(anchors.previous_bar_id) &&
        anchors.previous_bar_id !== anchors.bar_id)
  );
}
export function parseMarketSummaries(value: unknown): MarketSummaries {
  if (
    !exact(value, ['contract', 'checked_at', 'expires_at', 'items']) ||
    value.contract !== 'market-summaries/v1'
  )
    throw invalid();
  const checked = summaryMicros(value.checked_at),
    expires = summaryMicros(value.expires_at);
  if (
    checked === null ||
    expires === null ||
    expires <= checked ||
    expires - checked > 60_000_000n ||
    !Array.isArray(value.items) ||
    value.items.length !== MARKET_SUMMARY_IDS.length ||
    !value.items.every((entry, index) => item(entry, MARKET_SUMMARY_IDS[index], checked))
  )
    throw invalid();
  return value as MarketSummaries;
}
function abort(signal?: AbortSignal) {
  signal?.throwIfAborted();
}
export async function getMarketSummaries(signal?: AbortSignal) {
  abort(signal);
  const started = performance.now();
  let response: Response;
  try {
    response = await apiFetch('/api/v1/market-summaries', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch {
    abort(signal);
    throw new MarketSummariesApiError('UNAVAILABLE');
  }
  abort(signal);
  if (response.status !== 200) throw new MarketSummariesApiError('UNAVAILABLE', response.status);
  if (
    response.redirected ||
    !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
  )
    throw invalid();
  let raw: unknown;
  try {
    const body = await response.text();
    abort(signal);
    if (body.length > 262_144) throw invalid();
    raw = JSON.parse(body);
  } catch {
    abort(signal);
    throw invalid();
  }
  abort(signal);
  const result = parseMarketSummaries(raw),
    checked = summaryMicros(result.checked_at)!,
    expires = summaryMicros(result.expires_at)!,
    now = BigInt(Date.now()) * 1000n;
  if (checked > now + 999n) throw invalid();
  const expiresAtMonotonic =
    started + Math.max(0, Math.min(Number(expires - now), Number(expires - checked)) / 1000);
  return {
    response: result,
    expiresAtMonotonic,
    freshForMs: Math.max(0, expiresAtMonotonic - performance.now()),
  };
}
