// Closed synthetic HTTP inputs only: no exchange calendar, collection or application import.
import { createHash } from 'node:crypto';
import type {
  Instrument,
  ObservationEvidence,
  PublishedBars,
  PublishedOverview,
  ViewContext,
} from '../src/market/api';
import {
  coverageLocalDay,
  coverageMicros,
  type MarketCoverage,
} from '../src/market/market-coverage-api';

export const LONG_HISTORY_ID = 'TEST:LONG_HISTORY_ETF';
export const LONG_HISTORY_SCOPE = 'fixture';
export const LONG_HISTORY_RANGES = ['1m', '3m', '6m', '1y', 'all'] as const;
export type LongHistoryRange = (typeof LONG_HISTORY_RANGES)[number];
export const LONG_HISTORY_NOTE =
  'TEST 工程夹具：五年以上显式合成周一至五会话，非真实交易日历或真实行情；原价及起点100均不含分红、费用或持仓。';

type Calendar = MarketCoverage['calendar'] & {
  sessions: { trading_date: string; close_at: string; completed_at: string }[];
};
export type LongHistoryExpected = {
  date: string;
  close: number;
  ma5: number | null;
  ma20: number | null;
  index: number;
  ma5Index: number | null;
  ma20Index: number | null;
};
export type LongHistoryFixture = {
  instrument: Instrument;
  overview: PublishedOverview;
  context: ViewContext;
  observations: ObservationEvidence[];
  fullBars: PublishedBars['items'];
  dates: string[];
  calendar: Calendar;
  note: string;
  response: (range: LongHistoryRange, checkedAt: string) => PublishedBars;
  expected: (fullIndex: number, range?: LongHistoryRange) => LongHistoryExpected;
};

const hash = (value: unknown) => createHash('sha256').update(JSON.stringify(value)).digest('hex');
const dayString = (value: Date) => value.toISOString().slice(0, 10);
function plusDays(day: string, count: number) {
  const value = new Date(day + 'T00:00:00Z');
  value.setUTCDate(value.getUTCDate() + count);
  return dayString(value);
}
function weekday(day: string) {
  const value = new Date(day + 'T00:00:00Z').getUTCDay();
  return value !== 0 && value !== 6;
}
function monthsBefore(day: string, months: number) {
  const value = new Date(day + 'T00:00:00Z');
  const target = new Date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth() - months, 1));
  const end = new Date(Date.UTC(target.getUTCFullYear(), target.getUTCMonth() + 1, 0));
  target.setUTCDate(Math.min(value.getUTCDate(), end.getUTCDate()));
  return dayString(target);
}
function checkedMicros(value: string) {
  const result = coverageMicros(value);
  if (result === null) throw new Error('LONG_HISTORY_CHECKED_AT_INVALID');
  return result;
}
function isoMicros(value: bigint) {
  const wholeSeconds = value / 1_000_000n;
  const fraction = (value % 1_000_000n).toString().padStart(6, '0');
  return new Date(Number(wholeSeconds * 1000n)).toISOString().slice(0, 19) + '.' + fraction + 'Z';
}
function frozen<T>(value: T): T {
  if (value !== null && typeof value === 'object') {
    Object.values(value).forEach(frozen);
    Object.freeze(value);
  }
  return value;
}
// All numeric strings below use integer mills, avoiding binary decimal artifacts.
const mills = (value: number) => (value / 1000).toFixed(3);

/** No clock or IO: checkedAt is the caller's actual HTTP-response clock. */
export function createLongHistoryFixture(checkedAt: string): LongHistoryFixture {
  const checked = checkedMicros(checkedAt);
  const localDay = coverageLocalDay(checked, 'Asia/Shanghai');
  let lastDate = localDay;
  while (!weekday(lastDate) || checkedMicros(lastDate + 'T09:30:00Z') > checked)
    lastDate = plusDays(lastDate, -1);
  let firstDate = monthsBefore(lastDate, 60);
  while (!weekday(firstDate)) firstDate = plusDays(firstDate, -1);
  const coveredEnd = plusDays(localDay, 14);
  const dates: string[] = [];
  const sessions: Calendar['sessions'] = [];
  for (let day = firstDate; day <= coveredEnd; day = plusDays(day, 1)) {
    if (!weekday(day)) continue;
    sessions.push({
      trading_date: day,
      close_at: day + 'T09:00:00Z',
      completed_at: day + 'T09:30:00Z',
    });
    if (day <= lastDate) dates.push(day);
  }
  const calendarMetadata = {
    calendar_id: 'TEST:LONG_HISTORY_WEEKDAYS_1700/v1',
    evidence_hash: hash(['TEST_SYNTHETIC_WEEKDAYS', LONG_HISTORY_NOTE]),
    timezone: 'Asia/Shanghai',
    covered_start: firstDate,
    covered_end: coveredEnd,
    as_of: plusDays(firstDate, -1) + 'T00:00:00Z',
  };
  const publicCalendar: MarketCoverage['calendar'] = frozen({
    ...calendarMetadata,
    sealed_hash: hash({ ...calendarMetadata, sessions }),
  });
  const calendar: Calendar = frozen({
    ...publicCalendar,
    sessions,
  });
  // Deterministic uneven price path: even cents keep both MA windows exact
  // to three decimals, while genuine rises/falls distinguish old plot frames.
  const closeCents = dates.map(
    (_, index) =>
      200 +
      2 * index +
      2 * (((index * 17) % 43) - ((index * 7) % 29) + (Math.floor(index / 97) % 2) * 11),
  );
  const prefixCents = [0];
  for (const value of closeCents) prefixCents.push(prefixCents.at(-1)! + value);
  const average = (index: number, window: 5 | 20) =>
    index + 1 < window
      ? null
      : (prefixCents[index + 1] - prefixCents[index + 1 - window]) / (window * 100);
  const fullBars: PublishedBars['items'] = dates.map((day, index) => {
    const cents = closeCents[index];
    const fact = {
      trading_date: day,
      open: mills(cents * 10 - 10),
      high: mills(cents * 10 + 20),
      low: mills(cents * 10 - 20),
      close: mills(cents * 10),
      volume: String(100_000 + index),
      turnover: mills(cents * (100_000 + index) * 10),
      completed_at: day + 'T09:00:00Z',
      received_at: day + 'T09:30:00Z',
      source_published_at: null,
      source_id: 'TEST:long-history-nonlinear-cents/v2',
      price_basis: 'unadjusted' as const,
      currency: 'CNY',
      volume_unit: 'share' as const,
      normalization_version: 'TEST:weekday-close-1700/v1',
      revises_id: null,
    };
    const rawHash = hash({ contract: 'TEST:long-history-bar/v1', ...fact });
    return {
      ...fact,
      raw_hash: rawHash,
      id: hash(['TEST:long-history-bar-id/v1', rawHash]),
      ma5: index >= 4 ? mills((prefixCents[index + 1] - prefixCents[index - 4]) * 2) : null,
      ma20: index >= 19 ? mills((prefixCents[index + 1] - prefixCents[index - 19]) / 2) : null,
    };
  });
  frozen(fullBars);
  const snapshotId = hash({
    contract: 'TEST:long-history-snapshot/v1',
    instrument_id: LONG_HISTORY_ID,
    calendar: calendar.sealed_hash,
    bar_ids: fullBars.map((bar) => bar.id),
  });
  const cutoff = lastDate + 'T09:30:00Z';
  const inputHash = hash({ snapshot_id: snapshotId, calendar: calendar.sealed_hash, cutoff });
  const last = fullBars.at(-1)!;
  const observation: ObservationEvidence = frozen({
    id: hash(['TEST:long-history-observation/v1', snapshotId, inputHash]),
    strategy_version_id: 'ma-5-20/v1',
    kind: 'formal',
    status: Number(last.ma5) > Number(last.ma20) ? 'bullish' : 'neutral',
    reason_code: null,
    decision_date: lastDate,
    observed_at: cutoff,
    ma5: last.ma5,
    ma20: last.ma20,
    snapshot_id: snapshotId,
    input_hash: inputHash,
    run_id: 'TEST-long-history-fixed-input',
    attempt: 1,
    revises_id: null,
    inputs: {
      calendar_id: calendar.sealed_hash,
      cutoff,
      sample_count: fullBars.length,
      bars: fullBars.slice(-20),
    },
  });
  const context: ViewContext = frozen({
    id: hash(['TEST:long-history-view/v1', snapshotId, observation.id, cutoff]),
    instrument_id: LONG_HISTORY_ID,
    snapshot_id: snapshotId,
    quote_cutoff: cutoff,
    strategy_result_id: observation.id,
  });
  const capability = (available: boolean) => ({
    status: available ? ('available' as const) : ('disabled' as const),
    reason_code: 'FIXTURE_ONLY',
    reason: LONG_HISTORY_NOTE,
  });
  const instrument: Instrument = frozen({
    id: LONG_HISTORY_ID,
    symbol: 'LONG_HISTORY_ETF',
    venue: 'TEST',
    name: '五年合成日线 ETF（TEST，非真实行情）',
    asset_type: 'etf',
    currency: 'CNY',
    timezone: 'Asia/Shanghai',
    verification_status: 'fixture',
    capabilities: {
      daily_bars: capability(true),
      research: capability(true),
      simulation: capability(false),
      profile: capability(false),
      distributions: capability(false),
    },
  });
  const overview: PublishedOverview = frozen({
    instrument,
    data_mode: 'fixture',
    quote: {
      ...last,
      previous_close: fullBars.at(-2)!.close,
      change: mills((closeCents.at(-1)! - closeCents.at(-2)!) * 10),
      change_ratio: String((closeCents.at(-1)! - closeCents.at(-2)!) / closeCents.at(-2)!),
      as_of: last.completed_at,
    },
    strategy: observation,
    strategy_lagging: false,
    strategy_inputs_changed: false,
    metrics: [],
    quality: { status: 'valid', reason_code: null, reason: LONG_HISTORY_NOTE },
    view_context: context,
    provenance: {
      calendar_id: calendar.sealed_hash,
      calendar_covered_start: firstDate,
      calendar_covered_end: coveredEnd,
      calendar_as_of: calendar.as_of,
      input_hash: inputHash,
      source_evidence: {
        evidence_refs: [LONG_HISTORY_NOTE, 'TEST:long-history-nonlinear-cents/v2'],
      },
      calendar_evidence: { evidence_refs: [LONG_HISTORY_NOTE, calendar.calendar_id] },
    },
  });
  function startFor(range: LongHistoryRange) {
    if (!LONG_HISTORY_RANGES.includes(range)) throw new Error('LONG_HISTORY_RANGE_INVALID');
    if (range === 'all') return 0;
    const minimum = monthsBefore(lastDate, { '1m': 1, '3m': 3, '6m': 6, '1y': 12 }[range]);
    return dates.findIndex((day) => day >= minimum);
  }
  function response(range: LongHistoryRange, responseCheckedAt: string): PublishedBars {
    const now = checkedMicros(responseCheckedAt);
    if (now < checkedMicros(cutoff)) throw new Error('LONG_HISTORY_BEFORE_SNAPSHOT');
    const day = coverageLocalDay(now, calendar.timezone);
    const known = day <= calendar.covered_end;
    const completed = known
      ? sessions.filter((session) => checkedMicros(session.completed_at) <= now)
      : [];
    const later = known
      ? completed.filter((session) => session.trading_date > lastDate).length
      : null;
    const next = known
      ? (sessions.find((session) => checkedMicros(session.completed_at) > now)?.completed_at ??
        null)
      : null;
    const deadlines = [now + 60_000_000n];
    if (next !== null) deadlines.push(checkedMicros(next));
    if (known) deadlines.push(checkedMicros(coveredEnd + 'T16:00:00Z'));
    const expires = deadlines.reduce((minimum, value) => (value < minimum ? value : minimum));
    const coverage: MarketCoverage = {
      contract: 'market-coverage/v1',
      status: !known ? 'calendar_unknown' : later === 0 ? 'complete' : 'later_completed_sessions',
      checked_at: responseCheckedAt,
      expires_at: isoMicros(expires),
      anchor: { kind: 'etf', view_context: context },
      calendar: publicCalendar,
      completion: {
        rule: 'fixture_close_plus_30m',
        last_bar_completed_at: cutoff,
        next_session_completed_at: next,
      },
      range: {
        first_date: firstDate,
        last_date: lastDate,
        observed_count: fullBars.length,
        expected_count: fullBars.length,
      },
      later_completed_count: later,
      latest_completed_date: known ? completed.at(-1)!.trading_date : null,
    };
    return frozen({
      instrument_id: LONG_HISTORY_ID,
      data_mode: 'fixture',
      items: fullBars.slice(startFor(range)),
      view_context: context,
      as_of: lastDate,
      next_cursor: null,
      coverage,
      session_projection: !known
        ? null
        : {
            contract: 'market-session-projection/v1',
            missing_completed_dates: completed
              .filter((session) => session.trading_date > lastDate)
              .map((session) => session.trading_date),
          },
    });
  }
  function expected(fullIndex: number, range: LongHistoryRange = 'all'): LongHistoryExpected {
    const start = startFor(range);
    if (!Number.isSafeInteger(fullIndex) || fullIndex < start || fullIndex >= fullBars.length)
      throw new Error('LONG_HISTORY_INDEX_INVALID');
    const cents = closeCents[fullIndex];
    const basisCents = closeCents[start];
    const ma5 = average(fullIndex, 5);
    const ma20 = average(fullIndex, 20);
    return {
      date: dates[fullIndex],
      close: cents / 100,
      ma5,
      ma20,
      index: (cents * 100) / basisCents,
      ma5Index: ma5 === null ? null : (ma5 * 10_000) / basisCents,
      ma20Index: ma20 === null ? null : (ma20 * 10_000) / basisCents,
    };
  }
  return frozen({
    instrument,
    overview,
    context,
    observations: [observation],
    fullBars,
    dates,
    calendar,
    note: LONG_HISTORY_NOTE,
    response,
    expected,
  });
}
