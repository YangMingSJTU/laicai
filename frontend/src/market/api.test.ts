import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  apiErrorMessage,
  getCollectionStatus,
  getInstruments,
  getMarketCategories,
  getOverview,
  getSection,
  getWatchlist,
  MarketApiError,
  updateWatchlist,
} from './api';
import {
  jsonResponse,
  categoryFixture,
  createTestService,
  TEST_INSTRUMENT,
  TEST_COLLECTION_STATUS,
  TEST_OVERVIEW,
  TEST_SECTION,
  TEST_WATCH_ITEM,
} from './api.test-support';
import { publishedFixture } from './published.test-support';
import { STOCK_TEST_INSTRUMENT, stockEmptyOverview } from './stock-profile.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => vi.stubGlobal('fetch', originalFetch));

describe('real market API boundary', () => {
  it.each([
    ['missing', undefined],
    ['object', {}],
    ['array', []],
    ['boolean', false],
    [
      'non-null projection',
      { contract: 'market-session-projection/v1', missing_completed_dates: [] },
    ],
  ])(
    'rejects unavailable bars without an explicit own null session projection: %s',
    async (_label, session_projection) => {
      const value: Record<string, unknown> = { ...TEST_SECTION, session_projection };
      if (session_projection === undefined) delete value.session_projection;
      const fetcher = vi.fn().mockResolvedValue(jsonResponse(value));
      vi.stubGlobal('fetch', fetcher);
      await expect(getSection(TEST_INSTRUMENT.id, 'bars', 'empty-context')).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
      expect(fetcher).toHaveBeenCalledTimes(1);
    },
  );
  it('rejects inherited null and own undefined rather than treating them as explicit null', async () => {
    const inherited: unknown = Object.assign(
      Object.create({ session_projection: null }),
      TEST_SECTION,
    );
    for (const body of [inherited, { ...TEST_SECTION, session_projection: undefined }]) {
      const response = jsonResponse(null);
      response.json = async () => body;
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
      await expect(getSection(TEST_INSTRUMENT.id, 'bars', 'empty-context')).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });
  it('accepts explicit null only on unavailable bars without changing other section contracts', async () => {
    const bars = { ...TEST_SECTION, session_projection: null };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bars)));
    expect(await getSection(TEST_INSTRUMENT.id, 'bars', 'empty-context')).toEqual(bars);
    for (const section of ['profile', 'observations', 'distributions'] as const) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(TEST_SECTION)));
      expect(await getSection(TEST_INSTRUMENT.id, section, 'empty-context')).toEqual(TEST_SECTION);
    }
  });
  it('keeps the shared unavailable fixture unchanged while the test service adds bars-only null', async () => {
    vi.stubGlobal('fetch', createTestService().fetch);
    expect(await getSection(TEST_INSTRUMENT.id, 'bars', 'empty-context')).toEqual({
      ...TEST_SECTION,
      session_projection: null,
    });
    expect(await getSection(TEST_INSTRUMENT.id, 'profile', undefined)).toEqual(TEST_SECTION);
    expect(Object.hasOwn(TEST_SECTION, 'session_projection')).toBe(false);
  });
  it('accepts a stock in the catalog, watchlist and empty overview without admitting published ETF quotes', async () => {
    for (const [body, read] of [
      [
        { items: [STOCK_TEST_INSTRUMENT], catalog_source: 'registered_catalog' },
        () => getInstruments(),
      ],
      [
        {
          items: [{ instrument: STOCK_TEST_INSTRUMENT, added_at: '2026-10-20T07:00:00Z' }],
          total: 1,
        },
        () => getWatchlist(),
      ],
      [stockEmptyOverview(), () => getOverview(STOCK_TEST_INSTRUMENT.id)],
    ] as const) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      expect(await read()).toEqual(body);
    }
    const fixture = publishedFixture(STOCK_TEST_INSTRUMENT.id);
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          ...fixture.overview,
          data_mode: 'real',
          instrument: { ...STOCK_TEST_INSTRUMENT, verification_status: 'verified' },
        }),
      ),
    );
    await expect(getOverview(STOCK_TEST_INSTRUMENT.id)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('accepts configured extra categories and shared membership without duplicating identity', async () => {
    const value = categoryFixture([TEST_INSTRUMENT.id]);
    value.items[3].instrument_ids = [TEST_INSTRUMENT.id];
    value.items.push({
      id: 'quote-only',
      label: '仅行情',
      description: '配置扩展。',
      instrument_ids: [TEST_INSTRUMENT.id],
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
    expect(await getMarketCategories()).toEqual(value);
  });
  it.each([
    { id: ['metals'] },
    { label: ' ' },
    { description: null },
    { instrument_ids: 'XSHG:510300' },
    { instrument_ids: ['510300'] },
    { instrument_ids: [TEST_INSTRUMENT.id, TEST_INSTRUMENT.id] },
    { instrument_ids: [{}] },
  ])('rejects malformed category metadata or membership %j', async (invalid) => {
    const value = categoryFixture([TEST_INSTRUMENT.id]);
    Object.assign(value.items[3], invalid);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(value)));
    await expect(getMarketCategories()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('rejects duplicate categories and missing core categories', async () => {
    const value = categoryFixture([TEST_INSTRUMENT.id]);
    for (const items of [[...value.items, value.items[0]], value.items.slice(0, 3)]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ items })));
      await expect(getMarketCategories()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    }
  });
  it.each(['unverified', 'verified'] as const)(
    'accepts a registered catalog without inventing a different verification state: %s',
    async (verification_status) => {
      const instrument = { ...TEST_INSTRUMENT, verification_status };
      vi.stubGlobal(
        'fetch',
        vi
          .fn()
          .mockResolvedValue(
            jsonResponse({ items: [instrument], catalog_source: 'registered_catalog' }),
          ),
      );
      expect((await getInstruments()).items[0].verification_status).toBe(verification_status);
    },
  );
  it('requires verified identity for a real overview even when the catalog is registered', async () => {
    const fixture = publishedFixture(TEST_INSTRUMENT.id);
    for (const verification_status of ['unverified', 'fixture'] as const) {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(
          jsonResponse({
            ...fixture.overview,
            data_mode: 'real',
            instrument: { ...fixture.instrument, verification_status },
          }),
        ),
      );
      await expect(getOverview(TEST_INSTRUMENT.id)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          ...fixture.overview,
          data_mode: 'real',
          instrument: { ...fixture.instrument, verification_status: 'verified' },
        }),
      ),
    );
    expect((await getOverview(TEST_INSTRUMENT.id)).data_mode).toBe('real');
  });
  it.each(['unknown', 'late', 'online'] as const)(
    'accepts independent collection configuration and worker state: %s',
    async (worker_status) => {
      const status = {
        ...TEST_COLLECTION_STATUS,
        status: 'configured',
        reason_code: null,
        metadata_as_of: '2026-10-11T08:00:00Z',
        worker_status,
        worker_last_scan: worker_status === 'unknown' ? null : '2026-10-11T08:01:00Z',
      };
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(status)));
      expect(await getCollectionStatus()).toEqual(status);
    },
  );
  it.each([
    { worker_status: 'running' },
    { worker_status: 'online', worker_last_scan: null },
    { worker_last_scan: 'invalid' },
    { metadata_as_of: '2026-10-11 10:00' },
    { worker_reason: { detail: 'raw error' } },
    { worker_status: undefined },
  ])('rejects invalid collection diagnostics %j', async (invalid) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ ...TEST_COLLECTION_STATUS, ...invalid })),
    );
    await expect(getCollectionStatus()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('encodes canonical IDs and uses idempotent PUT / DELETE without a fake body', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(TEST_WATCH_ITEM))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetch);
    await updateWatchlist(TEST_INSTRUMENT.id, true);
    await updateWatchlist(TEST_INSTRUMENT.id, false);
    expect(fetch).toHaveBeenNthCalledWith(
      1,
      '/api/v1/watchlist/XSHG%3A510300',
      expect.objectContaining({ method: 'PUT' }),
    );
    expect(fetch).toHaveBeenNthCalledWith(
      2,
      '/api/v1/watchlist/XSHG%3A510300',
      expect.objectContaining({ method: 'DELETE' }),
    );
    expect(fetch.mock.calls[0][1]).not.toHaveProperty('body');
  });
  it('bounds and encodes queries, preserving the query cancellation signal', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(
        jsonResponse({ items: [TEST_INSTRUMENT], catalog_source: 'configured_candidate' }),
      );
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    await getInstruments('a'.repeat(100), controller.signal);
    expect(fetch).toHaveBeenCalledWith(
      `/api/v1/instruments?q=${'a'.repeat(80)}`,
      expect.objectContaining({ signal: controller.signal }),
    );
  });
  it('rejects sample quotes, foreign instrument responses, and unsupported future schemas', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ ...TEST_OVERVIEW, quote: { close: 42.6 } }))
      .mockResolvedValueOnce(jsonResponse({ ...TEST_SECTION, instrument_id: 'XSHG:OTHER' }));
    vi.stubGlobal('fetch', fetch);
    await expect(getOverview(TEST_INSTRUMENT.id)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    await expect(getSection(TEST_INSTRUMENT.id, 'profile', undefined)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('rejects inconsistent watchlist counts and malformed canonical IDs', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ items: [TEST_WATCH_ITEM], total: 0 }))
      .mockResolvedValueOnce(
        jsonResponse({
          items: [{ ...TEST_INSTRUMENT, id: '510300' }],
          catalog_source: 'configured_candidate',
        }),
      );
    vi.stubGlobal('fetch', fetch);
    await expect(getWatchlist()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    await expect(getInstruments()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
  it('does not expose internal error bodies and distinguishes unavailable service from empty data', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse(
          {
            detail: {
              code: 'DATABASE_UNAVAILABLE',
              message: 'postgresql://password@private-host',
            },
          },
          503,
        ),
      ),
    );
    try {
      await getWatchlist();
    } catch (error) {
      expect(apiErrorMessage(error)).toContain('服务暂不可用');
      expect(apiErrorMessage(error)).not.toMatch(/password|private-host/);
    }
    expect(apiErrorMessage(new MarketApiError('CONNECTION_FAILED'))).toContain('服务连接失败');
    expect(apiErrorMessage(new MarketApiError('INSTRUMENT_NOT_FOUND', 404))).toContain(
      '不在当前目录',
    );
  });
  it('passes view context only for bars and propagates aborted requests', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(jsonResponse({ ...TEST_SECTION, session_projection: null }));
    vi.stubGlobal('fetch', fetch);
    await getSection(TEST_INSTRUMENT.id, 'bars', 'version:1');
    expect(fetch.mock.calls[0][0]).toContain('view_context=version%3A1');
    const controller = new AbortController();
    controller.abort();
    fetch.mockRejectedValueOnce(new DOMException('Aborted', 'AbortError'));
    await expect(getInstruments('x', controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
