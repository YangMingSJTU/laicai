import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getMarketAnalysisMarkers,
  MarketAnalysisMarkersApiError,
  parseMarketAnalysisMarkers,
  type MarketAnalysisMarkers,
} from './analysis-markers-api';
import { analysisMarkersFixture, analysisMarkersResponse } from './analysis-markers.test-support';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
describe('closed static registration and independent fixed-MA evidence', () => {
  it('keeps two registered versions independent of an insufficient old fixed observation', () => {
    const value = analysisMarkersFixture();
    expect(parseMarketAnalysisMarkers(value)).toEqual(value);
    expect(value.items[0].registered_release_count).toBe(2);
    expect(value.items[0].fixed_ma.state).toBe('recorded');
    expect(value.items[1].fixed_ma.state).toBe('not_applicable');
  });
  it.each(['formal', 'initialization', 'backfill', 'revision'] as const)(
    'accepts original %s bullish and neutral facts',
    (kind) => {
      for (const status of ['bullish', 'neutral'] as const) {
        const value = analysisMarkersFixture(),
          marker = value.items[0].fixed_ma;
        if (marker.state !== 'recorded') throw new Error('FIXTURE_REQUIRED');
        Object.assign(marker.observation, { kind, status, reason_code: null });
        expect(parseMarketAnalysisMarkers(value)).toEqual(value);
      }
    },
  );
  it.each(['backfill', 'revision'] as const)(
    'accepts unavailable original %s without inventing neutral',
    (kind) => {
      const value = analysisMarkersFixture(),
        marker = value.items[0].fixed_ma;
      if (marker.state !== 'recorded') throw new Error('FIXTURE_REQUIRED');
      marker.observation.kind = kind;
      expect(parseMarketAnalysisMarkers(value)).toEqual(value);
    },
  );
  it.each(['not_collected', 'not_permitted'] as const)(
    'accepts explicit %s while preserving registered count',
    (state) => {
      const value = analysisMarkersFixture();
      value.items[0].fixed_ma = { state, observation: null, quality: null };
      expect(parseMarketAnalysisMarkers(value).items[0].registered_release_count).toBe(2);
    },
  );
  it('allows zero and the inclusive batch capacity without counting the fixed MA', () => {
    const value = analysisMarkersFixture();
    value.items[0].registered_release_count = 199;
    value.items[1].registered_release_count = 1;
    expect(parseMarketAnalysisMarkers(value)).toEqual(value);
    value.items[0].registered_release_count = 0;
    value.items[1].registered_release_count = 200;
    expect(parseMarketAnalysisMarkers(value)).toEqual(value);
  });
  it('uses observed Beijing date, not its earlier UTC date', () => {
    const value = analysisMarkersFixture(),
      marker = value.items[0].fixed_ma;
    if (marker.state !== 'recorded') throw new Error('FIXTURE_REQUIRED');
    marker.observation.observed_at = '2026-10-19T16:00:00.000001Z';
    marker.observation.decision_date = '2026-10-20';
    expect(parseMarketAnalysisMarkers(value)).toEqual(value);
  });
  const invalid: [string, (value: MarketAnalysisMarkers) => void][] = [
    ['top extra', (v) => Object.assign(v, { online_count: 2 })],
    ['wrong contract', (v) => Object.assign(v, { contract: 'market-summaries/v1' })],
    ['fixture scope', (v) => Object.assign(v, { scope: 'fixture' })],
    ['false capacity', (v) => Object.assign(v, { capacity: true })],
    ['different capacity', (v) => Object.assign(v, { capacity: 201 })],
    ['missing item', (v) => v.items.pop()],
    ['reordered items', (v) => v.items.reverse()],
    ['duplicate identity', (v) => (v.items[1] = v.items[0])],
    ['item extra', (v) => Object.assign(v.items[0], { price: '1' })],
    ['boolean count', (v) => Object.assign(v.items[0], { registered_release_count: true })],
    ['string count', (v) => Object.assign(v.items[0], { registered_release_count: '2' })],
    ['fraction count', (v) => (v.items[0].registered_release_count = 1.5)],
    ['negative count', (v) => (v.items[0].registered_release_count = -1)],
    ['201 count', (v) => (v.items[0].registered_release_count = 201)],
    [
      'sum over 200',
      (v) => {
        v.items[0].registered_release_count = 200;
        v.items[1].registered_release_count = 1;
      },
    ],
    ['instrument extra', (v) => Object.assign(v.items[0].instrument, { verified: true })],
    ['TEST identity', (v) => Object.assign(v.items[0].instrument, { id: 'TEST:510300' })],
    ['wrong symbol', (v) => (v.items[0].instrument.symbol = '600519')],
    ['wrong venue', (v) => Object.assign(v.items[0].instrument, { venue: 'TEST' })],
    ['wrong asset', (v) => (v.items[0].instrument.asset_type = 'stock')],
    ['wrong currency', (v) => Object.assign(v.items[0].instrument, { currency: 'USD' })],
    ['wrong timezone', (v) => Object.assign(v.items[0].instrument, { timezone: 'UTC' })],
    ['blank name', (v) => (v.items[0].instrument.name = ' ')],
    ['name controls', (v) => (v.items[0].instrument.name = 'ETF\nprivate')],
    ['numeric checked', (v) => Object.assign(v, { checked_at: 123 })],
    ['nonUTC checked', (v) => (v.checked_at = '2026-10-20T20:00:00+08:00')],
    ['invalid checked day', (v) => (v.checked_at = '2026-02-30T00:00:00Z')],
    ['zero TTL', (v) => (v.expires_at = v.checked_at)],
    ['negative TTL', (v) => (v.expires_at = '2026-10-20T11:59:59Z')],
    ['over TTL by microsecond', (v) => (v.expires_at = '2026-10-20T12:01:00.000001Z')],
    ['marker extra', (v) => Object.assign(v.items[0].fixed_ma, { current: true })],
    [
      'ETF not applicable',
      (v) => (v.items[0].fixed_ma = { state: 'not_applicable', observation: null, quality: null }),
    ],
    [
      'stock not collected',
      (v) => (v.items[1].fixed_ma = { state: 'not_collected', observation: null, quality: null }),
    ],
    ['stock recording', (v) => (v.items[1].fixed_ma = structuredClone(v.items[0].fixed_ma))],
    [
      'recorded without observation',
      (v) => Object.assign(v.items[0].fixed_ma, { observation: null }),
    ],
    ['recorded without quality', (v) => Object.assign(v.items[0].fixed_ma, { quality: null })],
    [
      'nonrecorded evidence retained',
      (v) => Object.assign(v.items[0].fixed_ma, { state: 'not_collected' }),
    ],
  ];
  it.each(invalid)('rejects %s', (_name, change) => {
    const value = analysisMarkersFixture();
    change(value);
    expect(() => parseMarketAnalysisMarkers(value)).toThrow(MarketAnalysisMarkersApiError);
  });
  const badObservation: [string, Record<string, unknown>][] = [
    ['extra', { private: true }],
    ['bad id', { id: 'g'.repeat(64) }],
    ['newline hash', { id: 'a'.repeat(64) + '\n' }],
    ['bad snapshot', { snapshot_id: 'bad' }],
    ['bad input', { input_hash: null }],
    ['wrong version', { strategy_version_id: 'strategy:some:v1' }],
    ['wrong kind', { kind: 'live' }],
    ['unavailable formal', { kind: 'formal' }],
    ['unavailable initialization', { kind: 'initialization' }],
    ['wrong status', { status: 'ready' }],
    ['missing reason', { reason_code: null }],
    ['wrong reason', { reason_code: 'SOURCE_NOT_VERIFIED' }],
    ['bullish reason', { status: 'bullish' }],
    ['invalid date', { decision_date: '2026-02-30' }],
    ['future observation', { observed_at: '2026-10-20T12:00:00.000001Z' }],
    ['inferred future decision', { decision_date: '2026-10-21' }],
    ['numeric observation', { observed_at: 123 }],
    ['nonUTC observation', { observed_at: '2026-10-20T18:00:00+08:00' }],
  ];
  it.each(badObservation)('rejects original observation %s', (_name, fields) => {
    const value = analysisMarkersFixture(),
      marker = value.items[0].fixed_ma;
    if (marker.state !== 'recorded') throw new Error('FIXTURE_REQUIRED');
    Object.assign(marker.observation, fields);
    expect(() => parseMarketAnalysisMarkers(value)).toThrow(MarketAnalysisMarkersApiError);
  });
  it.each([
    { status: 'latest_completed', reason_code: 'LATER_COMPLETED_SESSION' },
    { status: 'older_snapshot', reason_code: 'LATEST_COMPLETED_SESSION' },
    { status: 'unavailable', reason_code: 'INSUFFICIENT_SAMPLES' },
    { status: 'older_snapshot', reason_code: 'CALENDAR_COVERAGE_ENDED', sample_count: 10 },
  ])('rejects incompatible/extra quality %j', (quality) => {
    const value = analysisMarkersFixture();
    Object.assign(value.items[0].fixed_ma, { quality });
    expect(() => parseMarketAnalysisMarkers(value)).toThrow(MarketAnalysisMarkersApiError);
  });
});

describe('GET-only analysis marker transport', () => {
  it('reads one no-query endpoint with a preserved public response and bounded monotonic lifetime', async () => {
    const value = analysisMarkersFixture(new Date().toISOString()),
      controller = new AbortController();
    const fetcher = vi.fn(async () => analysisMarkersResponse(value));
    vi.stubGlobal('fetch', fetcher);
    const result = await getMarketAnalysisMarkers(controller.signal);
    expect(result.response).toEqual(value);
    expect(result.freshForMs).toBeGreaterThan(0);
    expect(result.freshForMs).toBeLessThanOrEqual(60_000);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/v1/market-analysis-markers', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
  });
  it.each([403, 404, 422, 503])('does not trust non-200 status %s message', async (status) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        analysisMarkersResponse(
          { detail: { message: 'PRIVATE_UNTRUSTED', code: 'UNKNOWN' } },
          status,
        ),
      ),
    );
    await expect(getMarketAnalysisMarkers()).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status,
      message: 'UNAVAILABLE',
    });
  });
  it('only recognizes the exact static capacity code on 422', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        analysisMarkersResponse(
          {
            detail: {
              code: 'MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED',
              message: 'PRIVATE_UNTRUSTED',
            },
          },
          422,
        ),
      ),
    );
    await expect(getMarketAnalysisMarkers()).rejects.toMatchObject({
      code: 'CAPACITY_EXCEEDED',
      status: 422,
      message: 'CAPACITY_EXCEEDED',
    });
  });
  it.each(['content', 'cache', 'redirect', 'json', 'oversize', 'future'] as const)(
    'rejects bad %s response',
    async (kind) => {
      const value = analysisMarkersFixture(
        new Date(Date.now() + (kind === 'future' ? 60_000 : 0)).toISOString(),
      );
      const response = analysisMarkersResponse(value);
      if (kind === 'content') response.headers.set('content-type', 'text/html');
      if (kind === 'cache') response.headers.delete('cache-control');
      if (kind === 'redirect') Object.defineProperty(response, 'redirected', { value: true });
      vi.stubGlobal(
        'fetch',
        vi.fn(async () =>
          kind === 'json' || kind === 'oversize'
            ? new Response(kind === 'json' ? '{' : ' '.repeat(262_145), {
                headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
              })
            : response,
        ),
      );
      await expect(getMarketAnalysisMarkers()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    },
  );
  it('rejects pre-abort without IO and an ignored late transport after abort', async () => {
    const early = new AbortController(),
      fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    early.abort();
    await expect(getMarketAnalysisMarkers(early.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetcher).not.toHaveBeenCalled();
    const late = new AbortController();
    fetcher.mockImplementation(async () => {
      late.abort();
      return analysisMarkersResponse(analysisMarkersFixture(new Date().toISOString()));
    });
    await expect(getMarketAnalysisMarkers(late.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
