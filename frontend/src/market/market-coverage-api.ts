import type { PublishedMode, ViewContext } from './api';

export type MarketCoverage = {
  contract: 'market-coverage/v1';
  status: 'complete' | 'later_completed_sessions' | 'calendar_unknown';
  checked_at: string;
  expires_at: string;
  anchor:
    | { kind: 'etf'; view_context: ViewContext }
    | {
        kind: 'stock';
        instrument_id: string;
        snapshot_id: string;
        receipt_id: string;
        receipt_ordinal: number;
      };
  calendar: {
    calendar_id: string;
    evidence_hash: string;
    sealed_hash: string;
    timezone: string;
    covered_start: string;
    covered_end: string;
    as_of: string;
  };
  completion: {
    rule: 'baostock_1730' | 'fixture_close_plus_30m';
    last_bar_completed_at: string;
    next_session_completed_at: string | null;
  };
  range: { first_date: string; last_date: string; observed_count: number; expected_count: number };
  later_completed_count: number | null;
  latest_completed_date: string | null;
};
export type EtfCoverageExpectation = {
  kind: 'etf';
  mode: PublishedMode;
  view_context: ViewContext;
  as_of: string;
  range: '1m' | '3m' | '6m' | '1y' | 'all';
  items: readonly { trading_date: string; completed_at: string; received_at: string }[];
};
export type StockCoverageExpectation = {
  kind: 'stock';
  instrument_id: string;
  snapshot_id: string;
  receipt_id: string;
  receipt_ordinal: number;
  receipt_completed_at: string;
  receipt_recorded_at: string;
  range: { first_date: string; last_date: string; count: number };
  calendar: {
    calendar_id: string;
    evidence_hash: string;
    raw_hash: string;
    covered_start: string;
    covered_end: string;
  };
};
export class MarketCoverageError extends Error {
  constructor() {
    super('INVALID_MARKET_COVERAGE');
    this.name = 'MarketCoverageError';
  }
}
const fail = (): never => {
  throw new MarketCoverageError();
};
const record = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: unknown, keys: readonly string[]): v is Record<string, unknown> =>
  record(v) && Object.keys(v).length === keys.length && keys.every((k) => Object.hasOwn(v, k));
const text = (v: unknown): v is string =>
  typeof v === 'string' &&
  v.length > 0 &&
  v === v.trim() &&
  [...v].every((character) => character.charCodeAt(0) >= 32 && character.charCodeAt(0) !== 127);
const hash = (v: unknown): v is string => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
export function coverageDay(v: unknown): v is string {
  return (
    typeof v === 'string' &&
    /^\d{4}-\d\d-\d\d$/.test(v) &&
    !v.startsWith('0000') &&
    Number.isFinite(Date.parse(v)) &&
    new Date(v).toISOString().slice(0, 10) === v
  );
}
export function coverageMicros(v: unknown): bigint | null {
  if (
    typeof v !== 'string' ||
    !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(v) ||
    v.startsWith('0000')
  )
    return null;
  const prefix = v.slice(0, 19),
    time = Date.parse(prefix + 'Z');
  if (!Number.isFinite(time) || new Date(time).toISOString().slice(0, 19) !== prefix) return null;
  return BigInt(time) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0'));
}
export function coverageLocalDay(micros: bigint, timezone: string): string {
  const values = Object.fromEntries(
    new Intl.DateTimeFormat('en-CA', {
      timeZone: timezone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    })
      .formatToParts(new Date(Number(micros / 1000n)))
      .map((p) => [p.type, p.value]),
  );
  return values.year + '-' + values.month + '-' + values.day;
}
const contextKeys = [
  'id',
  'instrument_id',
  'snapshot_id',
  'quote_cutoff',
  'strategy_result_id',
] as const;
function validContext(v: unknown): v is ViewContext {
  return (
    exact(v, contextKeys) &&
    text(v.id) &&
    text(v.instrument_id) &&
    text(v.snapshot_id) &&
    coverageMicros(v.quote_cutoff) !== null &&
    (v.strategy_result_id === null || text(v.strategy_result_id))
  );
}
export function sameCoverageContext(a: ViewContext, b: ViewContext) {
  return contextKeys.every((key) => a[key] === b[key]);
}
export function parseMarketCoverage(
  value: unknown,
  expected: EtfCoverageExpectation | StockCoverageExpectation,
): MarketCoverage {
  if (
    !exact(value, [
      'contract',
      'status',
      'checked_at',
      'expires_at',
      'anchor',
      'calendar',
      'completion',
      'range',
      'later_completed_count',
      'latest_completed_date',
    ]) ||
    value.contract !== 'market-coverage/v1' ||
    !['complete', 'later_completed_sessions', 'calendar_unknown'].includes(String(value.status))
  )
    return fail();
  const checked = coverageMicros(value.checked_at),
    expires = coverageMicros(value.expires_at),
    c = value.calendar,
    r = value.range,
    completion = value.completion,
    a = value.anchor;
  if (
    checked === null ||
    expires === null ||
    expires <= checked ||
    expires - checked > 60_000_000n ||
    !exact(c, [
      'calendar_id',
      'evidence_hash',
      'sealed_hash',
      'timezone',
      'covered_start',
      'covered_end',
      'as_of',
    ]) ||
    !text(c.calendar_id) ||
    !hash(c.evidence_hash) ||
    !hash(c.sealed_hash) ||
    !text(c.timezone) ||
    !coverageDay(c.covered_start) ||
    !coverageDay(c.covered_end) ||
    c.covered_start > c.covered_end ||
    !exact(r, ['first_date', 'last_date', 'observed_count', 'expected_count']) ||
    !coverageDay(r.first_date) ||
    !coverageDay(r.last_date) ||
    r.first_date > r.last_date ||
    r.first_date < c.covered_start ||
    r.last_date > c.covered_end ||
    !Number.isSafeInteger(r.observed_count) ||
    Number(r.observed_count) <= 0 ||
    r.observed_count !== r.expected_count ||
    !exact(completion, ['rule', 'last_bar_completed_at', 'next_session_completed_at']) ||
    !['baostock_1730', 'fixture_close_plus_30m'].includes(String(completion.rule))
  )
    return fail();
  const asOf = coverageMicros(c.as_of),
    last = coverageMicros(completion.last_bar_completed_at),
    next =
      completion.next_session_completed_at === null
        ? null
        : coverageMicros(completion.next_session_completed_at);
  if (
    asOf === null ||
    asOf > checked ||
    last === null ||
    last > checked ||
    (completion.next_session_completed_at !== null &&
      (next === null || next <= checked || expires > next))
  )
    return fail();
  let local: string;
  try {
    local = coverageLocalDay(checked, c.timezone);
    if (
      coverageLocalDay(last, c.timezone) !== r.last_date ||
      (next !== null &&
        (coverageLocalDay(next, c.timezone) <= r.last_date ||
          coverageLocalDay(next, c.timezone) > c.covered_end)) ||
      (local <= c.covered_end && coverageLocalDay(expires - 1n, c.timezone) > c.covered_end)
    )
      return fail();
  } catch {
    return fail();
  }
  if (value.status === 'calendar_unknown') {
    if (
      local <= c.covered_end ||
      value.later_completed_count !== null ||
      value.latest_completed_date !== null ||
      next !== null
    )
      return fail();
  } else {
    if (
      local > c.covered_end ||
      !coverageDay(value.latest_completed_date) ||
      value.latest_completed_date > local ||
      value.latest_completed_date > c.covered_end ||
      !Number.isSafeInteger(value.later_completed_count)
    )
      return fail();
    if (
      value.status === 'complete'
        ? value.later_completed_count !== 0 || value.latest_completed_date !== r.last_date
        : Number(value.later_completed_count) < 1 || value.latest_completed_date <= r.last_date
    )
      return fail();
  }
  if (completion.rule === 'baostock_1730') {
    if (c.timezone !== 'Asia/Shanghai' || last !== coverageMicros(r.last_date + 'T09:30:00Z'))
      return fail();
    if (
      value.latest_completed_date !== null &&
      coverageMicros(value.latest_completed_date + 'T09:30:00Z')! > checked
    )
      return fail();
    if (next !== null && next !== coverageMicros(coverageLocalDay(next, c.timezone) + 'T09:30:00Z'))
      return fail();
  }
  if (expected.kind === 'stock') {
    if (
      !exact(a, ['kind', 'instrument_id', 'snapshot_id', 'receipt_id', 'receipt_ordinal']) ||
      a.kind !== 'stock' ||
      a.instrument_id !== expected.instrument_id ||
      a.snapshot_id !== expected.snapshot_id ||
      a.receipt_id !== expected.receipt_id ||
      a.receipt_ordinal !== expected.receipt_ordinal ||
      !hash(a.snapshot_id) ||
      !hash(a.receipt_id) ||
      !Number.isSafeInteger(a.receipt_ordinal) ||
      Number(a.receipt_ordinal) < 1 ||
      completion.rule !== 'baostock_1730' ||
      r.first_date !== expected.range.first_date ||
      r.last_date !== expected.range.last_date ||
      r.observed_count !== expected.range.count ||
      c.calendar_id !== expected.calendar.calendar_id ||
      c.evidence_hash !== expected.calendar.evidence_hash ||
      c.sealed_hash !== expected.calendar.raw_hash ||
      c.covered_start !== expected.calendar.covered_start ||
      c.covered_end !== expected.calendar.covered_end ||
      asOf !== coverageMicros(expected.receipt_completed_at) ||
      coverageMicros(expected.receipt_recorded_at) === null ||
      checked < coverageMicros(expected.receipt_recorded_at)!
    )
      return fail();
  } else {
    if (
      !exact(a, ['kind', 'view_context']) ||
      a.kind !== 'etf' ||
      !validContext(a.view_context) ||
      !sameCoverageContext(a.view_context, expected.view_context) ||
      coverageMicros(expected.view_context.quote_cutoff) === null ||
      checked < coverageMicros(expected.view_context.quote_cutoff)! ||
      completion.rule !==
        (expected.mode === 'fixture' ? 'fixture_close_plus_30m' : 'baostock_1730') ||
      r.last_date !== expected.as_of ||
      Number(r.observed_count) < expected.items.length ||
      expected.items.length === 0 ||
      (expected.range === 'all' &&
        (expected.items.length !== r.observed_count ||
          expected.items[0].trading_date !== r.first_date)) ||
      expected.items.some(
        (row) =>
          row.trading_date < String(r.first_date) ||
          row.trading_date > String(r.last_date) ||
          coverageMicros(row.completed_at) === null ||
          coverageMicros(row.received_at) === null ||
          coverageMicros(row.completed_at)! > coverageMicros(row.received_at)! ||
          coverageMicros(row.received_at)! > coverageMicros(expected.view_context.quote_cutoff)!,
      )
    )
      return fail();
    const finalBar = expected.items.at(-1);
    // Fixture boundaries come from its original calendar, not the bar's own
    // completion clock. Only the reviewed real source seals both at 17:30.
    if (
      finalBar &&
      (finalBar.trading_date !== r.last_date ||
        (expected.mode === 'real' && last !== coverageMicros(finalBar.completed_at)))
    )
      return fail();
  }
  return value as MarketCoverage;
}
export function validateEtfCoverageContext(
  coverage: MarketCoverage,
  context: ViewContext,
  timezone: string,
  provenance?: {
    calendar_id: string;
    calendar_covered_start: string;
    calendar_covered_end: string;
    calendar_as_of: string;
  },
) {
  const c = coverage.calendar;
  if (
    coverage.anchor.kind !== 'etf' ||
    !sameCoverageContext(coverage.anchor.view_context, context) ||
    c.timezone !== timezone ||
    (provenance &&
      (c.sealed_hash !== provenance.calendar_id ||
        c.covered_start !== provenance.calendar_covered_start ||
        c.covered_end !== provenance.calendar_covered_end ||
        coverageMicros(c.as_of) !== coverageMicros(provenance.calendar_as_of)))
  )
    return fail();
}
const deadlines = new WeakMap<MarketCoverage, number>();
export function markMarketCoverageReceived(coverage: MarketCoverage, started = performance.now()) {
  const checked = coverageMicros(coverage.checked_at)!,
    expires = coverageMicros(coverage.expires_at)!,
    now = BigInt(Date.now()) * 1000n;
  if (checked > now + 999n) return fail();
  const deadline =
    started + Math.max(0, Math.min(Number(expires - now), Number(expires - checked)) / 1000);
  deadlines.set(coverage, deadline);
  return deadline;
}
export function marketCoverageDeadline(coverage: MarketCoverage) {
  const previous = deadlines.get(coverage);
  if (previous !== undefined) return previous;
  try {
    return markMarketCoverageReceived(coverage);
  } catch {
    return performance.now();
  }
}
