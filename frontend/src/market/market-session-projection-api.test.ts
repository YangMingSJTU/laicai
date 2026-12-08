import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  marketCoverageDeadline,
  markMarketCoverageReceived,
  type MarketCoverage,
} from './market-coverage-api';
import {
  MarketSessionProjectionError,
  parseMarketSessionProjection,
  type MarketSessionProjection,
} from './market-session-projection-api';
import { sessionProjectionFixture } from './market-session-projection.test-support';
import { stockDailyFixture } from './stock-daily.test-support';

afterEach(() => vi.restoreAllMocks());

function laterCoverage(): MarketCoverage {
  const coverage = stockDailyFixture().coverage;
  return {
    ...coverage,
    status: 'later_completed_sessions',
    checked_at: '2026-10-26T09:30:01Z',
    expires_at: '2026-10-26T09:31:01Z',
    // These explicit synthetic sessions deliberately include a civil Sunday.
    // The projection parser must not invent an exchange weekday calendar.
    latest_completed_date: '2026-10-26',
    later_completed_count: 2,
  };
}

const projection = (missing_completed_dates: unknown) => ({
  contract: 'market-session-projection/v1',
  missing_completed_dates,
});

describe('same-response authoritative session projection', () => {
  it('preserves explicit dates and both admitted objects without weekday reconstruction', () => {
    const coverage = laterCoverage();
    const value: MarketSessionProjection = {
      contract: 'market-session-projection/v1',
      missing_completed_dates: ['2026-10-25', '2026-10-26'],
    };
    const before = structuredClone({ coverage, value });
    expect(parseMarketSessionProjection(value, coverage)).toBe(value);
    expect({ coverage, value }).toEqual(before);
  });

  it('accepts only an empty projection for complete coverage', () => {
    const coverage = stockDailyFixture().coverage;
    const value = projection([]);
    expect(parseMarketSessionProjection(value, coverage)).toBe(value);
    for (const invalid of [null, undefined, projection(['2026-10-21'])])
      expect(() => parseMarketSessionProjection(invalid, coverage)).toThrow(
        MarketSessionProjectionError,
      );
  });

  it.each(['calendar_unknown', 'empty'] as const)(
    'requires explicit null for %s rather than zero or an inferred date prefix',
    (state) => {
      const coverage =
        state === 'empty'
          ? null
          : ({
              ...stockDailyFixture().coverage,
              status: 'calendar_unknown',
              later_completed_count: null,
              latest_completed_date: null,
            } satisfies MarketCoverage);
      expect(parseMarketSessionProjection(null, coverage)).toBeNull();
      for (const invalid of [undefined, false, projection([]), projection(['2026-10-21'])])
        expect(() => parseMarketSessionProjection(invalid, coverage)).toThrow(
          'INVALID_MARKET_SESSION_PROJECTION',
        );
    },
  );

  it.each([
    ['missing', undefined],
    ['null', null],
    ['array envelope', []],
    ['primitive', true],
    ['missing contract', { missing_completed_dates: ['2026-10-25', '2026-10-26'] }],
    ['missing dates', { contract: 'market-session-projection/v1' }],
    ['future version', { ...projection(['2026-10-25', '2026-10-26']), contract: 'v2' }],
    ['extra identity', { ...projection(['2026-10-25', '2026-10-26']), snapshot_id: 'other' }],
    ['extra clock', { ...projection(['2026-10-25', '2026-10-26']), checked_at: 'now' }],
    ['non-array dates', projection('2026-10-26')],
    ['null dates', projection(null)],
    ['empty late list', projection([])],
    ['truncated list', projection(['2026-10-26'])],
    ['extra date', projection(['2026-10-24', '2026-10-25', '2026-10-26'])],
    ['duplicate', projection(['2026-10-26', '2026-10-26'])],
    ['descending', projection(['2026-10-26', '2026-10-25'])],
    ['at last price', projection(['2026-10-20', '2026-10-26'])],
    ['before last price', projection(['2026-10-19', '2026-10-26'])],
    ['beyond latest completed', projection(['2026-10-25', '2026-10-27'])],
    ['does not reach latest', projection(['2026-10-24', '2026-10-25'])],
    ['impossible date', projection(['2026-02-30', '2026-10-26'])],
    ['year zero', projection(['0000-10-25', '2026-10-26'])],
    ['noncanonical date', projection(['2026-10-5', '2026-10-26'])],
    ['date whitespace', projection(['2026-10-25 ', '2026-10-26'])],
    ['timestamp', projection(['2026-10-25T00:00:00Z', '2026-10-26'])],
    ['number', projection([20261025, '2026-10-26'])],
    ['null member', projection([null, '2026-10-26'])],
    ['nested array', projection([['2026-10-25'], '2026-10-26'])],
    ['sparse array', projection(Object.assign(new Array(2), { 1: '2026-10-26' }))],
  ])('rejects %s without fallback', (_label, value) => {
    expect(() => parseMarketSessionProjection(value, laterCoverage())).toThrow(
      'INVALID_MARKET_SESSION_PROJECTION',
    );
  });

  it('admits exactly 10000 explicit dates but rejects 10001 instead of truncating', () => {
    const dates = Array.from({ length: 10_001 }, (_, index) =>
      new Date(Date.UTC(2027, 0, 1 + index)).toISOString().slice(0, 10),
    );
    const coverage = laterCoverage();
    coverage.later_completed_count = 10_000;
    coverage.latest_completed_date = dates[9_999];
    const accepted = projection(dates.slice(0, 10_000));
    expect(parseMarketSessionProjection(accepted, coverage)).toBe(accepted);
    coverage.later_completed_count = 10_001;
    coverage.latest_completed_date = dates[10_000];
    expect(() => parseMarketSessionProjection(projection(dates), coverage)).toThrow(
      MarketSessionProjectionError,
    );
    expect(dates).toHaveLength(10_001);
  });

  it('does not read a new clock or replace the original coverage deadline', () => {
    const coverage = laterCoverage();
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-26T09:30:11Z'));
    const originalDeadline = markMarketCoverageReceived(coverage, 100);
    expect(originalDeadline).toBe(50_100);
    const clock = vi
      .spyOn(Date, 'now')
      .mockImplementation(() => {
        throw new Error('PROJECTION_MUST_NOT_READ_CLOCK');
      })
      .mockClear();
    const monotonic = vi.spyOn(performance, 'now').mockImplementation(() => {
      throw new Error('PROJECTION_MUST_NOT_CREATE_DEADLINE');
    });
    parseMarketSessionProjection(projection(['2026-10-25', '2026-10-26']), coverage);
    expect(marketCoverageDeadline(coverage)).toBe(originalDeadline);
    expect(clock).not.toHaveBeenCalled();
    expect(monotonic).not.toHaveBeenCalled();
  });

  it('copies only explicitly supplied synthetic dates in the shared fixture helper', () => {
    const coverage = laterCoverage();
    const dates = ['2026-10-25', '2026-10-26'];
    const value = sessionProjectionFixture(coverage, dates);
    expect(value).toEqual(projection(dates));
    expect(value?.missing_completed_dates).not.toBe(dates);
    expect(sessionProjectionFixture(coverage)?.missing_completed_dates).toEqual([]);
    expect(sessionProjectionFixture(null)).toBeNull();
    expect(sessionProjectionFixture({ ...coverage, status: 'calendar_unknown' })).toBeNull();
  });
});
