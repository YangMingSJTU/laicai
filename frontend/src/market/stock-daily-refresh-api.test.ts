import { afterEach, describe, expect, it, vi } from 'vitest';
import { STOCK_DAILY_ID } from './stock-daily-api';
import {
  getStockDailyRefresh,
  parseStockDailyRefresh,
  stockDailyRefreshKey,
} from './stock-daily-refresh-api';
import {
  stockDailyRefreshFixture,
  stockDailyRefreshResponse,
} from './stock-daily-refresh.test-support';
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const parse = (value: unknown) => parseStockDailyRefresh(value, STOCK_DAILY_ID);
describe('closed independent stock daily check protocol', () => {
  it.each([
    'disabled',
    'not_recorded',
    'in_progress',
    'unconfirmed',
    'scheduled',
    'retry_wait',
    'overdue',
  ] as const)('accepts the coherent %s state without Worker claims', (state) => {
    const value = stockDailyRefreshFixture(state);
    expect(parse(value)).toEqual(value);
  });
  it.each([
    ['2026-10-23T09:34:59.999999Z', '2026-10-23T09:35:00Z'],
    ['2026-10-23T09:35:00Z', '2026-10-24T09:35:00Z'],
    ['2026-10-24T12:00:00Z', '2026-10-25T09:35:00Z'],
    ['2026-10-31T12:00:00Z', '2026-11-01T09:35:00Z'],
    ['2026-12-31T12:00:00Z', '2027-01-01T09:35:00Z'],
  ])('schedules every next UTC09:35 including weekends from %s', (finished, next) => {
    const value = stockDailyRefreshFixture();
    Object.assign(value, {
      last_attempt_at: finished,
      last_finished_at: finished,
      last_success_at: finished,
      checked_at: finished,
      next_attempt_at: next,
    });
    value.expires_at = new Date(
      Math.min(Date.parse(finished) + 60000, Date.parse(next)),
    ).toISOString();
    if (finished.endsWith('999999Z')) value.expires_at = next;
    expect(parse(value)).toEqual(value);
    value.next_attempt_at = new Date(Date.parse(next) + 1).toISOString();
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it.each([1, 2, 3, 4, 5, 6])('checks failed and pending backoff at failure count %i', (count) => {
    for (const outcome of ['failed', 'in_progress'] as const) {
      const value = stockDailyRefreshFixture('retry_wait');
      value.consecutive_failures = count;
      value.outcome = outcome;
      value.reason_code =
        outcome === 'failed' ? 'STOCK_DAILY_REFRESH_FAILED' : 'STOCK_DAILY_REFRESH_IN_PROGRESS';
      if (outcome === 'in_progress') {
        value.state = 'unconfirmed';
        value.last_finished_at = null;
      }
      const step = outcome === 'in_progress' ? Math.min(count + 1, 6) : count;
      value.next_attempt_at = new Date(
        Date.parse(value.last_attempt_at!) + Math.min(15 * 2 ** (step - 1), 360) * 60000,
      ).toISOString();
      expect(parse(value)).toEqual(value);
      value.next_attempt_at = new Date(Date.parse(value.next_attempt_at) + 1).toISOString();
      expect(() => parse(value)).toThrow('INVALID_RESPONSE');
    }
  });
  it('bounds TTL at pending90s and next plan, without locally inventing an overdue result', () => {
    const pending = stockDailyRefreshFixture('in_progress');
    pending.checked_at = '2026-10-20T12:00:30Z';
    pending.expires_at = '2026-10-20T12:01:00Z';
    expect(parse(pending)).toEqual(pending);
    pending.checked_at = '2026-10-20T12:01:00Z';
    pending.expires_at = '2026-10-20T12:02:00Z';
    pending.state = 'unconfirmed';
    expect(parse(pending)).toEqual(pending);
    const due = stockDailyRefreshFixture();
    due.checked_at = '2026-10-21T09:34:30Z';
    due.expires_at = '2026-10-21T09:35:00Z';
    expect(parse(due)).toEqual(due);
    due.expires_at = '2026-10-21T09:35:30Z';
    expect(() => parse(due)).toThrow('INVALID_RESPONSE');
  });
  const mutations: [string, (value: Record<string, unknown>) => void][] = [
    [
      'extra',
      (v) => {
        v.private = 'SECRET';
      },
    ],
    [
      'missing',
      (v) => {
        delete v.outcome;
      },
    ],
    [
      'contract',
      (v) => {
        v.contract = 'stock-profile-refresh/v1';
      },
    ],
    [
      'identity',
      (v) => {
        v.instrument_id = 'XSHG:510300';
      },
    ],
    [
      'bool',
      (v) => {
        v.collection_enabled = 1;
      },
    ],
    [
      'state',
      (v) => {
        v.state = 'healthy';
      },
    ],
    [
      'future attempt',
      (v) => {
        v.last_attempt_at = '2099-01-01T00:00:00Z';
      },
    ],
    [
      'earlier finish',
      (v) => {
        v.last_finished_at = '2026-10-19T11:00:00Z';
      },
    ],
    [
      'future success',
      (v) => {
        v.last_success_at = '2099-01-01T00:00:00Z';
      },
    ],
    [
      'success clock',
      (v) => {
        v.last_success_at = '2026-10-20T11:00:29Z';
      },
    ],
    [
      '12h plan',
      (v) => {
        v.next_attempt_at = '2026-10-20T23:00:30Z';
      },
    ],
    [
      'outcome',
      (v) => {
        v.outcome = 'healthy';
      },
    ],
    [
      'reason',
      (v) => {
        v.reason_code = 'STOCK_PROFILE_REFRESH_UNCHANGED';
      },
    ],
    [
      'snapshot missing',
      (v) => {
        v.snapshot_id = null;
      },
    ],
    [
      'receipt missing',
      (v) => {
        v.receipt_id = null;
      },
    ],
    [
      'bad hash',
      (v) => {
        v.receipt_id = 'X'.repeat(64);
      },
    ],
    [
      'success failure',
      (v) => {
        v.consecutive_failures = 1;
      },
    ],
    [
      'failure number',
      (v) => {
        v.consecutive_failures = true;
      },
    ],
    [
      'failure overflow',
      (v) => {
        v.consecutive_failures = 7;
      },
    ],
    [
      'numeric time',
      (v) => {
        v.checked_at = 1792488000000;
      },
    ],
    [
      'offset',
      (v) => {
        v.checked_at = '2026-10-20T20:00:00+08:00';
      },
    ],
    [
      'bad date',
      (v) => {
        v.checked_at = '2026-02-30T12:00:00Z';
      },
    ],
    [
      'ttl extra',
      (v) => {
        v.expires_at = '2026-10-20T12:01:00.000001Z';
      },
    ],
    [
      'wrong state',
      (v) => {
        v.state = 'overdue';
      },
    ],
    [
      'missing plan',
      (v) => {
        v.next_attempt_at = null;
      },
    ],
  ];
  it.each(mutations)('rejects %s without exposing a raw body', (_name, mutate) => {
    const value = stockDailyRefreshFixture() as unknown as Record<string, unknown>;
    mutate(value);
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it.each([
    'checked_at',
    'expires_at',
    'last_attempt_at',
    'last_finished_at',
    'last_success_at',
    'next_attempt_at',
  ])('rejects invalid %s values', (key) => {
    for (const value of [false, 12, '', '2026-10-20', '2026-13-20T12:00:00Z']) {
      const bad = stockDailyRefreshFixture() as unknown as Record<string, unknown>;
      bad[key] = value;
      expect(() => parse(bad)).toThrow('INVALID_RESPONSE');
    }
  });
});
describe('saved state GET, never source IO', () => {
  it('uses strict no-store JSON and monotonic request-start TTL', async () => {
    vi.spyOn(performance, 'now').mockReturnValueOnce(1000);
    const fetcher = vi.fn(async () => stockDailyRefreshResponse());
    vi.stubGlobal('fetch', fetcher);
    const controller = new AbortController();
    const result = await getStockDailyRefresh(STOCK_DAILY_ID, controller.signal);
    expect(result.expiresAtMonotonic).toBe(61000);
    expect(fetcher).toHaveBeenCalledWith('/api/v1/instruments/XSHG%3A600519/stock-daily-refresh', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
    expect(stockDailyRefreshKey(STOCK_DAILY_ID)).toEqual([
      'service',
      'stock-daily-refresh',
      STOCK_DAILY_ID,
    ]);
  });
  it.each([403, 404, 422, 503])(
    'rejects private %i bodies with only a static status',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => stockDailyRefreshResponse({ PRIVATE: 'SECRET' }, status)),
      );
      await expect(getStockDailyRefresh(STOCK_DAILY_ID)).rejects.toMatchObject({
        code: 'UNAVAILABLE',
        status,
        message: 'UNAVAILABLE',
      });
    },
  );
  it.each(['content-type', 'cache-control'])('rejects missing %s', async (key) => {
    const response = stockDailyRefreshResponse();
    response.headers.delete(key);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => response),
    );
    await expect(getStockDailyRefresh(STOCK_DAILY_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
  it('rejects redirected, non-JSON, oversized and network results', async () => {
    for (const response of [
      new Response('PRIVATE', {
        headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
      }),
      new Response('x'.repeat(32769), {
        headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
      }),
    ]) {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => response),
      );
      await expect(getStockDailyRefresh(STOCK_DAILY_ID)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
    const redirected = stockDailyRefreshResponse();
    Object.defineProperty(redirected, 'redirected', { value: true });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => redirected),
    );
    await expect(getStockDailyRefresh(STOCK_DAILY_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('PRIVATE');
      }),
    );
    await expect(getStockDailyRefresh(STOCK_DAILY_ID)).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status: 0,
    });
  });
  it('rejects invalid identities and a pre-aborted read before network', async () => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getStockDailyRefresh('TEST:PRIVATE')).rejects.toMatchObject({
      code: 'INVALID_OPTIONS',
    });
    const controller = new AbortController();
    controller.abort();
    await expect(getStockDailyRefresh(STOCK_DAILY_ID, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('rejects a late successful body after cancellation', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return stockDailyRefreshResponse();
      }),
    );
    await expect(getStockDailyRefresh(STOCK_DAILY_ID, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
