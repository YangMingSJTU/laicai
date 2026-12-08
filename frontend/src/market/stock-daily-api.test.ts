import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getStockDaily,
  parseStockDaily,
  STOCK_DAILY_ID,
  StockDailyApiError,
} from './stock-daily-api';
import { stockDailyEmpty, stockDailyFixture, stockDailyResponse } from './stock-daily.test-support';
import { stockCoverageFixture } from './market-coverage.test-support';
import { sessionProjectionFixture } from './market-session-projection.test-support';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
describe('independent stock daily public read contract', () => {
  it('requires a same-response session projection on ready and empty envelopes', () => {
    const ready = stockDailyFixture();
    const complete = {
      ...ready,
      session_projection: { contract: 'market-session-projection/v1', missing_completed_dates: [] },
    };
    expect(parseStockDaily(complete)).toEqual(complete);
    const empty = { ...stockDailyEmpty(), session_projection: null };
    expect(parseStockDaily(empty)).toEqual(empty);
    for (const body of [complete, empty]) {
      const missing: Record<string, unknown> = { ...body };
      delete missing.session_projection;
      expect(() => parseStockDaily(missing)).toThrow(StockDailyApiError);
    }
    expect(() => parseStockDaily({ ...complete, session_projection: null })).toThrow(
      StockDailyApiError,
    );
    expect(() =>
      parseStockDaily({ ...empty, session_projection: complete.session_projection }),
    ).toThrow(StockDailyApiError);
  });
  it('accepts ready and explicit not-collected without inventing a quote or observation', () => {
    expect(parseStockDaily(stockDailyFixture())).toEqual(stockDailyFixture());
    expect(parseStockDaily(stockDailyEmpty())).toEqual(stockDailyEmpty());
  });
  it('preserves original snapshot times independently of a later collection receipt', () => {
    const value = stockDailyFixture();
    Object.assign(value.receipt, {
      ordinal: 2,
      started_at: '2026-10-20T11:00:00Z',
      completed_at: '2026-10-20T11:00:05Z',
      recorded_at: '2026-10-20T11:00:06Z',
    });
    value.coverage = stockCoverageFixture(value);
    expect(parseStockDaily(value)).toEqual(value);
    expect(value.snapshot.recorded_at).not.toBe(value.receipt.recorded_at);
  });
  it('allows a new content fact whose original receipt ordinal is not one', () => {
    const value = stockDailyFixture();
    value.receipt.ordinal = 3;
    value.coverage = stockCoverageFixture(value);
    expect(parseStockDaily(value)).toEqual(value);
  });
  it('rejects expired admission metadata and reuse under a different civil-date request', () => {
    for (const clock of ['2026-10-20T10:05:05.123457Z', '2026-10-20T09:59:59Z']) {
      const value = stockDailyFixture();
      value.receipt.recorded_at = clock;
      expect(() => parseStockDaily(value)).toThrow();
    }
    const later = stockDailyFixture();
    Object.assign(later.receipt, {
      ordinal: 2,
      started_at: '2026-10-21T10:00:00Z',
      completed_at: '2026-10-21T10:00:05Z',
      recorded_at: '2026-10-21T10:00:06Z',
    });
    expect(() => parseStockDaily(later)).toThrow();
    const overlapped = stockDailyFixture();
    Object.assign(overlapped.receipt, {
      ordinal: 2,
      started_at: overlapped.snapshot.completed_at,
      completed_at: '2026-10-20T10:00:06Z',
      recorded_at: '2026-10-20T10:00:07Z',
    });
    expect(() => parseStockDaily(overlapped)).toThrow();
  });
  const mutations: [string, (v: ReturnType<typeof stockDailyFixture>) => void][] = [
    [
      'wrong contract',
      (v) => {
        Object.assign(v, { contract: 'market-read/v1' });
      },
    ],
    [
      'wrong stock',
      (v) => {
        Object.assign(v, { instrument_id: 'XSHG:510300' });
      },
    ],
    [
      'extra top field',
      (v) => {
        Object.assign(v, { strategy: null });
      },
    ],
    [
      'extra snapshot field',
      (v) => {
        Object.assign(v.snapshot, { observation_id: 'private' });
      },
    ],
    [
      'extra fact field',
      (v) => {
        Object.assign(v.snapshot.fact, { data_mode: 'real' });
      },
    ],
    [
      'wrong source',
      (v) => {
        v.snapshot.fact.source_id = 'other' as never;
      },
    ],
    [
      'wrong normalization',
      (v) => {
        v.snapshot.fact.normalization_version = 'other' as never;
      },
    ],
    [
      'adjusted price',
      (v) => {
        v.snapshot.fact.price_basis = 'adjusted' as never;
      },
    ],
    [
      'wrong currency',
      (v) => {
        v.snapshot.fact.currency = 'USD' as never;
      },
    ],
    [
      'wrong quantity unit',
      (v) => {
        v.snapshot.fact.volume_unit = 'lot' as never;
      },
    ],
    [
      'wrong identity code',
      (v) => {
        v.snapshot.fact.identity.code = 'sh.510300' as never;
      },
    ],
    [
      'wrong identity type',
      (v) => {
        v.snapshot.fact.identity.type = '2' as never;
      },
    ],
    [
      'delisted identity',
      (v) => {
        v.snapshot.fact.identity.status = '0' as never;
      },
    ],
    [
      'different stock name',
      (v) => {
        v.snapshot.fact.identity.code_name = '另一股票' as never;
      },
    ],
    [
      'coerced identity',
      (v) => {
        Object.assign(v.snapshot.fact.identity, { type: 1 });
      },
    ],
    [
      'wrong requested start',
      (v) => {
        v.snapshot.fact.range.requested_start = '2026-01-01' as never;
      },
    ],
    [
      'invalid calendar date',
      (v) => {
        v.snapshot.fact.range.requested_end = '2026-02-30';
      },
    ],
    [
      'missing calendar coverage',
      (v) => {
        v.snapshot.fact.calendar.covered_end = '2026-10-19';
      },
    ],
    [
      'wrong calendar',
      (v) => {
        v.snapshot.fact.calendar.calendar_id = 'ETF-calendar' as never;
      },
    ],
    [
      'different first date',
      (v) => {
        v.snapshot.fact.range.first_date = '2026-01-06';
      },
    ],
    [
      'different last date',
      (v) => {
        v.snapshot.fact.range.last_date = '2026-10-19';
      },
    ],
    [
      'count mismatch',
      (v) => {
        v.snapshot.fact.range.count = 2;
      },
    ],
    [
      'boolean count',
      (v) => {
        Object.assign(v.snapshot.fact.range, { count: true });
      },
    ],
    [
      'unordered rows',
      (v) => {
        v.snapshot.fact.rows.reverse();
      },
    ],
    [
      'duplicate day',
      (v) => {
        v.snapshot.fact.rows[1].date = v.snapshot.fact.rows[0].date;
      },
    ],
    [
      'future row',
      (v) => {
        v.snapshot.fact.rows[2].date = '2026-10-21';
      },
    ],
    [
      'extra row field',
      (v) => {
        Object.assign(v.snapshot.fact.rows[0], { turnover: '1.5' });
      },
    ],
    [
      'zero price',
      (v) => {
        v.snapshot.fact.rows[2].close = '0';
      },
    ],
    [
      'low above open',
      (v) => {
        v.snapshot.fact.rows[2].low = '1325';
      },
    ],
    [
      'high below close',
      (v) => {
        v.snapshot.fact.rows[2].high = '1329';
      },
    ],
    [
      'fractional shares',
      (v) => {
        v.snapshot.fact.rows[2].volume = '100.1';
      },
    ],
    [
      'negative amount',
      (v) => {
        v.snapshot.fact.rows[2].amount = '-1';
      },
    ],
    [
      'exponent price',
      (v) => {
        v.snapshot.fact.rows[2].close = '1e3';
      },
    ],
    [
      'numeric price',
      (v) => {
        Object.assign(v.snapshot.fact.rows[2], { close: 1330 });
      },
    ],
    [
      'noncanonical price',
      (v) => {
        v.snapshot.fact.rows[2].close = '1330.0';
      },
    ],
    [
      'noncanonical volume',
      (v) => {
        v.snapshot.fact.rows[2].volume = '100.0';
      },
    ],
    [
      'newline volume',
      (v) => {
        v.snapshot.fact.rows[2].volume = '100\n';
      },
    ],
    [
      'unsafe long price',
      (v) => {
        v.snapshot.fact.rows[2].close = '1000000000000000000';
      },
    ],
    [
      'newline price',
      (v) => {
        v.snapshot.fact.rows[2].close = '1330\n';
      },
    ],
    [
      'zero preclose',
      (v) => {
        v.snapshot.fact.rows[2].preclose = '0';
      },
    ],
    [
      'suspended volume',
      (v) => {
        v.snapshot.fact.rows[1].volume = '1';
      },
    ],
    [
      'suspended amount',
      (v) => {
        v.snapshot.fact.rows[1].amount = '1';
      },
    ],
    [
      'suspended changed price',
      (v) => {
        v.snapshot.fact.rows[1].preclose = '1319';
      },
    ],
    [
      'unknown trade status',
      (v) => {
        v.snapshot.fact.rows[2].trade_status = 'halted' as never;
      },
    ],
    [
      'missing refs',
      (v) => {
        v.snapshot.fact.source_refs = [];
      },
    ],
    [
      'duplicate refs',
      (v) => {
        v.snapshot.fact.source_refs.push(v.snapshot.fact.source_refs[0]);
      },
    ],
    [
      'bad hash',
      (v) => {
        v.snapshot.fact.rows[0].raw_hash = 'A'.repeat(64);
      },
    ],
    [
      'bad review hash',
      (v) => {
        v.snapshot.fact.source_review_hash = 'c'.repeat(63);
      },
    ],
    [
      'bad snapshot',
      (v) => {
        v.snapshot.id = 'a'.repeat(63);
      },
    ],
    [
      'receipt wrong snapshot',
      (v) => {
        v.receipt.snapshot_id = '9'.repeat(64);
      },
    ],
    [
      'receipt zero ordinal',
      (v) => {
        v.receipt.ordinal = 0;
      },
    ],
    [
      'receipt bool ordinal',
      (v) => {
        Object.assign(v.receipt, { ordinal: true });
      },
    ],
    [
      'naive clock',
      (v) => {
        v.snapshot.started_at = '2026-10-20T10:00:00';
      },
    ],
    [
      'nonUTC clock',
      (v) => {
        v.snapshot.started_at = '2026-10-20T18:00:00+08:00';
      },
    ],
    [
      'numeric clock',
      (v) => {
        Object.assign(v.snapshot, { started_at: 1792490400 });
      },
    ],
    [
      'completed before started',
      (v) => {
        v.snapshot.completed_at = '2026-10-20T09:59:00Z';
      },
    ],
    [
      'recorded before completed',
      (v) => {
        v.snapshot.recorded_at = '2026-10-20T10:00:04Z';
      },
    ],
    [
      'receipt before original',
      (v) => {
        v.receipt.recorded_at = '2026-10-20T10:00:05Z';
      },
    ],
    [
      'first receipt different time',
      (v) => {
        v.receipt.started_at = '2026-10-20T10:00:01Z';
      },
    ],
    [
      'unfinished query day',
      (v) => {
        v.snapshot.fact.range.requested_end = '2026-10-21';
      },
    ],
  ];
  it.each(mutations)('rejects %s', (_label, mutate) => {
    const value = stockDailyFixture();
    mutate(value);
    expect(() => parseStockDaily(value)).toThrow(StockDailyApiError);
  });
  it.each(['contract', 'instrument_id', 'availability', 'reason_code', 'snapshot', 'receipt'])(
    'requires exact envelope field %s',
    (key) => {
      const value: Record<string, unknown> = stockDailyFixture();
      delete value[key];
      expect(() => parseStockDaily(value)).toThrow();
    },
  );
  it.each([null, [], true, 'ready', 1])('rejects non-object %j', (value) =>
    expect(() => parseStockDaily(value)).toThrow(),
  );
  it('rejects empty payload hybrids and fixed-anchor substitution', () => {
    expect(() => parseStockDaily({ ...stockDailyEmpty(), reason_code: null })).toThrow();
    expect(() =>
      parseStockDaily({ ...stockDailyEmpty(), snapshot: stockDailyFixture().snapshot }),
    ).toThrow();
    expect(() =>
      parseStockDaily(stockDailyFixture(), STOCK_DAILY_ID, {
        snapshot_id: '1'.repeat(64),
        receipt_id: 'b'.repeat(64),
      }),
    ).toThrow();
    expect(() =>
      parseStockDaily(stockDailyFixture(), STOCK_DAILY_ID, {
        snapshot_id: 'a'.repeat(64),
        receipt_id: '1'.repeat(64),
      }),
    ).toThrow();
  });
});
describe('stock daily GET never collects or falls back', () => {
  it('keeps exact missing sessions with the same saved stock fact and receipt', async () => {
    const value = stockDailyFixture();
    const original = structuredClone({ snapshot: value.snapshot, receipt: value.receipt });
    Object.assign(value.coverage, {
      status: 'later_completed_sessions',
      checked_at: '2026-10-22T09:30:01Z',
      expires_at: '2026-10-22T09:31:01Z',
      later_completed_count: 2,
      latest_completed_date: '2026-10-22',
    });
    value.session_projection = sessionProjectionFixture(value.coverage, [
      '2026-10-21',
      '2026-10-22',
    ]);
    const fetcher = vi.fn().mockImplementation(async () => stockDailyResponse(value));
    vi.stubGlobal('fetch', fetcher);
    const admitted = await getStockDaily(STOCK_DAILY_ID);
    expect(admitted).toEqual(value);
    expect({ snapshot: admitted.snapshot, receipt: admitted.receipt }).toEqual(original);
    expect(fetcher).toHaveBeenCalledTimes(1);
    value.session_projection = sessionProjectionFixture(value.coverage, ['2026-10-22']);
    await expect(getStockDaily(STOCK_DAILY_ID)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it('keeps calendar-unknown as explicit null and rejects stale exact dates', async () => {
    const value = stockDailyFixture();
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2027-01-01T10:00:00Z'));
    value.coverage = stockCoverageFixture(value, '2027-01-01T10:00:00Z');
    value.session_projection = null;
    const fetcher = vi.fn().mockImplementation(async () => stockDailyResponse(value));
    vi.stubGlobal('fetch', fetcher);
    expect(await getStockDaily(STOCK_DAILY_ID)).toEqual(value);
    value.session_projection = {
      contract: 'market-session-projection/v1',
      missing_completed_dates: ['2026-10-21'],
    };
    await expect(getStockDaily(STOCK_DAILY_ID)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it('uses a single no-query latest GET or explicit exact double anchors', async () => {
    const fetcher = vi.fn().mockImplementation(async () => stockDailyResponse());
    vi.stubGlobal('fetch', fetcher);
    await getStockDaily(STOCK_DAILY_ID);
    expect(fetcher.mock.calls[0]).toEqual([
      `/api/v1/instruments/${encodeURIComponent(STOCK_DAILY_ID)}/stock-daily`,
      {
        method: 'GET',
        cache: 'no-store',
        redirect: 'error',
        headers: { Accept: 'application/json' },
        signal: undefined,
      },
    ]);
    await getStockDaily(STOCK_DAILY_ID, undefined, {
      snapshot_id: 'a'.repeat(64),
      receipt_id: 'b'.repeat(64),
    });
    expect(fetcher.mock.calls[1][0]).toBe(
      `/api/v1/instruments/${encodeURIComponent(STOCK_DAILY_ID)}/stock-daily?snapshot_id=${'a'.repeat(64)}&receipt_id=${'b'.repeat(64)}`,
    );
  });
  it('rejects wrong identity or partial/invalid anchors before IO', async () => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getStockDaily('XSHG:510300')).rejects.toMatchObject({ code: 'INVALID_QUERY' });
    await expect(
      getStockDaily(STOCK_DAILY_ID, undefined, { snapshot_id: 'a'.repeat(64) } as never),
    ).rejects.toMatchObject({ code: 'INVALID_QUERY' });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it.each([403, 404, 503])('keeps HTTP %s static without retry/fallback', async (status) => {
    const fetcher = vi.fn().mockResolvedValue(stockDailyResponse({ raw: 'PRIVATE' }, status));
    vi.stubGlobal('fetch', fetcher);
    await expect(getStockDaily(STOCK_DAILY_ID)).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status,
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it('rejects redirects, wrong headers, bad JSON and network exceptions without raw text', async () => {
    const redirected = stockDailyResponse();
    Object.defineProperty(redirected, 'redirected', { value: true });
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(redirected)
      .mockResolvedValueOnce(new Response('PRIVATE'))
      .mockResolvedValueOnce(
        new Response('PRIVATE', {
          headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
        }),
      )
      .mockRejectedValueOnce(new Error('PRIVATE URL'));
    vi.stubGlobal('fetch', fetcher);
    for (let i = 0; i < 3; i++)
      await expect(getStockDaily(STOCK_DAILY_ID)).rejects.toThrow(/^INVALID_RESPONSE$/);
    await expect(getStockDaily(STOCK_DAILY_ID)).rejects.toThrow(/^UNAVAILABLE$/);
  });
  it('rejects aborted and late responses without rendering the payload', async () => {
    const controller = new AbortController();
    controller.abort();
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getStockDaily(STOCK_DAILY_ID, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetcher).not.toHaveBeenCalled();
    const next = new AbortController();
    fetcher.mockImplementation(async () => {
      next.abort();
      return stockDailyResponse();
    });
    await expect(getStockDaily(STOCK_DAILY_ID, next.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
