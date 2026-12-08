import { afterEach, describe, expect, it, vi } from 'vitest';
import * as marketApi from './api';
import type { Instrument, PublishedMode } from './api';
import { jsonResponse, TEST_INSTRUMENT, TEST_OVERVIEW } from './api.test-support';
import { markMarketCoverageReceived, marketCoverageDeadline } from './market-coverage-api';
import {
  canCompareInstrument,
  loadPriceComparisonSource,
  publishedComparisonSource,
  stockComparisonSource,
} from './price-comparison-source';
import { createPublishedTestService, publishedFixture } from './published.test-support';
import { STOCK_DAILY_ID } from './stock-daily-api';
import { stockDailyEmpty, stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { etfCoverageFixture, stockCoverageFixture } from './market-coverage.test-support';

const stockInstrument = (): Instrument => ({
  ...TEST_INSTRUMENT,
  id: STOCK_DAILY_ID,
  symbol: '600519',
  name: '独立日线 TEST DTO',
  asset_type: 'stock',
  verification_status: 'unverified',
  capabilities: {
    daily_bars: {
      status: 'available',
      reason_code: 'STOCK_DAILY_DISPLAY_VERIFIED',
      reason: '已有独立日线，只用于隔离单测。',
    },
  },
});
const fixture = () => publishedFixture('TEST:COMPARISON', 'comparison-snapshot');
const requestUrl = (input: unknown) => new URL(String(input), 'http://localhost');

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('price comparison source eligibility', () => {
  it('admits a matching fixture ETF and verified real CNY/Shanghai ETF', () => {
    const test = fixture().instrument;
    expect(canCompareInstrument(test, 'fixture')).toBe(true);
    const real: Instrument = {
      ...test,
      id: 'XSHG:510300',
      venue: 'XSHG',
      symbol: '510300',
      verification_status: 'verified',
    };
    expect(canCompareInstrument(real, 'real')).toBe(true);
    expect(canCompareInstrument(test, 'real')).toBe(false);
    expect(canCompareInstrument(real, 'fixture')).toBe(false);
  });

  it.each([
    { currency: 'USD' },
    { currency: 'HKD' },
    { timezone: 'UTC' },
    { timezone: 'Asia/Hong_Kong' },
    { verification_status: 'unverified' as const },
    { verification_status: 'verified' as const },
    { id: 'XSHG:510300' },
  ])('rejects mismatched fixture identity metadata: %j', (change) => {
    expect(canCompareInstrument({ ...fixture().instrument, ...change }, 'fixture')).toBe(false);
  });

  it.each(['disabled', 'not_connected'] as const)(
    'does not turn ETF %s into read eligibility',
    (status) => {
      const instrument = fixture().instrument;
      instrument.capabilities.daily_bars.status = status;
      expect(canCompareInstrument(instrument, 'fixture')).toBe(false);
    },
  );

  it('admits only the exact existing saved-stock display gates', () => {
    const instrument = stockInstrument();
    expect(instrument.verification_status).toBe('unverified');
    expect(canCompareInstrument(instrument, 'real')).toBe(true);
    expect(canCompareInstrument({ ...instrument, verification_status: 'verified' }, 'real')).toBe(
      true,
    );
    instrument.capabilities.daily_bars = {
      status: 'disabled',
      reason_code: 'STOCK_DAILY_BARS_NOT_APPROVED',
      reason: '研究未批准不抹去独立展示读取。',
    };
    expect(canCompareInstrument(instrument, 'real')).toBe(true);
    expect(canCompareInstrument(instrument, 'fixture')).toBe(false);
  });

  it.each<Partial<Instrument>>([
    { id: 'XSHG:600000', symbol: '600000' },
    { id: 'XSHE:600519', venue: 'XSHE' },
    { id: 'TEST:600519', venue: 'TEST', verification_status: 'fixture' as const },
    { currency: 'USD' },
    { timezone: 'UTC' },
    { verification_status: 'fixture' as const },
    { capabilities: {} },
    {
      capabilities: {
        daily_bars: { status: 'available' as const, reason_code: 'UNREVIEWED', reason: 'test' },
      },
    },
    {
      capabilities: {
        daily_bars: {
          status: 'not_connected' as const,
          reason_code: 'STOCK_DAILY_BARS_NOT_APPROVED',
          reason: 'test',
        },
      },
    },
  ])('never broadens stock display support: %j', (change) => {
    expect(canCompareInstrument({ ...stockInstrument(), ...change }, 'real')).toBe(false);
  });
});

describe('admitted main-source adapters', () => {
  it('updates ETF read context and coverage without changing the same-snapshot drawing identity', () => {
    const f = fixture();
    if (!f.overview.provenance) throw new Error('ETF_PROVENANCE_REQUIRED');
    const original = publishedComparisonSource(f.overview, f.barResponse)!;
    const context = {
      ...f.context,
      id: 'newly-verified-opaque-context',
      quote_cutoff: f.context.quote_cutoff.replace('07:30:00', '07:31:00'),
    };
    const overview = {
      ...f.overview,
      view_context: context,
      provenance: { ...f.overview.provenance, calendar_as_of: context.quote_cutoff },
    };
    const bars = { ...f.barResponse, view_context: context };
    bars.coverage = etfCoverageFixture(bars, overview.provenance, context.quote_cutoff);
    const next = publishedComparisonSource(overview, bars)!;
    expect(next.identity).toBe(original.identity);
    expect(next.bars).toEqual(original.bars);
    expect(next.coverage).toBe(bars.coverage);
    expect(next.coverage).not.toBe(original.coverage);
    expect(next.references.map((item) => item.value)).toEqual([
      context.snapshot_id,
      context.id,
      context.quote_cutoff,
    ]);
    expect(next.coverage.checked_at).not.toBe(original.coverage.checked_at);
    expect(publishedComparisonSource(f.overview, bars)).toBeUndefined();
    expect(publishedComparisonSource(overview, f.barResponse)).toBeUndefined();
    const replacement = publishedFixture(f.instrument.id, 'different-snapshot');
    expect(
      publishedComparisonSource(replacement.overview, replacement.barResponse)?.identity,
    ).not.toBe(original.identity);
  });

  it('updates an independent stock receipt and coverage without changing its saved-fact identity', () => {
    const ready = stockDailyFixture();
    const original = stockComparisonSource(stockInstrument(), ready)!;
    const next = structuredClone(ready);
    Object.assign(next.receipt, {
      id: 'd'.repeat(64),
      ordinal: 2,
      started_at: '2026-10-20T11:00:00Z',
      completed_at: '2026-10-20T11:00:05Z',
      recorded_at: '2026-10-20T11:00:06Z',
    });
    next.coverage = stockCoverageFixture(next);
    const refreshed = stockComparisonSource(stockInstrument(), next)!;
    expect(refreshed.identity).toBe(original.identity);
    expect(refreshed.bars).toEqual(original.bars);
    expect(refreshed.coverage).toBe(next.coverage);
    expect(refreshed.coverage).not.toBe(original.coverage);
    expect(refreshed.references.map((item) => item.value)).toEqual([
      next.snapshot.id,
      next.receipt.id,
      next.receipt.completed_at,
    ]);
    expect(refreshed.coverage.anchor).toMatchObject({
      receipt_id: next.receipt.id,
      receipt_ordinal: 2,
      snapshot_id: ready.snapshot.id,
    });
    const changed = structuredClone(next);
    changed.snapshot.id = 'e'.repeat(64);
    changed.receipt.snapshot_id = changed.snapshot.id;
    changed.coverage = stockCoverageFixture(changed);
    expect(stockComparisonSource(stockInstrument(), changed)?.identity).not.toBe(original.identity);
  });

  it('retains the exact ETF coverage object and its received deadline', () => {
    const f = fixture();
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse(f.barResponse.coverage.checked_at));
    const clock = vi.spyOn(performance, 'now').mockReturnValue(100);
    const deadline = markMarketCoverageReceived(f.barResponse.coverage, 100);
    clock.mockReturnValue(999);
    const source = publishedComparisonSource(f.overview, f.barResponse);
    expect(source?.coverage).toBe(f.barResponse.coverage);
    expect(marketCoverageDeadline(source!.coverage)).toBe(deadline);
    expect(source?.instrument).toBe(f.overview.instrument);
    expect(source?.bars).toEqual(
      f.barResponse.items.map((bar) => ({ date: bar.trading_date, close: Number(bar.close) })),
    );
    expect(source?.identity).toContain(f.context.snapshot_id);
    expect(source?.references.map((item) => item.value)).toEqual([
      f.context.snapshot_id,
      f.context.id,
      f.context.quote_cutoff,
    ]);
  });

  it.each(['id', 'instrument_id', 'snapshot_id', 'quote_cutoff', 'strategy_result_id'] as const)(
    'requires the full ETF coverage context, including %s',
    (field) => {
      const f = fixture();
      if (f.barResponse.coverage.anchor.kind !== 'etf') throw new Error('ETF_FIXTURE_REQUIRED');
      f.barResponse.coverage.anchor.view_context[field] = 'foreign-value';
      expect(publishedComparisonSource(f.overview, f.barResponse)).toBeUndefined();
    },
  );

  it.each(['sealed_hash', 'covered_start', 'covered_end', 'as_of', 'timezone'] as const)(
    'does not borrow another calendar provenance field: %s',
    (field) => {
      const f = fixture();
      f.barResponse.coverage.calendar[field] = 'foreign-value';
      expect(publishedComparisonSource(f.overview, f.barResponse)).toBeUndefined();
    },
  );

  it('rejects a different instrument, scope or empty ETF response', () => {
    const f = fixture();
    expect(
      publishedComparisonSource(f.overview, { ...f.barResponse, instrument_id: 'TEST:OTHER' }),
    ).toBeUndefined();
    expect(
      publishedComparisonSource(f.overview, { ...f.barResponse, data_mode: 'real' }),
    ).toBeUndefined();
    expect(publishedComparisonSource(f.overview, { ...f.barResponse, items: [] })).toBeUndefined();
    expect(
      publishedComparisonSource({ ...f.overview, instrument: stockInstrument() }, f.barResponse),
    ).toBeUndefined();
  });

  it('projects only selected admitted stock rows without replacing its coverage or deadline', () => {
    const ready = stockDailyFixture();
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse(ready.coverage.checked_at));
    const deadline = markMarketCoverageReceived(ready.coverage, 42);
    const selected = ready.snapshot.fact.rows.slice(1);
    const before = JSON.stringify(ready);
    const source = stockComparisonSource(stockInstrument(), ready, selected);
    expect(source?.coverage).toBe(ready.coverage);
    expect(marketCoverageDeadline(source!.coverage)).toBe(deadline);
    expect(source?.bars).toEqual(
      selected.map((row) => ({ date: row.date, close: Number(row.close) })),
    );
    expect(source?.references.map((item) => item.value)).toEqual([
      ready.snapshot.id,
      ready.receipt.id,
      ready.receipt.completed_at,
    ]);
    expect(JSON.stringify(ready)).toBe(before);
    expect(stockComparisonSource(stockInstrument(), ready, [])).toBeUndefined();
    expect(
      stockComparisonSource(stockInstrument(), {
        ...ready,
        instrument_id: 'XSHG:600000',
      } as unknown as typeof ready),
    ).toBeUndefined();
  });
});

describe('existing GET loader and real public parsers', () => {
  it('reads the selected ETF own latest overview then all bars with its own context', async () => {
    const f = fixture();
    const main = publishedFixture('TEST:MAIN', 'unrelated-main');
    const service = createPublishedTestService([f, main]);
    const options: RequestInit[] = [];
    const fetcher = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      options.push(init);
      return service.fetch(input);
    });
    const barsReader = vi.spyOn(marketApi, 'getPublishedBars');
    vi.stubGlobal('fetch', fetcher);
    const controller = new AbortController();
    const source = await loadPriceComparisonSource(f.instrument, 'fixture', controller.signal);
    const admitted = await barsReader.mock.results[0].value;
    expect(source.coverage).toBe(admitted.coverage);
    expect(marketCoverageDeadline(source.coverage)).toBe(marketCoverageDeadline(admitted.coverage));
    expect(source.bars).toHaveLength(44);
    expect(source.mode).toBe('fixture');
    expect(service.calls.map((url) => decodeURIComponent(url.pathname))).toEqual([
      `/api/v1/instruments/${f.instrument.id}/overview`,
      `/api/v1/instruments/${f.instrument.id}/bars`,
    ]);
    expect(service.calls[1].searchParams.get('interval')).toBe('all');
    expect(service.calls[1].searchParams.get('view_context')).toBe(f.context.id);
    expect(service.calls[1].searchParams.get('view_context')).not.toBe(main.context.id);
    for (const init of options) {
      expect(init.method ?? 'GET').toBe('GET');
      expect(init.signal).toBe(controller.signal);
    }
  });

  it('reads the exact independent stock DTO through its original parser without an ETF read', async () => {
    const ready = stockDailyFixture();
    const fetcher = vi.fn().mockResolvedValue(stockDailyResponse(ready));
    vi.stubGlobal('fetch', fetcher);
    const source = await loadPriceComparisonSource(stockInstrument(), 'real');
    expect(source.bars).toEqual(
      ready.snapshot.fact.rows.map((row) => ({ date: row.date, close: Number(row.close) })),
    );
    expect(source.coverage).toEqual(ready.coverage);
    expect(source.mode).toBe('real');
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(decodeURIComponent(requestUrl(fetcher.mock.calls[0][0]).pathname)).toBe(
      `/api/v1/instruments/${STOCK_DAILY_ID}/stock-daily`,
    );
    expect(fetcher.mock.calls[0][1]).toMatchObject({
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
    });
  });

  it.each([
    { instrument: { ...fixture().instrument, currency: 'USD' }, mode: 'fixture' as PublishedMode },
    { instrument: { ...fixture().instrument, timezone: 'UTC' }, mode: 'fixture' as PublishedMode },
    { instrument: fixture().instrument, mode: 'real' as PublishedMode },
    { instrument: stockInstrument(), mode: 'fixture' as PublishedMode },
    { instrument: { ...stockInstrument(), id: 'XSHG:600000' }, mode: 'real' as PublishedMode },
  ])('rejects ineligible selection before any fetch: %j', async ({ instrument, mode }) => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(loadPriceComparisonSource(instrument, mode)).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status: 403,
    });
    expect(fetcher).not.toHaveBeenCalled();
  });

  it.each(['unavailable', 'foreign-id', 'wrong-scope', 'currency', 'timezone', '403', 'non-json'])(
    'does not read ETF bars after an unusable overview: %s',
    async (fault) => {
      const f = fixture();
      const overview = structuredClone(f.overview);
      if (fault === 'foreign-id') overview.instrument.id = 'TEST:FOREIGN';
      if (fault === 'wrong-scope') overview.data_mode = 'real';
      if (fault === 'currency') overview.instrument.currency = 'USD';
      if (fault === 'timezone') overview.instrument.timezone = 'UTC';
      const body =
        fault === 'unavailable'
          ? {
              ...TEST_OVERVIEW,
              instrument: f.instrument,
              view_context: { id: 'unavailable-context', instrument_id: f.instrument.id },
            }
          : overview;
      const response =
        fault === '403'
          ? jsonResponse({ detail: { code: 'WITHDRAWN' } }, 403)
          : fault === 'non-json'
            ? new Response('<html>unavailable</html>', { headers: { 'Content-Type': 'text/html' } })
            : jsonResponse(body);
      const fetcher = vi.fn().mockResolvedValue(response);
      vi.stubGlobal('fetch', fetcher);
      await expect(loadPriceComparisonSource(f.instrument, 'fixture')).rejects.toBeInstanceOf(
        Error,
      );
      expect(fetcher).toHaveBeenCalledTimes(1);
    },
  );

  it.each(['not-collected', '403', 'non-json', 'foreign-snapshot', 'currency'])(
    'does not fall back after an unusable independent stock response: %s',
    async (fault) => {
      const ready = stockDailyFixture();
      if (fault === 'foreign-snapshot') ready.receipt.snapshot_id = 'e'.repeat(64);
      if (fault === 'currency') ready.snapshot.fact.currency = 'USD' as 'CNY';
      const response =
        fault === 'not-collected'
          ? stockDailyResponse(stockDailyEmpty())
          : fault === '403'
            ? stockDailyResponse({ detail: { code: 'WITHDRAWN' } }, 403)
            : fault === 'non-json'
              ? new Response('<html>unavailable</html>', {
                  headers: { 'Content-Type': 'text/html' },
                })
              : stockDailyResponse(ready);
      const fetcher = vi.fn().mockResolvedValue(response);
      vi.stubGlobal('fetch', fetcher);
      await expect(loadPriceComparisonSource(stockInstrument(), 'real')).rejects.toBeInstanceOf(
        Error,
      );
      expect(fetcher).toHaveBeenCalledTimes(1);
    },
  );

  it('rejects a bad latest ETF context instead of reviving a previously successful snapshot', async () => {
    const f = fixture();
    const fresh = publishedFixture(f.instrument.id, 'new-latest-snapshot');
    const bad = structuredClone(fresh.barResponse);
    if (bad.coverage.anchor.kind !== 'etf') throw new Error('ETF_FIXTURE_REQUIRED');
    bad.coverage.anchor.view_context.snapshot_id = f.context.snapshot_id;
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(f.overview))
      .mockResolvedValueOnce(jsonResponse(f.barResponse))
      .mockResolvedValueOnce(jsonResponse(fresh.overview))
      .mockResolvedValueOnce(jsonResponse(bad));
    vi.stubGlobal('fetch', fetcher);
    expect((await loadPriceComparisonSource(f.instrument, 'fixture')).identity).toContain(
      f.context.snapshot_id,
    );
    await expect(loadPriceComparisonSource(f.instrument, 'fixture')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    expect(fetcher).toHaveBeenCalledTimes(4);
    expect(requestUrl(fetcher.mock.calls[3][0]).searchParams.get('view_context')).toBe(
      fresh.context.id,
    );
  });

  it('revalidates full ETF provenance after parsing bars, not only the opaque context id', async () => {
    const f = fixture();
    const bad = structuredClone(f.barResponse);
    bad.coverage.calendar.sealed_hash = 'e'.repeat(64);
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(f.overview))
      .mockResolvedValueOnce(jsonResponse(bad));
    vi.stubGlobal('fetch', fetcher);
    await expect(loadPriceComparisonSource(f.instrument, 'fixture')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('does not begin a read for an already aborted selection', async () => {
    const controller = new AbortController();
    controller.abort();
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(
      loadPriceComparisonSource(fixture().instrument, 'fixture', controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('does not issue bars after abort during an overview response that ignores cancellation', async () => {
    const f = fixture();
    const controller = new AbortController();
    const fetcher = vi.fn().mockImplementation(async () => {
      controller.abort();
      return jsonResponse(f.overview);
    });
    vi.stubGlobal('fetch', fetcher);
    await expect(
      loadPriceComparisonSource(f.instrument, 'fixture', controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('does not return admitted data after abort during the bars response', async () => {
    const f = fixture();
    const controller = new AbortController();
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(f.overview))
      .mockImplementationOnce(async () => {
        controller.abort();
        return jsonResponse(f.barResponse);
      });
    vi.stubGlobal('fetch', fetcher);
    await expect(
      loadPriceComparisonSource(f.instrument, 'fixture', controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});
