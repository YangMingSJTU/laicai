import { createHash } from 'node:crypto';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  createLongHistoryFixture,
  LONG_HISTORY_ID,
  LONG_HISTORY_NOTE,
  LONG_HISTORY_RANGES,
  LONG_HISTORY_SCOPE,
  type LongHistoryRange,
} from '../../e2e/long-history-fixture';
import {
  getInstruments,
  getOverview,
  getPublishedBars,
  getPublishedObservations,
  validatePublishedObservationPages,
  type PublishedBars,
} from './api';
import {
  coverageMicros,
  parseMarketCoverage,
  validateEtfCoverageContext,
} from './market-coverage-api';
import { buildPriceIndex } from './price-index';

const CHECKED = '2026-10-23T10:00:00Z';
const digest = (value: unknown) => createHash('sha256').update(JSON.stringify(value)).digest('hex');
function admit(body: PublishedBars, range: LongHistoryRange = 'all') {
  return parseMarketCoverage(body.coverage, {
    kind: 'etf',
    mode: 'fixture',
    view_context: body.view_context,
    as_of: body.as_of,
    range,
    items: body.items,
  });
}
afterEach(() => vi.unstubAllGlobals());

describe('five-calendar-year explicitly synthetic ETF fixture', () => {
  it('has a separate TEST identity, display/research fixture capabilities and honest footnote', () => {
    const fixture = createLongHistoryFixture(CHECKED);
    expect(LONG_HISTORY_SCOPE).toBe('fixture');
    expect(fixture.instrument).toMatchObject({
      id: LONG_HISTORY_ID,
      venue: 'TEST',
      symbol: 'LONG_HISTORY_ETF',
      asset_type: 'etf',
      verification_status: 'fixture',
      currency: 'CNY',
      timezone: 'Asia/Shanghai',
    });
    expect(fixture.instrument.capabilities.daily_bars.status).toBe('available');
    expect(fixture.instrument.capabilities.research.status).toBe('available');
    expect(fixture.instrument.capabilities.simulation.status).toBe('disabled');
    expect(fixture.instrument.capabilities.profile.status).toBe('disabled');
    expect(fixture.instrument.capabilities.distributions.status).toBe('disabled');
    expect(fixture.overview.data_mode).toBe('fixture');
    expect(fixture.note).toBe(LONG_HISTORY_NOTE);
    expect(fixture.overview.quality.reason).toBe(LONG_HISTORY_NOTE);
    expect(fixture.note).toContain('非真实交易日历或真实行情');
  });

  it.each([
    ['2026-10-23T09:29:59.999999Z', '2026-10-22'],
    ['2026-10-23T09:30:00Z', '2026-10-23'],
    ['2026-10-25T10:00:00Z', '2026-10-23'],
    ['2026-10-26T09:29:59Z', '2026-10-23'],
    ['2026-10-26T09:30:00Z', '2026-10-26'],
  ])('selects the actual last completed synthetic weekday at %s', (checked, last) => {
    const fixture = createLongHistoryFixture(checked);
    expect(fixture.dates.at(-1)).toBe(last);
    expect(fixture.overview.quote.completed_at).toBe(last + 'T09:00:00Z');
    expect(fixture.overview.quote.received_at).toBe(last + 'T09:30:00Z');
    expect(fixture.context.quote_cutoff).toBe(last + 'T09:30:00Z');
    expect(fixture.observations[0].observed_at).toBe(last + 'T09:30:00Z');
    expect(fixture.response('all', checked).coverage.completion.rule).toBe(
      'fixture_close_plus_30m',
    );
    const bound = coverageMicros(checked)!;
    expect(coverageMicros(fixture.context.quote_cutoff)! <= bound).toBe(true);
    expect(coverageMicros(fixture.overview.quote.as_of)! <= bound).toBe(true);
    expect(coverageMicros(fixture.observations[0].observed_at)! <= bound).toBe(true);
  });

  it.each(['2026-10-23T10:00:00Z', '2024-02-29T09:30:00Z', '2025-03-03T10:00:00Z'])(
    'enumerates every weekday over at least five calendar years at %s, without a holiday claim',
    (checked) => {
      const fixture = createLongHistoryFixture(checked);
      const last = fixture.dates.at(-1)!;
      const anniversary = new Date(last + 'T00:00:00Z');
      anniversary.setUTCFullYear(anniversary.getUTCFullYear() - 5);
      expect(fixture.dates[0] <= anniversary.toISOString().slice(0, 10)).toBe(true);
      expect(fixture.dates.length).toBeGreaterThanOrEqual(1305);
      expect(fixture.dates.length).toBeLessThanOrEqual(1310);
      const independentlyEnumerated: string[] = [];
      const date = new Date(fixture.dates[0] + 'T00:00:00Z');
      while (date.toISOString().slice(0, 10) <= last) {
        if (date.getUTCDay() > 0 && date.getUTCDay() < 6)
          independentlyEnumerated.push(date.toISOString().slice(0, 10));
        date.setUTCDate(date.getUTCDate() + 1);
      }
      expect(fixture.dates).toEqual(independentlyEnumerated);
      expect(fixture.dates).toContain('2024-02-29');
      expect(fixture.calendar.covered_start).toBe(fixture.dates[0]);
      expect(fixture.calendar.covered_end >= checked.slice(0, 10)).toBe(true);
      expect(fixture.calendar.sessions.length).toBeGreaterThan(fixture.dates.length);
      expect(
        fixture.calendar.sessions.every((session) => session.close_at.endsWith('T09:00:00Z')),
      ).toBe(true);
      expect(
        fixture.calendar.sessions.every((session) => session.completed_at.endsWith('T09:30:00Z')),
      ).toBe(true);
    },
  );

  it('binds the exact calendar, every raw bar, snapshot, quote, source and observation', () => {
    const fixture = createLongHistoryFixture(CHECKED);
    const { sealed_hash, ...calendar } = fixture.calendar;
    expect(sealed_hash).toBe(digest(calendar));
    for (const bar of fixture.fullBars) {
      const { id, raw_hash } = bar;
      const fact = Object.fromEntries(
        Object.entries(bar).filter(([key]) => !['id', 'raw_hash', 'ma5', 'ma20'].includes(key)),
      );
      expect(raw_hash).toBe(digest({ contract: 'TEST:long-history-bar/v1', ...fact }));
      expect(id).toBe(digest(['TEST:long-history-bar-id/v1', raw_hash]));
      expect(bar.source_id).toBe('TEST:long-history-nonlinear-cents/v2');
    }
    const expectedSnapshot = digest({
      contract: 'TEST:long-history-snapshot/v1',
      instrument_id: LONG_HISTORY_ID,
      calendar: sealed_hash,
      bar_ids: fixture.fullBars.map((bar) => bar.id),
    });
    expect(fixture.context.snapshot_id).toBe(expectedSnapshot);
    expect(fixture.context.strategy_result_id).toBe(fixture.observations[0].id);
    expect(fixture.overview.strategy).toEqual(fixture.observations[0]);
    expect(fixture.overview.quote.id).toBe(fixture.fullBars.at(-1)!.id);
    expect(fixture.overview.quote.close).toBe(fixture.fullBars.at(-1)!.close);
    expect(fixture.overview.quote.previous_close).toBe(fixture.fullBars.at(-2)!.close);
    const deltaCents =
      Math.round(Number(fixture.fullBars.at(-1)!.close) * 100) -
      Math.round(Number(fixture.fullBars.at(-2)!.close) * 100);
    expect(Number(fixture.overview.quote.change)).toBe(deltaCents / 100);
    expect(Number(fixture.overview.quote.change_ratio)).toBeCloseTo(
      deltaCents / Math.round(Number(fixture.fullBars.at(-2)!.close) * 100),
      14,
    );
    expect(fixture.observations[0].snapshot_id).toBe(expectedSnapshot);
    expect(fixture.observations[0].inputs).toEqual({
      calendar_id: sealed_hash,
      cutoff: fixture.context.quote_cutoff,
      sample_count: fixture.fullBars.length,
      bars: fixture.fullBars.slice(-20),
    });
    const body = fixture.response('all', CHECKED);
    expect(() =>
      validateEtfCoverageContext(
        body.coverage,
        fixture.context,
        'Asia/Shanghai',
        fixture.overview.provenance,
      ),
    ).not.toThrow();
  });

  it('computes every exact original close and full-input MA against independent summation', () => {
    const fixture = createLongHistoryFixture(CHECKED);
    // Independent direct integer oracle, not fixture.expected or its prefix sum.
    const centsAt = (position: number) =>
      200 +
      2 * position +
      2 * (((position * 17) % 43) - ((position * 7) % 29) + (Math.floor(position / 97) % 2) * 11);
    fixture.fullBars.forEach((bar, index) => {
      const originalCents = centsAt(index);
      expect(Number(bar.close)).toBe(originalCents / 100);
      expect(Number(bar.open)).toBe((originalCents - 1) / 100);
      expect(Number(bar.high)).toBe((originalCents + 2) / 100);
      expect(Number(bar.low)).toBe((originalCents - 2) / 100);
      expect(Number(bar.volume)).toBe(100_000 + index);
      expect(Number(bar.turnover)).toBe((originalCents * (100_000 + index)) / 100);
      for (const window of [5, 20] as const) {
        const value = bar[window === 5 ? 'ma5' : 'ma20'];
        if (index + 1 < window) expect(value).toBeNull();
        else {
          let cents = 0;
          for (let member = index - window + 1; member <= index; member++) cents += centsAt(member);
          expect(Number(value)).toBe(cents / (window * 100));
        }
      }
      expect(fixture.expected(index)).toMatchObject({
        date: bar.trading_date,
        close: Number(bar.close),
        ma5: bar.ma5 === null ? null : Number(bar.ma5),
        ma20: bar.ma20 === null ? null : Number(bar.ma20),
      });
    });
    expect(fixture.overview.strategy!.status).toBe(
      Number(fixture.fullBars.at(-1)!.ma5) > Number(fixture.fullBars.at(-1)!.ma20)
        ? 'bullish'
        : 'neutral',
    );
  });

  it('uses positive even cents with genuine nonlinear rises/falls and distinct window shapes', () => {
    const fixture = createLongHistoryFixture(CHECKED);
    const cents = fixture.fullBars.map((bar) => Math.round(Number(bar.close) * 100));
    expect(cents.slice(0, 8)).toEqual([200, 222, 244, 180, 202, 282, 218, 240]);
    expect(
      cents.every((value) => Number.isSafeInteger(value) && value > 2 && value % 2 === 0),
    ).toBe(true);
    const changes = cents.slice(1).map((value, index) => value - cents[index]);
    expect(changes.some((value) => value > 0)).toBe(true);
    expect(changes.some((value) => value < 0)).toBe(true);
    expect(new Set(changes).size).toBeGreaterThan(5);
    expect(
      new Set(changes.slice(1).map((value, index) => value - changes[index])).size,
    ).toBeGreaterThan(5);
    const shape = (start: number) =>
      cents.slice(start, start + 50).map((value) => value / cents[start]);
    expect(shape(200)).not.toEqual(shape(600));
    expect(fixture.fullBars[4].ma5).toBe('2.096');
    expect(fixture.expected(0).index).toBe(100);
  });

  it.each(LONG_HISTORY_RANGES)(
    'admits %s with calendar-month filtering and full warm-up',
    (range) => {
      const fixture = createLongHistoryFixture(CHECKED);
      const body = fixture.response(range, CHECKED);
      expect(admit(body, range)).toBe(body.coverage);
      expect(body.view_context).toEqual(fixture.context);
      expect(body.coverage.range).toEqual({
        first_date: fixture.dates[0],
        last_date: fixture.dates.at(-1),
        observed_count: fixture.dates.length,
        expected_count: fixture.dates.length,
      });
      const last = new Date(fixture.dates.at(-1)! + 'T00:00:00Z');
      const months = range === 'all' ? null : { '1m': 1, '3m': 3, '6m': 6, '1y': 12 }[range];
      const lower =
        months === null
          ? fixture.dates[0]
          : (() => {
              const yearMonth = new Date(
                Date.UTC(last.getUTCFullYear(), last.getUTCMonth() - months, 1),
              );
              const max = new Date(
                Date.UTC(yearMonth.getUTCFullYear(), yearMonth.getUTCMonth() + 1, 0),
              ).getUTCDate();
              yearMonth.setUTCDate(Math.min(last.getUTCDate(), max));
              return yearMonth.toISOString().slice(0, 10);
            })();
      expect(body.items).toEqual(fixture.fullBars.filter((bar) => bar.trading_date >= lower));
      expect(body.items.at(-1)).toEqual(fixture.fullBars.at(-1));
      if (range !== 'all') {
        expect(body.items.length).toBeLessThan(fixture.fullBars.length);
        expect(body.items[0].ma20).not.toBeNull();
      }
      const raw = body.items.map((bar) => ({ date: bar.trading_date, close: Number(bar.close) }));
      const averages = {
        ma5: body.items.map((bar) => (bar.ma5 === null ? null : Number(bar.ma5))),
        ma20: body.items.map((bar) => (bar.ma20 === null ? null : Number(bar.ma20))),
      };
      const indexed = buildPriceIndex(raw, averages);
      expect(indexed.status).toBe('ready');
      if (indexed.status !== 'ready') throw new Error('INDEX_EXPECTED_READY');
      expect(indexed.basis).toEqual(raw[0]);
      expect(indexed.prices[0]).toBe(100);
      const offset = fixture.fullBars.length - body.items.length;
      body.items.forEach((_, localIndex) => {
        const expected = fixture.expected(offset + localIndex, range);
        expect(indexed.prices[localIndex]).toBeCloseTo(expected.index, 11);
        for (const key of ['ma5', 'ma20'] as const) {
          const expectedAverage = expected[key === 'ma5' ? 'ma5Index' : 'ma20Index'];
          const actual = indexed.averages![key][localIndex];
          if (expectedAverage === null) expect(actual).toBeNull();
          else expect(actual).toBeCloseTo(expectedAverage, 11);
        }
      });
    },
  );

  it('renews only same-snapshot coverage at completion, calendar-end and unknown boundaries', () => {
    const fixture = createLongHistoryFixture('2026-10-23T09:30:00Z');
    const before = fixture.response('all', '2026-10-26T09:29:59.999999Z');
    const exact = fixture.response('all', '2026-10-26T09:30:00Z');
    expect(before.coverage.status).toBe('complete');
    expect(before.coverage.expires_at).toBe('2026-10-26T09:30:00.000000Z');
    expect(before.coverage.completion.next_session_completed_at).toBe('2026-10-26T09:30:00Z');
    expect(exact.coverage.status).toBe('later_completed_sessions');
    expect(exact.coverage.later_completed_count).toBe(1);
    expect(exact.coverage.latest_completed_date).toBe('2026-10-26');
    const nearEnd = fixture.response('all', '2026-11-06T15:59:50Z');
    expect(nearEnd.coverage.expires_at).toBe('2026-11-06T16:00:00.000000Z');
    const unknown = fixture.response('all', '2026-11-06T16:00:00Z');
    expect(unknown.coverage).toMatchObject({
      status: 'calendar_unknown',
      later_completed_count: null,
      latest_completed_date: null,
      completion: { next_session_completed_at: null },
    });
    for (const body of [before, exact, nearEnd, unknown]) {
      expect(() => admit(body)).not.toThrow();
      expect(body.items).toEqual(fixture.fullBars);
      expect(body.view_context).toEqual(fixture.context);
      expect(body.coverage.calendar.sealed_hash).toBe(fixture.calendar.sealed_hash);
    }
  });

  it.each([
    ['2026-03-31T09:30:00Z', '1m', '2026-03-02'],
    ['2024-03-29T09:30:00Z', '1m', '2024-02-29'],
    ['2024-02-29T09:30:00Z', '1y', '2023-02-28'],
  ] as const)(
    'clamps calendar months before selecting explicit weekdays: %s %s',
    (clock, range, first) => {
      const fixture = createLongHistoryFixture(clock);
      const body = fixture.response(range, clock);
      expect(body.items[0].trading_date).toBe(first);
      expect(body.items[0].ma20).not.toBeNull();
      expect(() => admit(body, range)).not.toThrow();
    },
  );

  it('has no implicit clock/fetch or mutation and is stable for a given supplied clock', () => {
    const fetch = vi.fn(() => {
      throw new Error('NO_FETCH_ALLOWED');
    });
    vi.stubGlobal('fetch', fetch);
    const originalNow = Date.now;
    const now = vi.spyOn(Date, 'now').mockImplementation(() => {
      throw new Error('NO_CLOCK_ALLOWED');
    });
    try {
      const one = createLongHistoryFixture(CHECKED);
      const two = createLongHistoryFixture(CHECKED);
      const before = JSON.stringify(one);
      expect(one.response('all', CHECKED)).toEqual(two.response('all', CHECKED));
      one.response('1m', '2026-10-26T10:00:00Z');
      one.expected(100);
      expect(JSON.stringify(one)).toBe(before);
      expect(Object.isFrozen(one.fullBars)).toBe(true);
      expect(Object.isFrozen(one.fullBars[0])).toBe(true);
      expect(fetch).not.toHaveBeenCalled();
      expect(now).not.toHaveBeenCalled();
    } finally {
      now.mockRestore();
    }
    expect(Date.now).toBe(originalNow);
  });

  it.each([
    '',
    'not-a-time',
    '2026-02-30T10:00:00Z',
    '2026-10-23T10:00:00',
    '2026-10-23T18:00:00+08:00',
  ])('rejects invalid/non-UTC input %s without a guessed clock', (value) => {
    expect(() => createLongHistoryFixture(value)).toThrow('LONG_HISTORY_CHECKED_AT_INVALID');
  });
  it('rejects an earlier clock, unknown range and out-of-range sample rather than fabricating values', () => {
    const fixture = createLongHistoryFixture(CHECKED);
    expect(() => fixture.response('all', '2026-10-23T09:29:59Z')).toThrow(
      'LONG_HISTORY_BEFORE_SNAPSHOT',
    );
    expect(() => fixture.response('5y' as LongHistoryRange, CHECKED)).toThrow(
      'LONG_HISTORY_RANGE_INVALID',
    );
    for (const index of [-1, 0.5, fixture.fullBars.length, NaN])
      expect(() => fixture.expected(index)).toThrow('LONG_HISTORY_INDEX_INVALID');
    expect(() => fixture.expected(0, '1m')).toThrow('LONG_HISTORY_INDEX_INVALID');
  });
});

describe('real production getters over closed in-memory long-history DTOs', () => {
  it('admits catalog, overview, every range and fixed observation through actual parsers without IO or clock patches', async () => {
    const clock = new Date().toISOString();
    const fixture = createLongHistoryFixture(clock);
    const calls: URL[] = [];
    const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost');
      calls.push(url);
      expect(init?.cache).toBe('no-store');
      expect(init?.method ?? 'GET').toBe('GET');
      const path = decodeURIComponent(url.pathname);
      let body: unknown;
      if (path === '/api/v1/instruments')
        body = { catalog_source: 'configured_candidate', items: [fixture.instrument] };
      else if (path === `/api/v1/instruments/${LONG_HISTORY_ID}/overview`) body = fixture.overview;
      else {
        expect(url.searchParams.get('view_context')).toBe(fixture.context.id);
        if (path.endsWith('/bars'))
          body = fixture.response(url.searchParams.get('interval') as LongHistoryRange, clock);
        else if (path.endsWith('/observations'))
          body = {
            instrument_id: LONG_HISTORY_ID,
            data_mode: 'fixture',
            items: fixture.observations,
            view_context: fixture.context,
            as_of: fixture.context.quote_cutoff,
            next_cursor: null,
          };
        else throw new Error('CLOSED_GET_ONLY');
      }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
      });
    });
    vi.stubGlobal('fetch', fetch);
    expect((await getInstruments()).items).toEqual([fixture.instrument]);
    expect(await getOverview(LONG_HISTORY_ID)).toEqual(fixture.overview);
    for (const range of LONG_HISTORY_RANGES) {
      const result = await getPublishedBars(LONG_HISTORY_ID, 'fixture', fixture.context.id, range);
      expect(result).toEqual(fixture.response(range, clock));
      validateEtfCoverageContext(
        result.coverage,
        fixture.context,
        fixture.instrument.timezone,
        fixture.overview.provenance,
      );
    }
    const observations = await getPublishedObservations(
      LONG_HISTORY_ID,
      'fixture',
      fixture.context.id,
      undefined,
      undefined,
      3,
    );
    expect(observations.items).toEqual(fixture.observations);
    expect(() =>
      validatePublishedObservationPages([observations], fixture.context, 'fixture'),
    ).not.toThrow();
    expect(calls).toHaveLength(8);
    expect(
      calls
        .filter((url) => url.pathname.endsWith('/bars'))
        .map((url) => url.searchParams.get('interval')),
    ).toEqual(LONG_HISTORY_RANGES);
  });

  it.each([
    'snapshot',
    'cutoff',
    'strategy',
    'calendar',
    'mode',
    'gap-count',
    'real-rule',
  ] as const)(
    'rejects a mismatched %s through the actual getter or same-overview anchor validator',
    async (change) => {
      const clock = new Date().toISOString();
      const fixture = createLongHistoryFixture(clock);
      const body = structuredClone(fixture.response('all', clock));
      // Detach the anchor before poisoning: the valid fixture deliberately
      // shares its context object, and structuredClone preserves that alias.
      body.coverage.anchor = structuredClone(body.coverage.anchor);
      if (body.coverage.anchor.kind === 'etf') {
        if (change === 'snapshot') body.coverage.anchor.view_context.snapshot_id = 'f'.repeat(64);
        if (change === 'cutoff')
          body.coverage.anchor.view_context.quote_cutoff = '2020-01-01T09:30:00Z';
        if (change === 'strategy') body.coverage.anchor.view_context.strategy_result_id = null;
      }
      if (change === 'calendar') body.coverage.calendar.sealed_hash = 'f'.repeat(64);
      if (change === 'mode') body.data_mode = 'real';
      if (change === 'gap-count') body.coverage.range.expected_count++;
      if (change === 'real-rule') body.coverage.completion.rule = 'baostock_1730';
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response(JSON.stringify(body), { status: 200 })),
      );
      if (change === 'calendar') {
        const result = await getPublishedBars(
          LONG_HISTORY_ID,
          'fixture',
          fixture.context.id,
          'all',
        );
        expect(() =>
          validateEtfCoverageContext(
            result.coverage,
            fixture.context,
            'Asia/Shanghai',
            fixture.overview.provenance,
          ),
        ).toThrow('INVALID_MARKET_COVERAGE');
      } else
        await expect(
          getPublishedBars(LONG_HISTORY_ID, 'fixture', fixture.context.id, 'all'),
        ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );
});
