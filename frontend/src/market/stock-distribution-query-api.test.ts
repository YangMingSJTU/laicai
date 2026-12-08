import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getStockQuery,
  parseStockQuery,
  StockQueryApiError,
  STOCK_QUERY_ID,
  type StockQueryPage,
} from './stock-distribution-query-api';
import { emptyQueryFixture, queryFixture } from './stock-distribution-query.test-support';

afterEach(() => vi.unstubAllGlobals());
describe('independent fixed-query history API', () => {
  it.each([1, 5, 9, 20, 40])(
    'reads bounded %i-row enumeration without claiming economic coverage',
    (total) => {
      const first = queryFixture({ total });
      expect(parseStockQuery(first, STOCK_QUERY_ID)).toEqual(first);
      let prior = first;
      while (prior.next_cursor) {
        const next = queryFixture({ total, offset: prior.context.offset + prior.items.length });
        expect(
          parseStockQuery(next, STOCK_QUERY_ID, 5, { cursor: prior.next_cursor, previous: prior }),
        ).toEqual(next);
        prior = next;
      }
      expect(prior.context.offset + prior.items.length).toBe(total);
    },
  );
  it('keeps same-date rows and legitimate trailing zero precision without coercion', () => {
    const page = queryFixture({ sameDate: true, cash: '1.12345678901200000000000000' });
    expect(parseStockQuery(page, STOCK_QUERY_ID)).toEqual(page);
    expect(page.items[0].ex_date).toBe(page.items[1].ex_date);
  });
  it('permits later checked_at without changing the original collection clocks', () => {
    const page = queryFixture();
    page.checked_at = '2027-01-01T00:00:00Z';
    expect(parseStockQuery(page, STOCK_QUERY_ID)).toEqual(page);
    expect(parseStockQuery(emptyQueryFixture(), STOCK_QUERY_ID)).toEqual(emptyQueryFixture());
  });
  const invalid: [string, (p: StockQueryPage) => void][] = [
    ['contract', (p) => Object.assign(p, { contract: 'stock-profile-read/v2' })],
    ['identity', (p) => Object.assign(p, { instrument_id: 'XSHG:510300' })],
    ['coverage', (p) => Object.assign(p.snapshot, { economic_history_complete: 'complete' })],
    ['ttm', (p) => Object.assign(p.snapshot, { ttm_yield: '1' })],
    ['phase', (p) => Object.assign(p.items[0], { status: 'implemented' })],
    ['payment', (p) => Object.assign(p.items[0], { payment_status: 'paid' })],
    ['unit', (p) => Object.assign(p.items[0], { cash_unit: 'yuan_per_ten_shares' })],
    ['duplicate position', (p) => (p.items[1].position = p.items[0].position)],
    ['out-of-page position', (p) => (p.items[0].position = 40)],
    ['amount raw mismatch', (p) => (p.items[0].gross_cash_per_share = '10')],
    ['metadata digest', (p) => (p.receipt.rounds[1].pages[0].metadata_digest = 'b'.repeat(64))],
    ['wrong page URL', (p) => (p.receipt.rounds[0].pages[0].request_url += '&other=1')],
    ['missing round', (p) => p.receipt.rounds.pop()],
    ['page bytes', (p) => (p.receipt.rounds[0].pages[0].raw_size = 65537)],
    ['receipt time order', (p) => (p.receipt.completed_at = p.receipt.started_at)],
    ['microsecond order', (p) => (p.snapshot.started_at = '2026-10-20T09:00:00.000001Z')],
    [
      'old snapshot date',
      (p) => {
        p.snapshot.started_at = '2026-10-01T09:00:00Z';
        p.snapshot.completed_at = '2026-10-01T09:00:05Z';
        p.snapshot.recorded_at = '2026-10-01T09:00:06Z';
      },
    ],
    ['future registration', (p) => (p.receipt.recorded_at = '2026-10-20T10:00:00Z')],
    ['late original admission', (p) => (p.snapshot.recorded_at = '2026-10-20T09:03:00Z')],
    ['unknown raw type', (p) => Object.assign(p.items[0].raw_fields[0], { 1: 23 })],
    ['reordered raw fields', (p) => p.items[0].raw_fields.reverse()],
    ['field over limit', (p) => (p.items[0].raw_fields[0][1] = 'x'.repeat(1025))],
    ['nonzero excess precision', (p) => (p.items[0].gross_cash_per_share = '1.1234567890121')],
    ['not UTC', (p) => (p.checked_at = '2026-10-20T17:00:00+08:00')],
    ['trailing newline', (p) => (p.context.snapshot_id += '\n')],
    ['additional field', (p) => Object.assign(p, { implemented: true })],
    ['cursor padding', (p) => (p.next_cursor += '=')],
    ['cursor mismatch', (p) => (p.next_cursor = queryFixture({ total: 10 }).next_cursor)],
    ['missing next page', (p) => (p.next_cursor = null)],
    ['missing item', (p) => p.items.pop()],
  ];
  it.each(invalid)('rejects %s', (_name, mutate) => {
    const page = queryFixture();
    mutate(page);
    expect(() => parseStockQuery(page, STOCK_QUERY_ID)).toThrowError(
      new StockQueryApiError('INVALID_RESPONSE', 502),
    );
  });
  it('rejects cross-receipt pages even when snapshot contents are unchanged', () => {
    const first = queryFixture();
    const next = queryFixture({ offset: 5 });
    next.receipt.id = next.context.receipt_id = 'd'.repeat(64);
    expect(() =>
      parseStockQuery(next, STOCK_QUERY_ID, 5, { cursor: first.next_cursor!, previous: first }),
    ).toThrow('INVALID_RESPONSE');
  });
  it('rejects a deeply nested malformed scope via the get boundary, not UNAVAILABLE', async () => {
    const value = queryFixture();
    Object.assign(value.snapshot, {
      query_scope: JSON.parse('['.repeat(15000) + '0' + ']'.repeat(15000)),
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: true, json: async () => value })),
    );
    await expect(getStockQuery(STOCK_QUERY_ID)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
      status: 502,
    });
  });
  it('only issues no-store GETs and passes abort through response decoding', async () => {
    const fetch = vi.fn(async () => new Response(JSON.stringify(queryFixture()), { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    const abort = new AbortController();
    await getStockQuery(STOCK_QUERY_ID, abort.signal);
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/instruments/XSHG%3A600519/stock-distributions?limit=5',
      expect.objectContaining({ method: 'GET', cache: 'no-store', signal: abort.signal }),
    );
    abort.abort();
    await expect(getStockQuery(STOCK_QUERY_ID, abort.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it.each([0, 21, 1.5, NaN])('rejects invalid limit %s before fetching', async (limit) => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    await expect(getStockQuery(STOCK_QUERY_ID, undefined, undefined, limit)).rejects.toMatchObject({
      code: 'INVALID_OPTIONS',
    });
    expect(fetch).not.toHaveBeenCalled();
  });
  it.each([403, 404, 409, 422, 503])(
    'keeps HTTP status %i without echoing its body',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response('private-error-sentinel', { status })),
      );
      await expect(getStockQuery(STOCK_QUERY_ID)).rejects.toMatchObject({
        code: 'UNAVAILABLE',
        status,
      });
    },
  );
});
