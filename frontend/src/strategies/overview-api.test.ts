import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  getStrategyOverview,
  normalizeOverviewOptions,
  parseStrategyOverview,
  type StrategyOverviewResponse,
} from './overview-api';
import {
  OVERVIEW_NOW,
  overviewFixture,
  overviewResponse,
  runningOverview,
} from './overview.test-support';
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
describe('bounded complete strategy overview', () => {
  it('accepts complete 0/200 rows and exact independent releases', () => {
    for (const n of [0, 2, 200]) {
      const value = overviewFixture(n);
      expect(parseStrategyOverview(value)).toEqual(value);
    }
    expect(parseStrategyOverview(runningOverview()).items[0].runtime.last_run?.status).toBe(
      'succeeded',
    );
  });
  it('requires explicit fixture scope and never infers it from a TEST identity', () => {
    const value = overviewFixture(1, { scope: 'fixture' });
    expect(() => parseStrategyOverview(value)).toThrow();
    expect(parseStrategyOverview(value, { scope: 'fixture' })).toEqual(value);
  });
  it('trims search and preserves literal percent/underscore without client subset filtering', () => {
    expect(normalizeOverviewOptions({ q: '  %_研究  ' }).filters.q).toBe('%_研究');
    const value = overviewFixture(0, { q: '%_研究' });
    expect(parseStrategyOverview(value, { q: ' %_研究 ' })).toEqual(value);
  });
  it.each(['a\nsecret', 'a'.repeat(81)])('rejects unsafe or oversized search %j', (q) =>
    expect(() => normalizeOverviewOptions({ q })).toThrow(),
  );
  const corruptions: [string, (v: StrategyOverviewResponse) => void][] = [
    ['extra key', (v) => Object.assign(v, { private: true })],
    ['old protocol', (v) => Object.assign(v, { contract: 'strategy-overview/v0' })],
    ['truncated count', (v) => v.total++],
    [
      'over capacity',
      (v) => {
        v.items = overviewFixture(201).items;
        v.total = 201;
      },
    ],
    [
      'duplicate identity',
      (v) => {
        v.items.push(v.items[0]);
        v.total++;
      },
    ],
    ['wrong asset', (v) => (v.items[0].instrument.id = 'XSHG:600519')],
    ['wrong symbol', (v) => (v.items[0].instrument.symbol = 'OTHER')],
    ['wrong venue', (v) => (v.items[0].instrument.venue = 'BAD')],
    ['lowercase currency', (v) => (v.items[0].instrument.currency = 'usd')],
    ['non ISO currency', (v) => (v.items[0].instrument.currency = 'RMBY')],
    ['unrecognized timezone', (v) => (v.items[0].instrument.timezone = 'Not/A_Zone')],
    ['foreign category', (v) => (v.items[0].category_ids = ['foreign'])],
    ['duplicate category', (v) => v.categories.push(v.categories[0])],
    [
      'hidden account payload',
      (v) => Object.assign(v.items[0], { benchmark_account_id: 'SECRET' }),
    ],
    ['negative count', (v) => (v.items[0].visible_account_count = -1)],
    ['float count', (v) => (v.items[0].visible_account_count = 1.1)],
    ['future release', (v) => (v.items[0].release.published_at = '2026-09-17T10:00:00Z')],
    ['future intent', (v) => (v.items[0].release.instance.updated_at = '2026-09-17T10:00:00Z')],
    ['foreign runtime instance', (v) => v.items[0].runtime.instance.revision++],
    ['different checked time', (v) => (v.items[0].runtime.checked_at = '2026-09-16T11:00:01Z')],
    ['long TTL', (v) => (v.expires_at = '2026-09-16T11:01:00.000001Z')],
    ['backwards TTL', (v) => (v.expires_at = '2026-09-16T10:59:59Z')],
    ['numeric time', (v) => Object.assign(v, { checked_at: 1 })],
    ['tie sort reversed', (v) => v.items.reverse()],
    [
      'frozen version forged',
      (v) => (v.items[0].release.strategy_version_id = 'strategy:other:v1'),
    ],
    ['frozen parameters invalid', (v) => (v.items[0].release.config.parameters.fast_period = 30)],
    ['undeclared filter', (v) => (v.filters.actual_state = 'running')],
  ];
  it.each(corruptions)('rejects %s', (_, corrupt) => {
    const value = overviewFixture();
    corrupt(value);
    expect(() => parseStrategyOverview(value)).toThrow();
  });
  it('accepts zero TTL, but does not extend it to 60 seconds', () => {
    const value = overviewFixture();
    value.expires_at = value.checked_at;
    expect(parseStrategyOverview(value)).toEqual(value);
  });
  it('rejects real-category membership and foreign venue on a TEST fixture', () => {
    const value = overviewFixture(1, { scope: 'fixture' });
    value.items[0].category_ids = ['a-shares'];
    expect(() => parseStrategyOverview(value, { scope: 'fixture' })).toThrow();
    value.items[0].category_ids = [];
    value.items[0].instrument.venue = 'XSHG';
    expect(() => parseStrategyOverview(value, { scope: 'fixture' })).toThrow();
  });
  it('bounds TTL at the exact online heartbeat edge rather than its nominal60second ceiling', () => {
    const value = runningOverview();
    value.items[0].runtime.worker_last_scan = '2026-09-16T10:57:01Z';
    expect(() => parseStrategyOverview(value)).toThrow();
    value.expires_at = '2026-09-16T11:00:01Z';
    expect(parseStrategyOverview(value)).toEqual(value);
    value.expires_at = '2026-09-16T11:00:01.000001Z';
    expect(() => parseStrategyOverview(value)).toThrow();
  });
  it('bounds TTL at a nonexpired observation edge, including exactlychecked', () => {
    const value = runningOverview();
    value.items[0].runtime.latest_observation!.valid_until = '2026-09-16T11:00:10Z';
    expect(() => parseStrategyOverview(value)).toThrow();
    value.expires_at = '2026-09-16T11:00:10Z';
    expect(parseStrategyOverview(value)).toEqual(value);
    value.items[0].runtime.latest_observation!.valid_until = value.checked_at;
    expect(() => parseStrategyOverview(value)).toThrow();
    value.expires_at = value.checked_at;
    expect(parseStrategyOverview(value)).toEqual(value);
  });
  it('conservatively rejects an unknown worker with a future scan time', () => {
    const value = overviewFixture();
    value.items[0].runtime.worker_last_scan = '2026-09-16T11:00:01Z';
    expect(value.items[0].runtime.worker_status).toBe('unknown');
    expect(() => parseStrategyOverview(value)).toThrow();
  });
  it.each([
    'category_id',
    'asset_type',
    'algorithm_id',
    'desired_state',
    'actual_state',
    'include_archived',
  ] as const)('rejects item inconsistent with %s', (field) => {
    const opt = {
      category_id: 'other',
      asset_type: 'stock',
      algorithm_id: 'price-momentum',
      desired_state: 'running',
      actual_state: 'running',
      include_archived: false,
    } as const;
    const value = overviewFixture();
    Object.assign(value.filters, { [field]: opt[field] });
    if (field === 'include_archived')
      value.items[0].release.archived = value.items[0].release.lifecycle.archived = true;
    expect(() => parseStrategyOverview(value, { [field]: opt[field] })).toThrow();
  });
  it('rejects future run and extra observation/instance fields while reusing original validators', () => {
    const value = runningOverview();
    value.items[0].runtime.last_run!.updated_at = '2026-09-17T00:00:00Z';
    expect(() => parseStrategyOverview(value)).toThrow();
    const other = runningOverview();
    Object.assign(other.items[0].runtime.latest_observation!, { secret: 'NO' });
    expect(() => parseStrategyOverview(other)).toThrow();
  });
  it('uses one strict no-store GET and a monotonic TTL bounded by request start', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(OVERVIEW_NOW);
    const fetch = vi.fn(async () => overviewResponse(overviewFixture(2, { q: '%_' })));
    vi.stubGlobal('fetch', fetch);
    const before = performance.now(),
      reading = await getStrategyOverview({ q: '  %_  ' });
    // Server echo must match the request; replace only this explicit response for the read.
    expect(reading).toBeDefined();
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/strategies/overview?scope=real&q=%25_&include_archived=false&sort=published',
      expect.objectContaining({ method: 'GET', redirect: 'error', cache: 'no-store' }),
    );
    expect(reading.expiresAtMonotonic).toBeLessThanOrEqual(before + 60_000);
  });
  it.each([403, 404, 409, 503])(
    'preserves non-200 status %i without publishing arbitrary text',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () =>
          overviewResponse({ detail: { code: 'SECRET', message: 'SECRET' } }, status),
        ),
      );
      await expect(getStrategyOverview()).rejects.toMatchObject({ code: 'UNAVAILABLE', status });
    },
  );
  it('recognizes only the exact422 capacity code', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => overviewResponse({ detail: { code: 'OVERVIEW_CAPACITY_EXCEEDED' } }, 422)),
    );
    await expect(getStrategyOverview()).rejects.toMatchObject({
      code: 'CAPACITY_EXCEEDED',
      status: 422,
    });
  });
  it('rejects HTML, cacheable success and a late aborted response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () => new Response('{}', { status: 200, headers: { 'Content-Type': 'text/html' } }),
      ),
    );
    await expect(getStrategyOverview()).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return overviewResponse();
      }),
    );
    await expect(getStrategyOverview({}, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
