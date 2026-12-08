import { afterEach, describe, expect, it, vi } from 'vitest';
import { getPublishedBars } from './api';
import { getStockDaily } from './stock-daily-api';
import { publishedFixture } from './published.test-support';
import { stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { etfCoverageFixture, stockCoverageFixture } from './market-coverage.test-support';
import {
  coverageMicros,
  markMarketCoverageReceived,
  marketCoverageDeadline,
  parseMarketCoverage,
  validateEtfCoverageContext,
  type MarketCoverage,
} from './market-coverage-api';
import { jsonResponse } from './api.test-support';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
const fixture = () => {
  const f = publishedFixture();
  const expected = {
    kind: 'etf' as const,
    mode: f.barResponse.data_mode,
    view_context: f.context,
    as_of: f.barResponse.as_of,
    range: '3m' as const,
    items: f.barResponse.items,
  };
  return { f, expected, value: structuredClone(f.barResponse.coverage) };
};
describe('mandatory same-anchor market coverage', () => {
  it('admits the fixture close+30 boundary without rewriting original bar completion', () => {
    const { f, expected, value } = fixture();
    expect(parseMarketCoverage(value, expected)).toBe(value);
    expect(value.completion.last_bar_completed_at).toContain('07:30:00');
    expect(f.barResponse.items.at(-1)!.completed_at).toContain('07:00:00');
  });
  it('keeps full sealed counts while accepting a clipped range subset', () => {
    const { expected, value } = fixture();
    expect(
      parseMarketCoverage(value, { ...expected, items: expected.items.slice(-2) }).range
        .observed_count,
    ).toBe(44);
  });
  it('requires nonempty ready bars and all to contain the full sealed range', () => {
    const { expected, value } = fixture();
    expect(() => parseMarketCoverage(value, { ...expected, items: [] })).toThrow();
    expect(() =>
      parseMarketCoverage(value, { ...expected, range: 'all', items: expected.items.slice(-2) }),
    ).toThrow();
    expect(parseMarketCoverage(value, { ...expected, range: 'all' })).toBe(value);
  });
  it('distinguishes unknown calendar dates from zero later sessions', () => {
    const { f, expected } = fixture();
    const unknown = etfCoverageFixture(
      f.barResponse,
      f.overview.provenance,
      '2026-10-20T10:00:00Z',
    );
    expect(parseMarketCoverage(unknown, expected).later_completed_count).toBeNull();
    expect(unknown.latest_completed_date).toBeNull();
  });
  it('admits a positive later-completed count without changing the sealed prices', () => {
    const { expected, value } = fixture();
    value.calendar.covered_end = '2026-12-31';
    value.checked_at = '2026-10-20T10:00:00Z';
    value.expires_at = '2026-10-20T10:01:00Z';
    value.status = 'later_completed_sessions';
    value.latest_completed_date = '2026-10-20';
    value.later_completed_count = 60;
    expect(parseMarketCoverage(value, expected).range).toEqual(fixture().value.range);
  });
  it.each([
    [
      'missing field',
      (v: MarketCoverage) => {
        delete (v as Partial<MarketCoverage>).status;
      },
    ],
    [
      'extra field',
      (v: MarketCoverage) => {
        Object.assign(v, { future: true });
      },
    ],
    [
      'boolean count',
      (v: MarketCoverage) => {
        Object.assign(v.range, { observed_count: true });
      },
    ],
    [
      'expected count mismatch',
      (v: MarketCoverage) => {
        v.range.expected_count++;
      },
    ],
    [
      'range too short',
      (v: MarketCoverage) => {
        v.range.first_date = v.range.last_date;
      },
    ],
    [
      'zero TTL',
      (v: MarketCoverage) => {
        v.expires_at = v.checked_at;
      },
    ],
    [
      'long TTL',
      (v: MarketCoverage) => {
        v.expires_at = new Date(Date.parse(v.checked_at) + 60_001).toISOString();
      },
    ],
    [
      'non UTC',
      (v: MarketCoverage) => {
        v.checked_at = v.checked_at.replace('Z', '+08:00');
      },
    ],
    [
      'invalid calendar date',
      (v: MarketCoverage) => {
        v.calendar.covered_end = '2026-02-30';
      },
    ],
    [
      'bad timezone',
      (v: MarketCoverage) => {
        v.calendar.timezone = 'Not/AZone';
      },
    ],
    [
      'non hash calendar seal',
      (v: MarketCoverage) => {
        v.calendar.sealed_hash = 'source-label';
      },
    ],
    [
      'calendar after check',
      (v: MarketCoverage) => {
        v.calendar.as_of = '2099-01-01T00:00:00Z';
      },
    ],
    [
      'wrong context snapshot',
      (v: MarketCoverage) => {
        if (v.anchor.kind === 'etf') v.anchor.view_context.snapshot_id = 'other';
      },
    ],
    [
      'wrong context cutoff',
      (v: MarketCoverage) => {
        if (v.anchor.kind === 'etf') v.anchor.view_context.quote_cutoff = '2026-01-01T00:00:00Z';
      },
    ],
    [
      'wrong strategy reference',
      (v: MarketCoverage) => {
        if (v.anchor.kind === 'etf') v.anchor.view_context.strategy_result_id = null;
      },
    ],
    [
      'anchor extra field',
      (v: MarketCoverage) => {
        Object.assign(v.anchor, { permit: true });
      },
    ],
    [
      'next in past',
      (v: MarketCoverage) => {
        v.completion.next_session_completed_at = v.checked_at;
      },
    ],
    [
      'wrong completion date',
      (v: MarketCoverage) => {
        v.completion.last_bar_completed_at = '2026-01-01T07:30:00Z';
      },
    ],
    [
      'unknown with zero count',
      (v: MarketCoverage) => {
        v.status = 'calendar_unknown';
        v.later_completed_count = 0;
      },
    ],
    [
      'complete with null latest',
      (v: MarketCoverage) => {
        v.latest_completed_date = null;
      },
    ],
    [
      'later with zero count',
      (v: MarketCoverage) => {
        v.status = 'later_completed_sessions';
      },
    ],
  ] as const)('rejects %s', (_, change) => {
    const { expected, value } = fixture();
    change(value);
    expect(() => parseMarketCoverage(value, expected)).toThrow('INVALID_MARKET_COVERAGE');
  });
  it('binds the overview sealed calendar hash, not the source calendar label', () => {
    const { f, value } = fixture();
    expect(() =>
      validateEtfCoverageContext(value, f.context, f.instrument.timezone, f.overview.provenance),
    ).not.toThrow();
    expect(value.calendar.calendar_id).not.toBe(f.overview.provenance!.calendar_id);
    expect(() =>
      validateEtfCoverageContext(
        value,
        { ...f.context, quote_cutoff: '2026-01-01T00:00:00Z' },
        f.instrument.timezone,
        f.overview.provenance,
      ),
    ).toThrow();
    expect(() =>
      validateEtfCoverageContext(value, f.context, f.instrument.timezone, {
        ...f.overview.provenance!,
        calendar_id: 'd'.repeat(64),
      }),
    ).toThrow();
    expect(() =>
      validateEtfCoverageContext(value, f.context, 'Asia/Hong_Kong', f.overview.provenance),
    ).toThrow();
  });
  it('accepts a legitimate fixture bar clock distinct from its calendar completion boundary', () => {
    const { expected, value } = fixture();
    const last = expected.items.at(-1)!;
    last.completed_at = last.trading_date + 'T07:10:00Z';
    expected.view_context.quote_cutoff = last.trading_date + 'T08:00:00Z';
    if (value.anchor.kind === 'etf') value.anchor.view_context = { ...expected.view_context };
    value.calendar.as_of = last.trading_date + 'T08:00:00Z';
    value.checked_at = last.trading_date + 'T08:00:00Z';
    value.expires_at = last.trading_date + 'T08:01:00Z';
    expect(parseMarketCoverage(value, expected).completion.last_bar_completed_at).toContain(
      '07:30:00',
    );
  });
  it('binds every stock receipt and original calendar field', () => {
    const ready = stockDailyFixture();
    const expected = {
      kind: 'stock' as const,
      instrument_id: ready.instrument_id,
      snapshot_id: ready.snapshot.id,
      receipt_id: ready.receipt.id,
      receipt_ordinal: ready.receipt.ordinal,
      receipt_completed_at: ready.receipt.completed_at,
      receipt_recorded_at: ready.receipt.recorded_at,
      range: ready.snapshot.fact.range,
      calendar: ready.snapshot.fact.calendar,
    };
    expect(parseMarketCoverage(ready.coverage, expected)).toBe(ready.coverage);
    for (const mutate of [
      (v: MarketCoverage) => {
        if (v.anchor.kind === 'stock') v.anchor.receipt_id = 'c'.repeat(64);
      },
      (v: MarketCoverage) => {
        if (v.anchor.kind === 'stock') v.anchor.receipt_ordinal++;
      },
      (v: MarketCoverage) => {
        v.calendar.sealed_hash = 'c'.repeat(64);
      },
      (v: MarketCoverage) => {
        v.calendar.as_of = '2026-10-20T10:00:05.123455Z';
      },
      (v: MarketCoverage) => {
        v.completion.last_bar_completed_at = '2026-10-20T07:30:00Z';
      },
      (v: MarketCoverage) => {
        v.checked_at = '2026-10-20T10:00:06.123455Z';
      },
    ]) {
      const v = structuredClone(ready.coverage);
      mutate(v);
      expect(() => parseMarketCoverage(v, expected)).toThrow();
    }
  });
  it('requires checked after the complete context cutoff and bars received before that cutoff', () => {
    const { expected, value } = fixture();
    const bar = expected.items.at(-1)!;
    bar.received_at = bar.trading_date + 'T08:00:00Z';
    expect(() => parseMarketCoverage(value, expected)).toThrow();
    expected.view_context.quote_cutoff = bar.received_at;
    if (value.anchor.kind === 'etf') value.anchor.view_context = { ...expected.view_context };
    expect(() => parseMarketCoverage(value, expected)).toThrow();
  });
  it('bounds expiry by the next completed session and local calendar midnight', () => {
    const { expected, value } = fixture();
    value.calendar.covered_end = '2026-12-31';
    value.completion.next_session_completed_at = '2026-07-31T07:30:00Z';
    value.expires_at = '2026-07-31T07:30:00.000001Z';
    expect(() => parseMarketCoverage(value, expected)).toThrow();
    const day = structuredClone(fixture().value);
    day.checked_at = day.range.last_date + 'T15:59:30Z';
    day.expires_at = new Date(Date.parse(day.checked_at) + 30_001).toISOString();
    expect(() => parseMarketCoverage(day, expected)).toThrow();
    day.expires_at = new Date(Date.parse(day.checked_at) + 30_000).toISOString();
    expect(() => parseMarketCoverage(day, expected)).not.toThrow();
  });
  it('requires coverage on both parent ready transports and null on the stock empty state', async () => {
    const f = publishedFixture();
    const noCoverage = { ...f.barResponse } as Partial<typeof f.barResponse>;
    delete noCoverage.coverage;
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(noCoverage)));
    await expect(
      getPublishedBars(f.instrument.id, 'fixture', f.context.id, '3m'),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    const stock = stockDailyFixture();
    delete (stock as Partial<typeof stock>).coverage;
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(stockDailyResponse(stock)));
    await expect(getStockDaily(stock.instrument_id)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('accounts for wall-clock/transit time conservatively and never renews a received object', () => {
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-10-20T10:00:10Z'));
    vi.spyOn(performance, 'now').mockReturnValue(500);
    const value = stockCoverageFixture(stockDailyFixture(), '2026-10-20T10:00:00Z');
    expect(markMarketCoverageReceived(value, 100)).toBe(50_100);
    vi.mocked(performance.now).mockReturnValue(20_000);
    expect(marketCoverageDeadline(value)).toBe(50_100);
    const future = { ...value, checked_at: '2026-10-20T10:00:11Z' };
    expect(() => markMarketCoverageReceived(future)).toThrow();
    expect(coverageMicros('2026-02-30T00:00:00Z')).toBeNull();
  });
});
