import { apiFetch } from '../platform/api-fetch';
import type { PublishedOverview, ViewContext } from './api';
import { coverageDay, coverageMicros, sameCoverageContext } from './market-coverage-api';

export const FUND_CASH_YIELD_ID = 'XSHG:510300';
export const fundCashYieldKey = (mode: PublishedOverview['data_mode'], id: string) =>
  ['service', 'fund-cash-yield', mode, id] as const;
export const FUND_CASH_POLICY = 'sse-510300-cash-coverage-policy/2026-10-23';
const REPORT_URLS = [
  'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-03-31/510300_20260331_W6CZ.pdf',
  'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_2Q86.pdf',
] as const;
export const fundCashYieldReasons = {
  SOURCE_NOT_COLLECTED: '尚未保存完整分配来源。',
  PRICE_OUTSIDE_REVIEWED_PERIOD: '该价格日期不在当前已审核期间内。',
  SOURCE_COVERAGE_BEHIND_PRICE: '分配来源尚未覆盖该价格日期。',
  SOURCE_POLICY_UNVERIFIED: '来源含尚未审核的事项，覆盖待核验。',
} as const;
type Reason = keyof typeof fundCashYieldReasons;
export type CashFraction = { numerator: string; denominator: string };
export type FundCashReportReference = {
  kind: 'annual' | 'interim';
  year: 2025 | 2026;
  published_on: string;
  document_url: string;
  document_sha256: string;
  document_size: number;
  page_count: number;
  received_at: string;
};
export type FundCashYieldSource = {
  snapshot_id: string;
  receipt_id: string;
  ordinal: string;
  started_at: string;
  completed_at: string;
  recorded_at: string;
  ranges: { start: string; end: string }[];
  row_count: number;
  pages_per_round: number;
  reports: FundCashReportReference[];
};
export type FundCashYieldResult = {
  policy_id: typeof FUND_CASH_POLICY;
  coverage_start: string;
  coverage_end: string;
  window_start_exclusive: string;
  window_end_inclusive: string;
  knowledge_cutoff: string;
  knowledge_rule: 'earlier_quote_cutoff_or_price_day_end';
  cash_per_unit: CashFraction;
  yield_ratio: CashFraction;
  yield_percent: string;
  events: {
    id: string;
    ex_date: string;
    declared_on: string;
    cash_per_unit: string;
    kind: 'ordinary';
    included: boolean;
    exclusion_reason: 'outside_window' | null;
    report_url: string;
  }[];
};
export type FundCashYield = {
  contract: 'fund-cash-yield/v1';
  instrument_id: typeof FUND_CASH_YIELD_ID;
  data_mode: 'real';
  checked_at: string;
  expires_at: string;
  view_context: ViewContext;
  price: {
    bar_id: string;
    date: string;
    close: string;
    cutoff: string;
    currency: 'CNY';
    basis: 'unadjusted';
    unit: 'fund_unit';
  };
  source: FundCashYieldSource | null;
  payment_status: 'unverified';
} & (
  | { status: 'ready'; reason_code: null; result: FundCashYieldResult }
  | { status: 'unknown'; reason_code: Reason; result: null }
);
export type FundCashYieldReading = { response: FundCashYield; expiresAtMonotonic: number };
export class FundCashYieldApiError extends Error {
  constructor(
    readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    readonly status = 502,
  ) {
    super(code);
  }
}
const fail = (): never => {
  throw new FundCashYieldApiError('INVALID_RESPONSE');
};
const exact = (value: unknown, keys: string[]): value is Record<string, unknown> =>
  value !== null &&
  typeof value === 'object' &&
  !Array.isArray(value) &&
  Object.keys(value).length === keys.length &&
  keys.every((key) => Object.hasOwn(value, key));
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const integer = (value: unknown, min: number, max: number): value is number =>
  Number.isSafeInteger(value) && Number(value) >= min && Number(value) <= max;
const uint = (value: unknown, positive = false): value is string =>
  typeof value === 'string' &&
  value.length <= 1234 &&
  (positive ? /^[1-9]\d*$/ : /^(?:0|[1-9]\d*)$/).test(value);
const gcd = (a: bigint, b: bigint): bigint => {
  while (b) [a, b] = [b, a % b];
  return a;
};
type Rational = [bigint, bigint];
const reduced = (n: bigint, d: bigint): Rational => {
  const divisor = gcd(n, d);
  return [n / divisor, d / divisor];
};
function fraction(value: unknown): Rational {
  if (
    !exact(value, ['numerator', 'denominator']) ||
    !uint(value.numerator) ||
    !uint(value.denominator, true)
  )
    return fail();
  const n = BigInt(value.numerator),
    d = BigInt(value.denominator);
  if (gcd(n, d) !== 1n) return fail();
  return [n, d];
}
function decimal(value: unknown, canonical = false): Rational {
  if (
    typeof value !== 'string' ||
    value.length > 58 ||
    !/^(?:0|[1-9]\d{0,37})(?:\.\d{1,18})?$/.test(value) ||
    (canonical && value.includes('.') && value.endsWith('0'))
  )
    return fail();
  const [whole, digits = ''] = value.split('.');
  const n = BigInt(whole + digits);
  if (n <= 0n || (whole + digits).replace(/^0+/, '').length > 38) return fail();
  return reduced(n, 10n ** BigInt(digits.length));
}
/** Exact 100ns comparison, never parse seven-digit clocks through JS Date. */
export function fundCashTicks(value: unknown): bigint | null {
  if (
    typeof value !== 'string' ||
    !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,7})?(?:Z|\+00:00)$/.test(value)
  )
    return null;
  const base = coverageMicros(value.slice(0, 19) + 'Z');
  if (base === null) return null;
  return base * 10n + BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(7, '0'));
}
function clock(value: unknown, seven = false): bigint {
  const result = seven ? fundCashTicks(value) : coverageMicros(value);
  if (result === null) return fail();
  return seven ? result : result * 10n;
}
const contextKeys = ['id', 'instrument_id', 'snapshot_id', 'quote_cutoff', 'strategy_result_id'];
function expectation(overview: PublishedOverview) {
  const { instrument: i, quote: q, view_context: c } = overview;
  if (
    overview.data_mode !== 'real' ||
    i.id !== FUND_CASH_YIELD_ID ||
    i.symbol !== '510300' ||
    i.venue !== 'XSHG' ||
    i.asset_type !== 'etf' ||
    i.currency !== 'CNY' ||
    i.timezone !== 'Asia/Shanghai' ||
    i.verification_status !== 'verified' ||
    !exact(c, contextKeys) ||
    c.instrument_id !== i.id ||
    !hash(c.snapshot_id) ||
    typeof c.id !== 'string' ||
    c.id.length > 240 ||
    !/^v1:[a-f0-9]{64}:(?:none|[a-f0-9]{64}):[1-9]\d{0,18}$/.test(c.id) ||
    c.id.split(':')[1] !== c.snapshot_id ||
    c.id.split(':')[2] !== (c.strategy_result_id ?? 'none') ||
    !hash(q.id) ||
    !coverageDay(q.trading_date) ||
    q.currency !== 'CNY' ||
    q.price_basis !== 'unadjusted'
  )
    throw new FundCashYieldApiError('INVALID_OPTIONS', 422);
  clock(c.quote_cutoff);
  decimal(q.close);
}
function source(value: unknown, checked: bigint): FundCashYieldSource {
  if (
    !exact(value, [
      'snapshot_id',
      'receipt_id',
      'ordinal',
      'started_at',
      'completed_at',
      'recorded_at',
      'ranges',
      'row_count',
      'pages_per_round',
      'reports',
    ]) ||
    !hash(value.snapshot_id) ||
    !hash(value.receipt_id) ||
    !uint(value.ordinal, true) ||
    value.ordinal.length > 19 ||
    BigInt(value.ordinal) > 9223372036854775807n ||
    !integer(value.row_count, 2, 1000) ||
    !integer(value.pages_per_round, 2, 40) ||
    !Array.isArray(value.ranges) ||
    value.ranges.length !== 2 ||
    !Array.isArray(value.reports) ||
    value.reports.length !== 2
  )
    return fail();
  const start = clock(value.started_at, true),
    end = clock(value.completed_at, true),
    recorded = clock(value.recorded_at);
  if (
    end < start ||
    end - start > 550_000_000n ||
    recorded < end ||
    recorded - end > 3_000_000_000n ||
    recorded > checked
  )
    return fail();
  for (const range of value.ranges)
    if (
      !exact(range, ['start', 'end']) ||
      !coverageDay(range.start) ||
      !coverageDay(range.end) ||
      range.start > range.end
    )
      return fail();
  const ranges = value.ranges as FundCashYieldSource['ranges'];
  const local = new Date(Number(start / 10_000n) + 8 * 3600_000);
  local.setUTCDate(local.getUTCDate() - 1);
  if (
    ranges[0].start !== '2025-01-01' ||
    ranges[0].end !== '2025-12-31' ||
    ranges[1].start !== '2026-01-01' ||
    ranges[1].end < '2026-08-29' ||
    ranges[1].end >= '2027-01-01' ||
    ranges[1].end !== local.toISOString().slice(0, 10)
  )
    return fail();
  value.reports.forEach((report, index) => {
    if (
      !exact(report, [
        'kind',
        'year',
        'published_on',
        'document_url',
        'document_sha256',
        'document_size',
        'page_count',
        'received_at',
      ]) ||
      report.kind !== (index === 0 ? 'annual' : 'interim') ||
      report.year !== 2025 + index ||
      report.published_on !== (index === 0 ? '2026-03-31' : '2026-08-29') ||
      report.document_url !== REPORT_URLS[index] ||
      !hash(report.document_sha256) ||
      !integer(report.document_size, 1, 4 * 1024 * 1024) ||
      report.page_count !== (index === 0 ? 83 : 67)
    )
      return fail();
    const received = clock(report.received_at, true);
    if (received < start || received > end) return fail();
  });
  if (clock(value.reports[0].received_at, true) > clock(value.reports[1].received_at, true))
    return fail();
  return value as FundCashYieldSource;
}
function result(
  value: unknown,
  origin: FundCashYieldSource,
  price: FundCashYield['price'],
): FundCashYieldResult {
  if (
    !exact(value, [
      'policy_id',
      'coverage_start',
      'coverage_end',
      'window_start_exclusive',
      'window_end_inclusive',
      'knowledge_cutoff',
      'knowledge_rule',
      'cash_per_unit',
      'yield_ratio',
      'yield_percent',
      'events',
    ]) ||
    value.policy_id !== FUND_CASH_POLICY ||
    value.coverage_start !== '2025-10-01' ||
    value.coverage_end !== origin.ranges[1].end ||
    value.window_end_inclusive !== price.date ||
    value.window_start_exclusive !==
      `${Number(price.date.slice(0, 4)) - 1}${price.date.slice(4)}` ||
    price.date < '2026-10-01' ||
    price.date > '2026-12-31' ||
    price.date > origin.ranges[1].end ||
    !Array.isArray(value.events) ||
    value.events.length !== 2 ||
    typeof value.yield_percent !== 'string' ||
    !/^(?:0|[1-9]\d{0,1233})\.\d{6}$/.test(value.yield_percent)
  )
    return fail();
  const originalCutoff = clock(price.cutoff),
    dayEnd = clock(price.date + 'T15:59:59.999999Z');
  const knowledge = clock(value.knowledge_cutoff);
  if (
    value.knowledge_rule !== 'earlier_quote_cutoff_or_price_day_end' ||
    knowledge !== (originalCutoff < dayEnd ? originalCutoff : dayEnd)
  )
    return fail();
  let sum: Rational = [0n, 1n];
  value.events.forEach((event, index) => {
    if (
      !exact(event, [
        'id',
        'ex_date',
        'declared_on',
        'cash_per_unit',
        'kind',
        'included',
        'exclusion_reason',
        'report_url',
      ]) ||
      event.id !== `XSHG:510300:${2025 + index}:distribution:1` ||
      !coverageDay(event.ex_date) ||
      !coverageDay(event.declared_on) ||
      !event.declared_on.startsWith(String(2025 + index)) ||
      event.declared_on > event.ex_date ||
      event.ex_date > origin.reports[index].published_on ||
      event.kind !== 'ordinary' ||
      event.report_url !== REPORT_URLS[index]
    )
      return fail();
    const amount = decimal(event.cash_per_unit, true);
    const included =
      event.ex_date > String(value.window_start_exclusive) && event.ex_date <= price.date;
    if (
      event.included !== included ||
      event.exclusion_reason !== (included ? null : 'outside_window') ||
      (included && event.ex_date === price.date)
    )
      return fail();
    if (included) sum = reduced(sum[0] * amount[1] + amount[0] * sum[1], sum[1] * amount[1]);
    const bound = clock(origin.reports[index].published_on + 'T16:00:00Z');
    if (bound > knowledge) return fail();
  });
  const cash = fraction(value.cash_per_unit),
    rate = fraction(value.yield_ratio),
    raw = decimal(price.close);
  if (
    cash[0] * sum[1] !== sum[0] * cash[1] ||
    rate[0] * cash[1] * raw[0] !== cash[0] * rate[1] * raw[1]
  )
    return fail();
  const scaled = (rate[0] * 100_000_000n * 2n + rate[1]) / (2n * rate[1]);
  const expected = `${scaled / 1_000_000n}.${String(scaled % 1_000_000n).padStart(6, '0')}`;
  if (value.yield_percent !== expected) return fail();
  return value as FundCashYieldResult;
}
export function parseFundCashYield(value: unknown, overview: PublishedOverview): FundCashYield {
  expectation(overview);
  if (
    !exact(value, [
      'contract',
      'instrument_id',
      'data_mode',
      'status',
      'reason_code',
      'checked_at',
      'expires_at',
      'view_context',
      'price',
      'source',
      'result',
      'payment_status',
    ]) ||
    value.contract !== 'fund-cash-yield/v1' ||
    value.instrument_id !== FUND_CASH_YIELD_ID ||
    value.data_mode !== 'real' ||
    value.payment_status !== 'unverified' ||
    !exact(value.view_context, contextKeys) ||
    !sameCoverageContext(value.view_context as ViewContext, overview.view_context) ||
    !exact(value.price, ['bar_id', 'date', 'close', 'cutoff', 'currency', 'basis', 'unit']) ||
    value.price.bar_id !== overview.quote.id ||
    value.price.date !== overview.quote.trading_date ||
    value.price.close !== overview.quote.close ||
    clock(value.price.cutoff) !== clock(overview.view_context.quote_cutoff) ||
    value.price.currency !== 'CNY' ||
    value.price.basis !== 'unadjusted' ||
    value.price.unit !== 'fund_unit'
  )
    return fail();
  const checked = clock(value.checked_at),
    expires = clock(value.expires_at);
  if (expires <= checked || expires - checked > 600_000_000n || checked < clock(value.price.cutoff))
    return fail();
  const origin = value.source === null ? null : source(value.source, checked);
  if (value.status === 'ready') {
    if (value.reason_code !== null || origin === null) return fail();
    result(value.result, origin, value.price as FundCashYield['price']);
  } else if (
    value.status !== 'unknown' ||
    typeof value.reason_code !== 'string' ||
    !Object.hasOwn(fundCashYieldReasons, value.reason_code) ||
    value.result !== null ||
    (value.reason_code === 'SOURCE_NOT_COLLECTED') !== (origin === null)
  )
    return fail();
  return value as FundCashYield;
}
export async function getFundCashYield(
  overview: PublishedOverview,
  signal?: AbortSignal,
): Promise<FundCashYieldReading> {
  expectation(overview);
  const started = performance.now();
  const params = new URLSearchParams({ view_context: overview.view_context.id });
  const response = await apiFetch(
    `/api/v1/instruments/${encodeURIComponent(FUND_CASH_YIELD_ID)}/cash-yield?${params}`,
    {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    },
  );
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  if (!response.ok) throw new FundCashYieldApiError('UNAVAILABLE', response.status);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    return fail();
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  const parsed = parseFundCashYield(body, overview),
    checked = clock(parsed.checked_at),
    expires = clock(parsed.expires_at);
  const now = BigInt(Date.now()) * 10_000n;
  if (checked > now + 9999n) return fail();
  return {
    response: parsed,
    expiresAtMonotonic:
      started + Math.max(0, Math.min(Number(expires - checked), Number(expires - now)) / 10_000),
  };
}

/** Display only; the API's six places and exact fraction remain available in details. */
export function cashYieldPercent(result: FundCashYieldResult): string {
  const [n, d] = fraction(result.yield_ratio);
  if (n > 0n && n * 10_000n < d) return '<0.01%';
  const scaled = (n * 10_000n * 2n + d) / (2n * d);
  return `${scaled / 100n}.${String(scaled % 100n).padStart(2, '0')}%`;
}
