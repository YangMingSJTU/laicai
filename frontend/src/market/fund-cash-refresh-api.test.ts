import { afterEach, describe, expect, it, vi } from 'vitest';
import { FUND_CASH_YIELD_ID } from './fund-cash-yield-api';
import {
  FundCashRefreshApiError,
  getFundCashRefresh,
  parseFundCashRefresh,
} from './fund-cash-refresh-api';
import { fundCashRecoveryFixture, fundCashRefreshFixture } from './fund-cash-refresh.test-support';
import type { FundCashRefresh } from './fund-cash-refresh-api';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const parse = (value: unknown) => parseFundCashRefresh(value, FUND_CASH_YIELD_ID);
describe('closed fund cash refresh schedule', () => {
  it('admits only the complete v2 public envelope, not the old HTTP shape', () => {
    const value = {
      ...fundCashRefreshFixture(),
      contract: 'fund-cash-refresh/v2',
      current_attempt_id: null,
      recovery: null,
    };
    expect(parse(value)).toBe(value);
    const legacy = { ...value, contract: 'fund-cash-refresh/v1' } as Record<string, unknown>;
    delete legacy.current_attempt_id;
    delete legacy.recovery;
    expect(() => parse(legacy)).toThrow('INVALID_RESPONSE');
  });
  it.each([
    'disabled',
    'not_recorded',
    'in_progress',
    'unconfirmed',
    'scheduled',
    'retry_wait',
    'overdue',
  ] as const)('admits %s without changing its original clocks', (state) => {
    const value = fundCashRefreshFixture(state),
      before = structuredClone(value);
    expect(parse(value)).toBe(value);
    expect(value).toEqual(before);
  });
  it.each([1, 2, 3, 4, 5, 6])('backs off failure %i from completion, not start', (count) => {
    const value = fundCashRefreshFixture('retry_wait');
    value.consecutive_failures = count;
    value.next_attempt_at = new Date(
      Date.parse(value.last_finished_at!) + Math.min(15 * 2 ** (count - 1), 360) * 60000,
    ).toISOString();
    expect(parse(value)).toBe(value);
    value.next_attempt_at = new Date(
      Date.parse(value.last_attempt_at!) + Math.min(15 * 2 ** (count - 1), 360) * 60000,
    ).toISOString();
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it.each(['published', 'unchanged'] as const)(
    'schedules %s strictly after the 16:05 UTC boundary',
    (outcome) => {
      for (const [finished, next] of [
        ['2026-10-23T16:04:59.999999Z', '2026-10-23T16:05:00Z'],
        ['2026-10-23T16:05:00Z', '2026-10-24T16:05:00Z'],
        ['2026-10-24T16:05:00.000001+00:00', '2026-10-25T16:05:00Z'],
      ]) {
        const value = fundCashRefreshFixture();
        Object.assign(value, {
          last_attempt_at: finished,
          last_finished_at: finished,
          last_success_at: finished,
          next_attempt_at: next,
          checked_at: finished,
          expires_at: new Date(
            Math.min(Date.parse(finished) + 60000, Date.parse(next)),
          ).toISOString(),
          outcome,
          reason_code:
            outcome === 'published' ? 'FUND_CASH_REFRESH_PUBLISHED' : 'FUND_CASH_REFRESH_UNCHANGED',
        });
        // Preserve sub-millisecond precision in the first boundary's shortened TTL.
        if (finished.endsWith('000001+00:00')) value.expires_at = '2026-10-24T16:06:00.000001Z';
        expect(parse(value)).toBe(value);
      }
    },
  );
  it('keeps unresolved attempts held indefinitely, including after their former retry time', () => {
    const value = fundCashRefreshFixture('unconfirmed');
    value.checked_at = '2026-11-30T06:00:00Z';
    value.expires_at = '2026-11-30T06:01:00Z';
    expect(parse(value).next_attempt_at).toBeNull();
    value.next_attempt_at = '2026-11-30T07:00:00Z';
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it('projects the exact 90-second boundary, not the expiry of a retry plan', () => {
    const value = fundCashRefreshFixture('in_progress');
    Object.assign(value, {
      checked_at: '2026-10-23T06:00:39.999999Z',
      expires_at: '2026-10-23T06:00:40Z',
    });
    expect(parse(value).state).toBe('in_progress');
    Object.assign(value, {
      checked_at: '2026-10-23T06:00:40Z',
      expires_at: '2026-10-23T06:01:40Z',
      state: 'unconfirmed',
    });
    expect(parse(value).state).toBe('unconfirmed');
  });
  it('clamps scheduled TTL to its own next plan and keeps disabled TTL independent', () => {
    const value = fundCashRefreshFixture();
    Object.assign(value, {
      checked_at: '2026-10-23T16:04:45Z',
      expires_at: '2026-10-23T16:05:00Z',
    });
    expect(parse(value)).toBe(value);
    Object.assign(value, {
      collection_enabled: false,
      state: 'disabled',
      expires_at: '2026-10-23T16:05:45Z',
    });
    expect(parse(value)).toBe(value);
  });
  it('admits an initial failed or pending attempt with genuinely unknown source IDs', () => {
    for (const state of ['retry_wait', 'in_progress'] as const) {
      const value = fundCashRefreshFixture(state);
      Object.assign(value, { last_success_at: null, snapshot_id: null, receipt_id: null });
      expect(parse(value)).toBe(value);
    }
  });
  const bad: [string, (v: Record<string, unknown>) => void][] = [
    [
      'extra',
      (v) => {
        v.private = 'PRIVATE';
      },
    ],
    [
      'missing receipt',
      (v) => {
        delete v.receipt_id;
      },
    ],
    [
      'other contract',
      (v) => {
        v.contract = 'fund-profile-refresh/v1';
      },
    ],
    [
      'other identity',
      (v) => {
        v.instrument_id = 'TEST:CASH';
      },
    ],
    [
      'bool integer',
      (v) => {
        v.collection_enabled = 1;
      },
    ],
    [
      'counter bool',
      (v) => {
        v.consecutive_failures = true;
      },
    ],
    [
      'counter fraction',
      (v) => {
        v.consecutive_failures = 1.5;
      },
    ],
    [
      'counter negative',
      (v) => {
        v.consecutive_failures = -1;
      },
    ],
    [
      'counter overflow',
      (v) => {
        v.consecutive_failures = 7;
      },
    ],
    [
      'unknown state',
      (v) => {
        v.state = 'healthy';
      },
    ],
    [
      'unknown outcome',
      (v) => {
        v.outcome = 'returned';
      },
    ],
    [
      'unknown reason',
      (v) => {
        v.reason_code = 'PRIVATE';
      },
    ],
    [
      'receipt orphan',
      (v) => {
        v.receipt_id = null;
      },
    ],
    [
      'snapshot orphan',
      (v) => {
        v.snapshot_id = null;
      },
    ],
    [
      'bad receipt',
      (v) => {
        v.receipt_id = 'B'.repeat(64);
      },
    ],
    [
      'bad snapshot',
      (v) => {
        v.snapshot_id = 'a'.repeat(63);
      },
    ],
    [
      'future attempt',
      (v) => {
        v.last_attempt_at = '2026-10-24T00:00:00Z';
      },
    ],
    [
      'future finish',
      (v) => {
        v.last_finished_at = '2026-10-24T00:00:00Z';
      },
    ],
    [
      'future success',
      (v) => {
        v.last_success_at = '2026-10-24T00:00:00Z';
      },
    ],
    [
      'reversed finish',
      (v) => {
        v.last_finished_at = '2026-10-23T04:59:59Z';
      },
    ],
    [
      'wrong success',
      (v) => {
        v.last_success_at = '2026-10-23T05:00:29Z';
      },
    ],
    [
      'wrong reason',
      (v) => {
        v.reason_code = 'FUND_CASH_REFRESH_PUBLISHED';
      },
    ],
    [
      'wrong next day',
      (v) => {
        v.next_attempt_at = '2026-10-24T16:05:00Z';
      },
    ],
    [
      'wrong next minute',
      (v) => {
        v.next_attempt_at = '2026-10-23T16:06:00Z';
      },
    ],
    [
      'success failures',
      (v) => {
        v.consecutive_failures = 1;
      },
    ],
    [
      'null outcome',
      (v) => {
        v.outcome = null;
      },
    ],
    [
      'null reason',
      (v) => {
        v.reason_code = null;
      },
    ],
    [
      'null next',
      (v) => {
        v.next_attempt_at = null;
      },
    ],
    [
      'null attempt',
      (v) => {
        v.last_attempt_at = null;
      },
    ],
    [
      'zero TTL',
      (v) => {
        v.expires_at = v.checked_at;
      },
    ],
    [
      'over TTL',
      (v) => {
        v.expires_at = '2026-10-23T06:01:00.000001Z';
      },
    ],
    [
      'short arbitrary TTL',
      (v) => {
        v.expires_at = '2026-10-23T06:00:30Z';
      },
    ],
    [
      'old clock',
      (v) => {
        v.checked_at = '1969-12-31T23:59:59Z';
      },
    ],
    [
      'bad calendar clock',
      (v) => {
        v.checked_at = '2026-02-30T06:00:00Z';
      },
    ],
    [
      'non UTC',
      (v) => {
        v.checked_at = '2026-10-23T14:00:00+08:00';
      },
    ],
    [
      '7 digit clock',
      (v) => {
        v.checked_at = '2026-10-23T06:00:00.0000001Z';
      },
    ],
  ];
  it.each(bad)('rejects %s without fallback or private text', (_, mutate) => {
    const value = fundCashRefreshFixture();
    mutate(value as unknown as Record<string, unknown>);
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it.each([null, [], '', 0, true])('rejects non-record %j', (value) =>
    expect(() => parse(value)).toThrow('INVALID_RESPONSE'),
  );
  it.each([
    { field: 'snapshot_id', suffix: '\n' },
    { field: 'snapshot_id', suffix: '\r\n' },
    { field: 'receipt_id', suffix: '\n' },
    { field: 'receipt_id', suffix: '\r\n' },
  ] as const)('rejects trailing line breaks in $field/$suffix', ({ field, suffix }) => {
    const value = fundCashRefreshFixture();
    value[field] += suffix;
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it.each(['TEST:CASH', '', '../fund-cash-refresh'])(
    'rejects unsupported %s before HTTP',
    async (id) => {
      const fetcher = vi.fn();
      vi.stubGlobal('fetch', fetcher);
      expect(() => parseFundCashRefresh(fundCashRefreshFixture(), id)).toThrow('INVALID_RESPONSE');
      await expect(getFundCashRefresh(id)).rejects.toMatchObject({
        code: 'INVALID_OPTIONS',
        status: 422,
      });
      expect(fetcher).not.toHaveBeenCalled();
    },
  );
});
describe('independent persisted recovery plan admission', () => {
  it.each(['scheduled', 'due', 'consumed'] as const)(
    'admits %s without rewriting old clocks',
    (state) => {
      const value = fundCashRecoveryFixture(state),
        before = structuredClone(value);
      expect(parse(value)).toBe(value);
      expect(value).toEqual(before);
      expect(value.next_attempt_at).toBeNull();
    },
  );
  it.each([true, false])(
    'clips the future recovery transition even when collection_enabled=%s',
    (enabled) => {
      const value = fundCashRecoveryFixture();
      Object.assign(value, {
        checked_at: '2026-10-23T16:04:59.999999Z',
        expires_at: '2026-10-23T16:05:00Z',
        collection_enabled: enabled,
        state: enabled ? 'unconfirmed' : 'disabled',
      });
      expect(parse(value)).toBe(value);
      value.expires_at = '2026-10-23T16:05:59.999999Z';
      expect(() => parse(value)).toThrow('INVALID_RESPONSE');
      Object.assign(value, {
        checked_at: '2026-10-23T16:05:00Z',
        expires_at: '2026-10-23T16:06:00Z',
      });
      value.recovery!.state = 'due';
      expect(parse(value)).toBe(value);
    },
  );
  it('retains the consumed request after a distinct later ordinary attempt', () => {
    const value = fundCashRecoveryFixture('consumed');
    Object.assign(value, {
      current_attempt_id: '4'.repeat(32),
      last_attempt_at: '2026-10-23T05:59:30Z',
      expires_at: '2026-10-23T06:01:00Z',
    });
    expect(parse(value)).toBe(value);
    value.current_attempt_id = value.recovery!.new_attempt_id;
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it('keeps the new completed result separate from the original unknown', () => {
    const value = fundCashRecoveryFixture('consumed');
    Object.assign(value, {
      last_finished_at: '2026-10-23T05:59:30Z',
      last_success_at: '2026-10-23T05:59:30Z',
      next_attempt_at: '2026-10-23T16:05:00Z',
      outcome: 'unchanged',
      reason_code: 'FUND_CASH_REFRESH_UNCHANGED',
      state: 'scheduled',
      expires_at: '2026-10-23T06:01:00Z',
    });
    expect(parse(value)).toBe(value);
  });
  const bad: [string, (v: FundCashRefresh) => void][] = [
    [
      'missing recovery',
      (v) => {
        delete (v as Partial<FundCashRefresh>).recovery;
      },
    ],
    [
      'missing current ID',
      (v) => {
        delete (v as Partial<FundCashRefresh>).current_attempt_id;
      },
    ],
    [
      'null current ID',
      (v) => {
        v.current_attempt_id = null;
      },
    ],
    [
      'uppercase current ID',
      (v) => {
        v.current_attempt_id = 'A'.repeat(32);
      },
    ],
    [
      'short current ID',
      (v) => {
        v.current_attempt_id = 'a'.repeat(31);
      },
    ],
    [
      'suffixed current ID',
      (v) => {
        v.current_attempt_id += '\n';
      },
    ],
    [
      'different current ID',
      (v) => {
        v.current_attempt_id = 'f'.repeat(32);
      },
    ],
    [
      'array recovery',
      (v) => {
        Object.assign(v, { recovery: [] });
      },
    ],
    [
      'string recovery',
      (v) => {
        Object.assign(v, { recovery: 'PRIVATE' });
      },
    ],
    [
      'extra private key',
      (v) => {
        Object.assign(v.recovery!, { guard: 'PRIVATE' });
      },
    ],
    [
      'missing nested key',
      (v) => {
        delete (v.recovery as Partial<NonNullable<FundCashRefresh['recovery']>>).request_id;
      },
    ],
    [
      'other nested contract',
      (v) => {
        Object.assign(v.recovery!, { contract: 'fund-cash-recovery/v1' });
      },
    ],
    [
      'unknown nested state',
      (v) => {
        Object.assign(v.recovery!, { state: 'ready' });
      },
    ],
    [
      'wrong nested state',
      (v) => {
        v.recovery!.state = 'due';
      },
    ],
    [
      'uppercase request',
      (v) => {
        v.recovery!.request_id = 'A'.repeat(32);
      },
    ],
    [
      'suffixed original ID',
      (v) => {
        v.recovery!.original_attempt_id += '\r\n';
      },
    ],
    [
      'different original clock',
      (v) => {
        v.recovery!.original_attempt_at = '2026-10-22T05:40:00.000001Z';
      },
    ],
    [
      'approval before original',
      (v) => {
        v.recovery!.approved_at = '2026-10-21T05:50:00Z';
      },
    ],
    [
      'future approval',
      (v) => {
        v.recovery!.approved_at = '2026-10-23T06:00:00.000001Z';
      },
    ],
    [
      'non UTC approval',
      (v) => {
        v.recovery!.approved_at = '2026-10-23T13:50:00+08:00';
      },
    ],
    [
      'impossible original date',
      (v) => {
        v.recovery!.original_attempt_at = '2026-02-30T05:40:00Z';
      },
    ],
    [
      'excess precision',
      (v) => {
        v.recovery!.approved_at = '2026-10-23T05:50:00.0000001Z';
      },
    ],
    [
      'wrong future plan',
      (v) => {
        v.recovery!.next_attempt_at = '2026-10-24T16:05:00Z';
      },
    ],
    [
      'orphan consume clock',
      (v) => {
        v.recovery!.consumed_at = '2026-10-23T05:59:00Z';
      },
    ],
    [
      'orphan new ID',
      (v) => {
        v.recovery!.new_attempt_id = '3'.repeat(32);
      },
    ],
    [
      'relabels original result',
      (v) => {
        Object.assign(v, { outcome: 'unchanged' });
      },
    ],
    [
      'reuses top schedule',
      (v) => {
        v.next_attempt_at = v.recovery!.next_attempt_at;
      },
    ],
  ];
  it.each(bad)('rejects %s', (_, mutate) => {
    const value = fundCashRecoveryFixture();
    mutate(value);
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it.each([
    [
      'missing consumption',
      (v: FundCashRefresh) => {
        v.recovery!.consumed_at = null;
      },
    ],
    [
      'missing new ID',
      (v: FundCashRefresh) => {
        v.recovery!.new_attempt_id = null;
      },
    ],
    [
      'same old/new ID',
      (v: FundCashRefresh) => {
        v.recovery!.new_attempt_id = v.recovery!.original_attempt_id;
      },
    ],
    [
      'original reused as current',
      (v: FundCashRefresh) => {
        v.current_attempt_id = v.recovery!.original_attempt_id;
      },
    ],
    [
      'other current at consumption',
      (v: FundCashRefresh) => {
        v.current_attempt_id = '4'.repeat(32);
      },
    ],
    [
      'consume before plan',
      (v: FundCashRefresh) => {
        v.recovery!.consumed_at = '2026-10-22T16:04:59Z';
      },
    ],
    [
      'consume after check',
      (v: FundCashRefresh) => {
        v.recovery!.consumed_at = '2026-10-23T06:00:00.000001Z';
      },
    ],
    [
      'current before consume',
      (v: FundCashRefresh) => {
        v.recovery!.consumed_at = '2026-10-23T05:59:11Z';
      },
    ],
  ] as const)('rejects consumed %s', (_, mutate) => {
    const value = fundCashRecoveryFixture('consumed');
    mutate(value);
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
  it('rejects an attempt ID without a record while permitting old record IDs to remain unknown', () => {
    const empty = fundCashRefreshFixture('not_recorded');
    empty.current_attempt_id = '1'.repeat(32);
    expect(() => parse(empty)).toThrow('INVALID_RESPONSE');
    expect(parse(fundCashRefreshFixture()).current_attempt_id).toBeNull();
  });
});
describe('independent GET-only bounded status transport', () => {
  it('uses only the exact no-store status GET and accounts for body transport time', async () => {
    const value = fundCashRefreshFixture();
    let mono = 1000;
    vi.spyOn(performance, 'now').mockImplementation(() => mono);
    vi.spyOn(Date, 'now').mockImplementation(() => Date.parse(value.checked_at) + mono - 1000);
    const fetcher = vi.fn(async () => {
      mono += 250;
      return new Response(JSON.stringify(value));
    });
    vi.stubGlobal('fetch', fetcher);
    const signal = new AbortController().signal;
    const reading = await getFundCashRefresh(FUND_CASH_YIELD_ID, signal);
    expect(reading.response).toEqual(value);
    expect(reading.expiresAtMonotonic).toBeLessThanOrEqual(61000);
    expect(reading.expiresAtMonotonic).toBeGreaterThan(60000);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/instruments/XSHG%3A510300/fund-cash-refresh',
      { method: 'GET', cache: 'no-store', headers: { Accept: 'application/json' }, signal },
    );
  });
  it.each([403, 404, 503])(
    'keeps non-success %i static and does not decode its private body',
    async (status) => {
      const text = vi.fn();
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => ({ ok: false, status, text })),
      );
      await expect(getFundCashRefresh(FUND_CASH_YIELD_ID)).rejects.toEqual(
        new FundCashRefreshApiError('UNAVAILABLE', status),
      );
      expect(text).not.toHaveBeenCalled();
    },
  );
  it.each(['not JSON', '{"private":"PRIVATE"}', ' '.repeat(16385)])(
    'rejects invalid or oversized successful bodies',
    async (body) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response(body)),
      );
      await expect(getFundCashRefresh(FUND_CASH_YIELD_ID)).rejects.toThrow('INVALID_RESPONSE');
    },
  );
  it('rejects checked clocks in the future and gives expired bodies no fresh lifetime', async () => {
    const value = fundCashRefreshFixture();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(value))),
    );
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse(value.checked_at) - 1);
    await expect(getFundCashRefresh(FUND_CASH_YIELD_ID)).rejects.toThrow('INVALID_RESPONSE');
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse(value.expires_at) + 1);
    const reading = await getFundCashRefresh(FUND_CASH_YIELD_ID);
    expect(reading.expiresAtMonotonic).toBeLessThanOrEqual(performance.now());
  });
  it('never admits a cancelled late body', async () => {
    const controller = new AbortController();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        controller.abort();
        return new Response(JSON.stringify(fundCashRefreshFixture()));
      }),
    );
    await expect(getFundCashRefresh(FUND_CASH_YIELD_ID, controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
