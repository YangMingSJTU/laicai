import { afterEach, describe, expect, it, vi } from 'vitest';
import { accountFixture, accountService } from './accounts.test-support';
import {
  getBenchmark,
  parseBenchmark,
  type BenchmarkPair as BaseBenchmarkPair,
} from './benchmark-api';
import { benchmarkReport } from './benchmark-test-support';

afterEach(() => vi.unstubAllGlobals());
const account = accountFixture();
type BenchmarkPair = BaseBenchmarkPair & { plan: NonNullable<BaseBenchmarkPair['plan']> };
const pair = (value: ReturnType<typeof benchmarkReport>) => value.pair as BenchmarkPair;
describe('independent benchmark contract', () => {
  it('accepts linked independent balances, post-split holdings and zero historic volume', () => {
    const value = benchmarkReport(account);
    pair(value).plan.history_volume = '0';
    expect(parseBenchmark(value, account, 'fixture')).toBe(value);
  });
  it('accepts only null pair for not configured and never invents balances', () => {
    const value = { ...benchmarkReport(account), status: 'not_configured', pair: null };
    expect(parseBenchmark(value, account, 'fixture')).toBe(value);
  });
  it.each([
    ['contract', 'unknown'],
    ['strategy_account_id', 'other'],
    ['instrument_id', 'REAL:stock'],
    ['currency', 'USD'],
    ['data_mode', 'real'],
    ['current_revision', '3'],
    ['current_revision', -1],
    ['current_revision', 3.5],
    ['current_state_hash', 'x'.repeat(64)],
    ['status', 'ready'],
    ['pair', null],
    ['checked_at', '2026-02-30T09:00:00Z'],
    ['checked_at', '2026-09-22T09:00:00+08:00'],
    ['checked_at', '2026-09-22T09:00:00'],
    ['checked_at', '2026-09-22T09:00:00.1234567Z'],
  ])('rejects malformed or foreign %s = %s', (field, value) => {
    expect(() =>
      parseBenchmark({ ...benchmarkReport(account), [field]: value }, account, 'fixture'),
    ).toThrow('BENCHMARK_RESPONSE_INVALID');
  });
  it.each([2, 4])('rejects a different strategy revision %i', (revision) => {
    expect(() =>
      parseBenchmark(
        { ...benchmarkReport(account), current_revision: revision },
        account,
        'fixture',
      ),
    ).toThrow('BENCHMARK_REVISION_CHANGED');
  });
  it('rejects real scope, fixture masquerade and inconsistent not configured', () => {
    const value = benchmarkReport(account);
    expect(() => parseBenchmark(value, account, 'real')).toThrow();
    expect(() => parseBenchmark(value, { ...account, data_mode: 'real' }, 'fixture')).toThrow();
    expect(() =>
      parseBenchmark({ ...value, status: 'not_configured' }, account, 'fixture'),
    ).toThrow();
  });
  it.each([
    (v: BenchmarkPair) => {
      v.account.id = account.id;
    },
    (v: BenchmarkPair) => {
      v.account.initial_cash = '100001';
    },
    (v: BenchmarkPair) => {
      v.account.initial_cash = '0';
    },
    (v: BenchmarkPair) => {
      v.account.available_cash = '80161';
    },
    (v: BenchmarkPair) => {
      v.account.cash = 'NaN';
    },
    (v: BenchmarkPair) => {
      v.account.fees = '-1';
    },
    (v: BenchmarkPair) => {
      v.account.state_hash = 'bad';
    },
    (v: BenchmarkPair) => {
      v.account.revision = 0.5;
    },
    (v: BenchmarkPair) => {
      v.plan.quantity = '0';
    },
    (v: BenchmarkPair) => {
      v.plan.budget = '0.00';
    },
    (v: BenchmarkPair) => {
      v.plan.reference_close = '0';
    },
    (v: BenchmarkPair) => {
      v.plan.history_volume = '-1';
    },
    (v: BenchmarkPair) => {
      v.plan.submitted_at = '2026-09-20T07:59:59.999999Z';
    },
    (v: BenchmarkPair) => {
      v.plan.opens_at = v.plan.submitted_at;
    },
    (v: BenchmarkPair) => {
      v.plan.closes_at = v.plan.opens_at;
    },
    (v: BenchmarkPair) => {
      v.account.orders = [];
    },
    (v: BenchmarkPair) => {
      v.account.orders.push(v.account.orders[0]);
    },
    (v: BenchmarkPair) => {
      v.account.orders[0].quantity = '701';
    },
    (v: BenchmarkPair) => {
      v.account.orders[0].filled_quantity = '700.000000000001';
    },
    (v: BenchmarkPair) => {
      v.account.orders[0].opens_at = '2026-09-21T01:30:00.000001Z';
    },
    (v: BenchmarkPair) => {
      v.account.orders[0].closes_at = '2026-09-22T07:00:00Z';
    },
    (v: BenchmarkPair) => {
      v.account.positions[0].instrument_id = 'TEST:OTHER';
    },
    (v: BenchmarkPair) => {
      v.account.positions.push(v.account.positions[0]);
    },
    (v: BenchmarkPair) => {
      v.account.corporate.receivables = '-200';
    },
    (v: BenchmarkPair) => {
      v.account.orders[0].confirmation!.attempt = -1;
    },
    (v: BenchmarkPair) => {
      v.account.orders[0].confirmation!.updated_at = 'yesterday';
    },
  ])('rejects a mismatched plan or ledger %#', (mutate) => {
    const value = benchmarkReport(account);
    mutate(pair(value));
    expect(() => parseBenchmark(value, account, 'fixture')).toThrow('BENCHMARK_RESPONSE_INVALID');
  });
  it('compares large balances and equivalent decimal scale exactly', () => {
    const strategy = { ...account, initial_cash: '9007199254740993.0100' };
    const value = benchmarkReport(strategy);
    Object.assign(pair(value).account, {
      initial_cash: '9007199254740993.01',
      cash: '9007199254740993.01',
      available_cash: '9007199254740993',
      frozen_cash: '0.01',
    });
    expect(parseBenchmark(value, strategy, 'fixture')).toBe(value);
    pair(value).account.frozen_cash = '0.02';
    expect(() => parseBenchmark(value, strategy, 'fixture')).toThrow();
  });
  it('compares UTC microseconds exactly while accepting equivalent timezone spellings', () => {
    const value = benchmarkReport(account);
    pair(value).account.orders[0].opens_at = '2026-09-21T01:30:00.000000+00:00';
    expect(parseBenchmark(value, account, 'fixture')).toBe(value);
    value.checked_at = '2026-09-20T08:00:00.000001Z';
    expect(() => parseBenchmark(value, account, 'fixture')).toThrow();
  });
  it('rejects an internally valid but different current strategy state hash', () => {
    expect(() =>
      parseBenchmark(
        { ...benchmarkReport(account), current_state_hash: 'f'.repeat(64) },
        account,
        'fixture',
      ),
    ).toThrow('BENCHMARK_RESPONSE_INVALID');
  });
  it.each([
    (v: BenchmarkPair) => {
      v.id = 'not-a-digest';
    },
    (v: BenchmarkPair) => {
      v.created_at = '2026-09-20T08:00:00.000001Z';
    },
    (v: BenchmarkPair) => {
      v.account.orders[0].confirmation!.updated_at = '2026-09-22T09:00:00.000002Z';
    },
    (v: BenchmarkPair) => {
      v.account.orders[0].confirmation!.next_attempt_at = '2026-09-21T07:00:00.999999Z';
    },
  ])('rejects pair identity or microsecond clock mismatch %#', (mutate) => {
    const value = benchmarkReport(account);
    mutate(pair(value));
    expect(() => parseBenchmark(value, account, 'fixture')).toThrow('BENCHMARK_RESPONSE_INVALID');
  });
  it('requires the check to include the current strategy processing time', () => {
    const value = benchmarkReport(account);
    expect(() =>
      parseBenchmark(value, { ...account, processed_at: '2026-09-22T09:00:00.000002Z' }, 'fixture'),
    ).toThrow();
    pair(value).created_at = '2026-09-20T08:00:00.000000Z';
    const confirmation = pair(value).account.orders[0].confirmation!;
    confirmation.next_attempt_at = confirmation.updated_at;
    expect(parseBenchmark(value, account, 'fixture')).toBe(value);
  });
  it.each(['accepted', 'pending', 'filled', 'partial_cancelled', 'cancelled'] as const)(
    'allows first-order state %s with a fixed plan',
    (status) => {
      const value = benchmarkReport(account);
      pair(value).account.orders[0].status = status;
      pair(value).account.orders[0].confirmation = null;
      expect(parseBenchmark(value, account, 'fixture')).toBe(value);
    },
  );
  it('rejects coercions, unknown policies/statuses and missing confirmation fields', () => {
    const value = benchmarkReport(account);
    for (const bad of [
      { ...pair(value), policy: { ...pair(value).policy, residual: 'retry_next_open' } },
      { ...pair(value), account: { ...pair(value).account, cash: 80160 } },
      {
        ...pair(value),
        account: {
          ...pair(value).account,
          orders: [{ ...pair(value).account.orders[0], status: 'done' }],
        },
      },
      {
        ...pair(value),
        account: {
          ...pair(value).account,
          orders: [{ ...pair(value).account.orders[0], confirmation: undefined }],
        },
      },
    ])
      expect(() => parseBenchmark({ ...value, pair: bad }, account, 'fixture')).toThrow();
  });
  it('uses a scoped no-store GET and forwards cancellation', async () => {
    const fetch = vi.fn(async () => new Response(JSON.stringify(benchmarkReport(account))));
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    await getBenchmark(account, 'fixture', controller.signal);
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/simulations/accounts/fixture-account-1/benchmark?scope=fixture',
      { cache: 'no-store', signal: controller.signal },
    );
  });
  it('propagates HTTP and malformed-response failures without sample fallback', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{}', { status: 403 })),
    );
    await expect(getBenchmark(account, 'fixture')).rejects.toMatchObject({ status: 403 });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('not json')),
    );
    await expect(getBenchmark(account, 'fixture')).rejects.toThrow();
  });
  it('default test service explicitly supports not configured and rejects unknown reads', async () => {
    const service = accountService();
    const result = await service.fetch(
      '/api/v1/simulations/accounts/fixture-account-1/benchmark?scope=fixture',
    );
    expect(parseBenchmark(await result.json(), account, 'fixture').status).toBe('not_configured');
    expect(
      (await service.fetch('/api/v1/simulations/accounts/fixture-account-1/unknown?scope=fixture'))
        .status,
    ).toBe(404);
  });
});
