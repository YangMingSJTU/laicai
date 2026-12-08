import { afterEach, describe, expect, it, vi } from 'vitest';
import { FUND_PROFILE_ID } from './fund-profile-api';
import {
  getFundProfileRefresh,
  parseFundProfileRefresh,
  type FundProfileRefresh,
} from './fund-profile-refresh-api';
import { fundProfileRefreshFixture } from './fund-profile-refresh.test-support';

afterEach(() => vi.unstubAllGlobals());
describe('strict independent reported-profile refresh contract', () => {
  it.each([
    'disabled',
    'not_recorded',
    'in_progress',
    'unconfirmed',
    'scheduled',
    'retry_wait',
    'overdue',
  ] as const)('accepts exact %s without deriving source success from scan completion', (state) => {
    const value = fundProfileRefreshFixture(state);
    expect(parseFundProfileRefresh(value, FUND_PROFILE_ID)).toBe(value);
    expect(Object.keys(value)).toHaveLength(14);
  });
  it('accepts disabled with no record and preserves a previous successful check when disabled', () => {
    const empty = fundProfileRefreshFixture('not_recorded');
    empty.collection_enabled = false;
    empty.state = 'disabled';
    expect(parseFundProfileRefresh(empty, FUND_PROFILE_ID)).toBe(empty);
    expect(
      parseFundProfileRefresh(fundProfileRefreshFixture('disabled'), FUND_PROFILE_ID)
        .last_success_at,
    ).not.toBeNull();
  });
  it.each([1, 2, 3, 4, 5, 6])(
    'checks exact bounded exponential retry schedule at count %i',
    (count) => {
      const value = fundProfileRefreshFixture('retry_wait');
      value.consecutive_failures = count;
      value.next_attempt_at = new Date(
        Date.parse(value.last_attempt_at!) + Math.min(15 * 2 ** (count - 1), 360) * 60_000,
      ).toISOString();
      expect(parseFundProfileRefresh(value, FUND_PROFILE_ID)).toBe(value);
    },
  );
  it.each([0, 1, 2, 3, 4, 5, 6])(
    'does not count the unfinished current attempt as failure at prior count %i',
    (count) => {
      const value = fundProfileRefreshFixture('in_progress');
      value.consecutive_failures = count;
      value.next_attempt_at = new Date(
        Date.parse(value.last_attempt_at!) +
          Math.min(15 * 2 ** (Math.min(count + 1, 6) - 1), 360) * 60_000,
      ).toISOString();
      expect(parseFundProfileRefresh(value, FUND_PROFILE_ID)).toBe(value);
      value.next_attempt_at = new Date(Date.parse(value.next_attempt_at) + 1).toISOString();
      expect(() => parseFundProfileRefresh(value, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    },
  );
  it('preserves published versus unchanged success and clips expiry at exact schedule boundary', () => {
    const value = fundProfileRefreshFixture();
    value.outcome = 'published';
    value.reason_code = 'PROFILE_REFRESH_PUBLISHED';
    value.checked_at = '2026-10-20T01:00:00.000001Z';
    value.expires_at = value.next_attempt_at!;
    expect(parseFundProfileRefresh(value, FUND_PROFILE_ID)).toBe(value);
    value.checked_at = value.next_attempt_at!;
    value.state = 'overdue';
    value.expires_at = '2026-10-20T01:01:30Z';
    expect(parseFundProfileRefresh(value, FUND_PROFILE_ID)).toBe(value);
  });
  it('clips a running reading at its 90s deadline, but a disabled reading retains the fixed 60s lifetime', () => {
    const value = fundProfileRefreshFixture('in_progress');
    value.checked_at = '2026-10-19T14:00:30Z';
    value.expires_at = '2026-10-19T14:01:00Z';
    expect(parseFundProfileRefresh(value, FUND_PROFILE_ID)).toBe(value);
    value.collection_enabled = false;
    value.state = 'disabled';
    value.expires_at = '2026-10-19T14:01:30Z';
    expect(parseFundProfileRefresh(value, FUND_PROFILE_ID)).toBe(value);
  });
  const mutations: [string, (v: FundProfileRefresh) => void][] = [
    ['extra secret', (v) => Object.assign(v, { private: 'PRIVATE' })],
    [
      'missing key',
      (v) => {
        Reflect.deleteProperty(v, 'snapshot_id');
      },
    ],
    ['old contract', (v) => Object.assign(v, { contract: 'worker-scan/v1' })],
    ['wrong subject', (v) => Object.assign(v, { instrument_id: 'XSHG:510301' })],
    ['unknown state', (v) => Object.assign(v, { state: 'healthy' })],
    ['enabled coercion', (v) => Object.assign(v, { collection_enabled: 'true' })],
    ['failure coercion', (v) => Object.assign(v, { consecutive_failures: '0' })],
    ['failure boolean', (v) => Object.assign(v, { consecutive_failures: false })],
    [
      'failure fractional',
      (v) => {
        v.consecutive_failures = 0.1;
      },
    ],
    [
      'failure negative',
      (v) => {
        v.consecutive_failures = -1;
      },
    ],
    [
      'failure unbounded',
      (v) => {
        v.consecutive_failures = 7;
      },
    ],
    ['outcome array', (v) => Object.assign(v, { outcome: ['unchanged'] })],
    ['unknown reason', (v) => Object.assign(v, { reason_code: 'PRIVATE' })],
    [
      'snapshot uppercase',
      (v) => {
        v.snapshot_id = 'A'.repeat(64);
      },
    ],
    [
      'snapshot without success',
      (v) => {
        v.last_success_at = null;
      },
    ],
    [
      'success without snapshot',
      (v) => {
        v.snapshot_id = null;
      },
    ],
    [
      'future attempt',
      (v) => {
        v.last_attempt_at = '2026-10-19T14:00:00.000001Z';
      },
    ],
    [
      'finish before attempt',
      (v) => {
        v.last_finished_at = '2026-10-19T12:59:59Z';
      },
    ],
    [
      'future finish',
      (v) => {
        v.last_finished_at = v.last_success_at = '2026-10-19T14:00:00.000001Z';
      },
    ],
    [
      'false published reason',
      (v) => {
        v.reason_code = 'PROFILE_REFRESH_PUBLISHED';
      },
    ],
    [
      'success differs from finish',
      (v) => {
        v.last_success_at = '2026-10-19T13:00:29.999999Z';
      },
    ],
    [
      'success has failures',
      (v) => {
        v.consecutive_failures = 1;
      },
    ],
    [
      'next omitted',
      (v) => {
        v.next_attempt_at = null;
      },
    ],
    [
      'next not 12h after success',
      (v) => {
        v.next_attempt_at = '2026-10-20T01:00:29.999999Z';
      },
    ],
    [
      'disabled is presented scheduled',
      (v) => {
        v.collection_enabled = false;
      },
    ],
    [
      'scheduled is presented successful collection',
      (v) => Object.assign(v, { state: 'published' }),
    ],
    [
      'past schedule labelled scheduled',
      (v) => {
        v.checked_at = '2026-10-20T01:00:30Z';
        v.expires_at = '2026-10-20T01:01:30Z';
      },
    ],
    [
      'expiry extended',
      (v) => {
        v.expires_at = '2026-10-19T14:01:00.000001Z';
      },
    ],
    [
      'expiry arbitrarily short',
      (v) => {
        v.expires_at = '2026-10-19T14:00:59Z';
      },
    ],
    [
      'date before epoch',
      (v) => {
        v.checked_at = '1969-12-31T23:59:59Z';
      },
    ],
  ];
  it.each(mutations)('rejects %s', (_, mutate) => {
    const value = fundProfileRefreshFixture();
    mutate(value);
    expect(() => parseFundProfileRefresh(value, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
  });
  it.each([
    'checked_at',
    'expires_at',
    'last_attempt_at',
    'last_finished_at',
    'last_success_at',
    'next_attempt_at',
  ] as const)('requires strict UTC and microsecond precision for %s', (field) => {
    for (const time of [
      '2026-02-30T14:00:00Z',
      '2026-10-19T24:00:00Z',
      '2026-10-19T14:00:00.1234567Z',
      '2026-10-19T14:00:00+08:00',
      '2026-10-19T14:00:00',
      1,
      [],
    ]) {
      const value = fundProfileRefreshFixture();
      Object.assign(value, { [field]: time });
      expect(() => parseFundProfileRefresh(value, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    }
  });
  it.each([
    'last_finished_at',
    'last_success_at',
    'next_attempt_at',
    'outcome',
    'reason_code',
    'snapshot_id',
  ] as const)('never permits residual %s without an attempt', (field) => {
    const value = fundProfileRefreshFixture('not_recorded');
    Object.assign(value, { [field]: fundProfileRefreshFixture()[field] });
    expect(() => parseFundProfileRefresh(value, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
  });
  it('rejects false failure, unfinished success, post-attempt success and arbitrary retry clock', () => {
    for (const mutate of [
      (v: FundProfileRefresh) => {
        v.consecutive_failures = 0;
      },
      (v: FundProfileRefresh) => {
        v.last_finished_at = null;
      },
      (v: FundProfileRefresh) => {
        v.reason_code = 'PROFILE_REFRESH_UNCHANGED';
      },
      (v: FundProfileRefresh) => {
        v.last_success_at = '2026-10-19T13:57:00.000001Z';
      },
      (v: FundProfileRefresh) => {
        v.next_attempt_at = '2026-10-19T14:12:00.000001Z';
      },
    ]) {
      const value = fundProfileRefreshFixture('retry_wait');
      mutate(value);
      expect(() => parseFundProfileRefresh(value, FUND_PROFILE_ID)).toThrow('INVALID_RESPONSE');
    }
  });
  it.each(['TEST:PROFILE', 'XSHG:510301', '', '../profile-refresh'])(
    'rejects %s before network access',
    async (id) => {
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      expect(() => parseFundProfileRefresh(fundProfileRefreshFixture(), id)).toThrow(
        'INVALID_RESPONSE',
      );
      await expect(getFundProfileRefresh(id)).rejects.toThrow('INVALID_OPTIONS');
      expect(fetch).not.toHaveBeenCalled();
    },
  );
});
describe('read-only refresh GET', () => {
  it('uses no query, no cache and bounds monotonic lifetime by request start', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(1000),
      signal = new AbortController().signal;
    const fetch = vi.fn(async () => {
      clock.mockReturnValue(3000);
      return new Response(JSON.stringify(fundProfileRefreshFixture()));
    });
    vi.stubGlobal('fetch', fetch);
    const reading = await getFundProfileRefresh(FUND_PROFILE_ID, signal);
    expect(reading.expiresAtMonotonic - performance.now()).toBe(58000);
    expect(fetch).toHaveBeenCalledWith('/api/v1/instruments/XSHG%3A510300/profile-refresh', {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    });
    clock.mockRestore();
  });
  it.each([403, 404, 422, 503])('discards private %i error text', async (status) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('PRIVATE', { status })),
    );
    await expect(getFundProfileRefresh(FUND_PROFILE_ID)).rejects.toMatchObject({
      code: 'UNAVAILABLE',
      status,
      message: 'UNAVAILABLE',
    });
  });
  it('rejects malformed JSON and late success after abort', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('PRIVATE')),
    );
    await expect(getFundProfileRefresh(FUND_PROFILE_ID)).rejects.toThrow('INVALID_RESPONSE');
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return new Response(JSON.stringify(fundProfileRefreshFixture()));
      }),
    );
    await expect(getFundProfileRefresh(FUND_PROFILE_ID, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
