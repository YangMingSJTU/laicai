import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getMarketSummaries,
  MarketSummariesApiError,
  parseMarketSummaries,
  summaryMicros,
  type MarketSummaries,
} from './market-summaries-api';
import { marketSummaryChange } from './market-summaries-format';
import { marketSummariesFixture, marketSummariesResponse } from './market-summaries.test-support';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
describe('closed market summaries batch', () => {
  it('accepts independent facts and basis dates without inventing a stock previous date', () => {
    const value = marketSummariesFixture();
    expect(parseMarketSummaries(value)).toEqual(value);
    expect(value.items[0].quote!.comparison!.reference_date).toBe('2026-10-19');
    expect(value.items[1].quote!.comparison!.reference_date).toBeNull();
  });
  it.each(['not_collected', 'not_permitted'] as const)(
    'accepts explicit null %s, never zero',
    (state) => {
      const value = marketSummariesFixture(),
        item = value.items[0];
      item.availability = state;
      item.reason_code =
        state === 'not_collected' ? 'MARKET_SUMMARY_NOT_COLLECTED' : 'MARKET_SUMMARY_NOT_PERMITTED';
      item.quote = null;
      item.quality = {
        status: 'unavailable',
        reason_code: state === 'not_collected' ? 'NOT_COLLECTED' : 'NOT_PERMITTED',
      };
      expect(parseMarketSummaries(value).items[0].quote).toBeNull();
    },
  );
  it('accepts one ETF bar without comparison and unavailable future calendar quality', () => {
    const value = marketSummariesFixture(),
      quote = value.items[0].quote!;
    quote.comparison = null;
    if (quote.anchors.kind === 'etf_snapshot') quote.anchors.previous_bar_id = null;
    value.items[0].quality = { status: 'older_snapshot', reason_code: 'CALENDAR_COVERAGE_ENDED' };
    expect(parseMarketSummaries(value)).toEqual(value);
  });
  it('preserves microseconds and allows exact 60-second but not zero TTL', () => {
    expect(summaryMicros('2026-10-20T12:00:00.000001Z')).toBe(1792497600000001n);
    const value = marketSummariesFixture('2026-10-20T12:00:00.000001Z');
    value.expires_at = '2026-10-20T12:01:00.000001+00:00';
    expect(parseMarketSummaries(value)).toEqual(value);
    value.expires_at = value.checked_at;
    expect(() => parseMarketSummaries(value)).toThrow(MarketSummariesApiError);
  });
  it.each([
    ['tiny up', '1.0000000001', '1'],
    ['tiny down', '0.9999999999', '1'],
    ['flat', '1', '1'],
    ['extreme', '999999999999999999.9999999999', '0.0000000001'],
  ])('recomputes %s arithmetic exactly', (_name, price, reference) => {
    const value = marketSummariesFixture(),
      quote = value.items[1].quote!;
    quote.price = price;
    Object.assign(quote.comparison!, {
      reference_price: reference,
      ...marketSummaryChange(price, reference),
    });
    expect(parseMarketSummaries(value)).toEqual(value);
  });
  const bad: [string, (value: MarketSummaries) => void][] = [
    ['top extra', (v) => Object.assign(v, { latest: true })],
    ['wrong contract', (v) => Object.assign(v, { contract: 'overview/v1' })],
    ['missing stock', (v) => v.items.pop()],
    ['duplicate', (v) => (v.items[1] = v.items[0])],
    ['reorder', (v) => v.items.reverse()],
    ['numeric clock', (v) => Object.assign(v, { checked_at: 123 })],
    ['invalid day clock', (v) => (v.checked_at = '2026-02-30T00:00:00Z')],
    ['nonUTC clock', (v) => (v.checked_at = '2026-10-20T20:00:00+08:00')],
    ['TTL over', (v) => (v.expires_at = '2026-10-20T12:01:00.000001Z')],
    ['TTL inverted', (v) => (v.expires_at = '2026-10-20T11:59:59Z')],
    ['item extra', (v) => Object.assign(v.items[0], { private: 'hidden' })],
    ['wrong identity', (v) => (v.items[0].instrument.symbol = '600519')],
    ['wrong currency', (v) => Object.assign(v.items[0].instrument, { currency: 'USD' })],
    ['wrong timezone', (v) => Object.assign(v.items[0].instrument, { timezone: 'UTC' })],
    ['wrong asset', (v) => (v.items[0].instrument.asset_type = 'stock')],
    ['name control', (v) => (v.items[0].instrument.name = 'ETF\nINJECTED')],
    ['availability conflict', (v) => (v.items[0].availability = 'not_collected')],
    ['ready reason', (v) => (v.items[0].reason_code = 'MARKET_SUMMARY_NOT_COLLECTED')],
    ['quality mismatch', (v) => (v.items[0].quality.reason_code = 'NOT_COLLECTED')],
    ['quality extra', (v) => Object.assign(v.items[0].quality, { realtime: true })],
    ['quote extra', (v) => Object.assign(v.items[0].quote!, { currency: 'CNY' })],
    ['number price', (v) => Object.assign(v.items[0].quote!, { price: 4.26 })],
    ['zero price', (v) => (v.items[0].quote!.price = '0')],
    ['padded price', (v) => (v.items[0].quote!.price = '4.260')],
    ['newline price', (v) => (v.items[0].quote!.price = '4.26\n')],
    ['wrong basis', (v) => Object.assign(v.items[0].quote!, { price_basis: 'adjusted' })],
    ['wrong unit', (v) => (v.items[0].quote!.unit = 'share')],
    ['future date', (v) => (v.items[0].quote!.trading_date = '2026-10-21')],
    ['invalid date', (v) => (v.items[0].quote!.trading_date = '2026-02-30')],
    ['future receipt', (v) => (v.items[0].quote!.received_at = '2026-10-20T12:00:00.000001Z')],
    [
      'date after received day',
      (v) => {
        v.items[0].quote!.received_at = '2026-10-19T10:00:00Z';
        v.items[0].quote!.completed_at = '2026-10-19T07:00:00Z';
      },
    ],
    [
      'completed after receipt',
      (v) => (v.items[0].quote!.completed_at = '2026-10-20T10:00:00.000001Z'),
    ],
    [
      'published after receipt',
      (v) => (v.items[0].quote!.source_published_at = '2026-10-20T10:00:00.000001Z'),
    ],
    [
      'published before completion',
      (v) => (v.items[0].quote!.source_published_at = '2026-10-20T06:59:59Z'),
    ],
    ['ETF invented registration', (v) => (v.items[0].quote!.recorded_at = '2026-10-20T10:00:00Z')],
    ['ETF invented trading state', (v) => (v.items[0].quote!.trade_status = 'trading')],
    ['stock invented completed', (v) => (v.items[1].quote!.completed_at = '2026-10-20T07:00:00Z')],
    [
      'stock invented published',
      (v) => (v.items[1].quote!.source_published_at = '2026-10-20T07:00:00Z'),
    ],
    ['stock receipt inverted', (v) => (v.items[1].quote!.recorded_at = '2026-10-20T09:30:59Z')],
    [
      'stock future registration',
      (v) => (v.items[1].quote!.recorded_at = '2026-10-20T12:00:00.000001Z'),
    ],
    ['stock no comparison', (v) => (v.items[1].quote!.comparison = null)],
    ['stock inferred date', (v) => (v.items[1].quote!.comparison!.reference_date = '2026-10-18')],
    ['ETF same date', (v) => (v.items[0].quote!.comparison!.reference_date = '2026-10-20')],
    ['wrong comparison basis', (v) => (v.items[0].quote!.comparison!.basis = 'source_preclose')],
    ['wrong exact delta', (v) => (v.items[0].quote!.comparison!.change = '0.010')],
    ['wrong direction', (v) => (v.items[0].quote!.comparison!.direction = 'flat')],
    ['wrong ratio', (v) => (v.items[0].quote!.comparison!.change_percent = '0.23')],
    ['plus sign', (v) => (v.items[0].quote!.comparison!.change = '+0.01')],
    ['negative zero', (v) => (v.items[0].quote!.comparison!.change_percent = '-0.00')],
    ['anchors extra', (v) => Object.assign(v.items[0].quote!.anchors, { source: 'unknown' })],
    ['anchor malformed', (v) => (v.items[0].quote!.anchors.snapshot_id = 'x'.repeat(64))],
    ['anchor newline', (v) => (v.items[0].quote!.anchors.snapshot_id = 'a'.repeat(64) + '\n')],
    [
      'ETF no previous anchor',
      (v) => Object.assign(v.items[0].quote!.anchors, { previous_bar_id: null }),
    ],
    [
      'ETF repeated bar',
      (v) => Object.assign(v.items[0].quote!.anchors, { previous_bar_id: 'c'.repeat(64) }),
    ],
    [
      'stock false ordinal',
      (v) => Object.assign(v.items[1].quote!.anchors, { receipt_ordinal: true }),
    ],
    ['stock zero ordinal', (v) => Object.assign(v.items[1].quote!.anchors, { receipt_ordinal: 0 })],
  ];
  it.each(bad)('rejects %s', (_name, change) => {
    const value = marketSummariesFixture();
    change(value);
    expect(() => parseMarketSummaries(value)).toThrow(MarketSummariesApiError);
  });
});

describe('GET-only local summaries transport', () => {
  it('uses one exact endpoint and a caller-owned AbortSignal', async () => {
    const value = marketSummariesFixture(new Date().toISOString()),
      fetcher = vi.fn(async () => marketSummariesResponse(value)),
      controller = new AbortController();
    vi.stubGlobal('fetch', fetcher);
    const result = await getMarketSummaries(controller.signal);
    expect(result.response).toEqual(value);
    expect(result.expiresAtMonotonic).toBeGreaterThan(performance.now());
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/v1/market-summaries', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
  });
  it.each([403, 404, 422, 503])(
    'keeps static status %s without trusting error text',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => marketSummariesResponse({ private: 'UNTRUSTED' }, status)),
      );
      await expect(getMarketSummaries()).rejects.toMatchObject({
        code: 'UNAVAILABLE',
        status,
        message: 'UNAVAILABLE',
      });
    },
  );
  it.each(['cache', 'content', 'redirect', 'json', 'oversize', 'future'] as const)(
    'rejects bad %s response',
    async (kind) => {
      const value = marketSummariesFixture(
        new Date(Date.now() + (kind === 'future' ? 60_000 : 0)).toISOString(),
      );
      const response =
        kind === 'json'
          ? new Response('{', {
              headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
            })
          : kind === 'oversize'
            ? new Response(' '.repeat(262_145), {
                headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
              })
            : marketSummariesResponse(value);
      if (kind === 'cache') response.headers.delete('cache-control');
      if (kind === 'content') response.headers.set('content-type', 'text/html');
      if (kind === 'redirect') Object.defineProperty(response, 'redirected', { value: true });
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => response),
      );
      await expect(getMarketSummaries()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );
  it('rejects cancellation before IO and after a transport ignores abort', async () => {
    const controller = new AbortController(),
      fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    controller.abort();
    await expect(getMarketSummaries(controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetcher).not.toHaveBeenCalled();
    const late = new AbortController();
    fetcher.mockImplementation(async () => {
      late.abort();
      return marketSummariesResponse(marketSummariesFixture(new Date().toISOString()));
    });
    await expect(getMarketSummaries(late.signal)).rejects.toMatchObject({ name: 'AbortError' });
  });
});
