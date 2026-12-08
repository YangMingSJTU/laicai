import { afterEach, describe, expect, it, vi } from 'vitest';
import { accountFixture } from './accounts.test-support';
import {
  DecisionApiError,
  decisionError,
  getDecisions,
  parseDecisions,
  type DecisionHistory,
} from './decisions-api';
import { decisionHistory, decisionRecord } from './decisions.test-support';

afterEach(() => vi.unstubAllGlobals());
const account = accountFixture();
const valid = () => decisionHistory(account, [decisionRecord()]);
function pageRequest(first = valid()) {
  return {
    first,
    cursor: 'page-two',
    last: first.items[first.items.length - 1],
    seenIds: first.items.map((item) => item.id),
  };
}
describe('independent frozen decision history contract', () => {
  it('accepts no-trade receipts at the same financial revision and an empty history', () => {
    expect(parseDecisions(valid(), account, 'fixture').items[0].reason_code).toBe(
      'TARGET_ALREADY_MET',
    );
    expect(parseDecisions(decisionHistory(account), account, 'fixture').items).toEqual([]);
  });
  it.each(['TARGET_ALREADY_MET', 'CASH_RESERVE_LIMIT', 'BELOW_LOT_SIZE'] as const)(
    'preserves explicit no-order reason %s',
    (reason) => {
      const report = valid();
      report.items[0].reason_code = reason;
      expect(parseDecisions(report, account, 'fixture').items[0].reason_code).toBe(reason);
    },
  );
  it('accepts a later financial waterline without borrowing stale account balances', () => {
    const report = valid();
    report.watermarks.account_revision = 7;
    report.watermarks.state_hash = '9'.repeat(64);
    report.items[0].account_revision = 7;
    expect(parseDecisions(report, account, 'fixture').watermarks.account_revision).toBe(7);
  });
  it('accepts an original manual submit without manufacturing a registered observation or window', () => {
    const item = decisionRecord(0, 'submitted');
    item.source.registered_observation = null;
    item.window_id = null;
    expect(parseDecisions(decisionHistory(account, [item]), account, 'fixture').items[0]).toEqual(
      item,
    );
  });
  it.each([
    [
      'identity',
      (v: DecisionHistory) => {
        v.account_id = 'another';
      },
    ],
    [
      'mode',
      (v: DecisionHistory) => {
        Object.assign(v, { data_mode: 'real' });
      },
    ],
    [
      'currency',
      (v: DecisionHistory) => {
        v.currency = 'USD';
      },
    ],
    [
      'binding',
      (v: DecisionHistory) => {
        v.binding_hash = '0'.repeat(64);
      },
    ],
    [
      'missing context',
      (v: DecisionHistory) => {
        v.context = '';
      },
    ],
    [
      'large context',
      (v: DecisionHistory) => {
        v.context = 'a'.repeat(2049);
      },
    ],
    [
      'invalid context',
      (v: DecisionHistory) => {
        v.context = 'private?secret';
      },
    ],
    [
      'calendar date',
      (v: DecisionHistory) => {
        v.checked_at = '2026-02-30T12:00:00Z';
      },
    ],
    [
      'naive time',
      (v: DecisionHistory) => {
        v.checked_at = '2026-09-20T12:00:00';
      },
    ],
    [
      'hour 24',
      (v: DecisionHistory) => {
        v.checked_at = '2026-09-20T24:00:00Z';
      },
    ],
    [
      'bad zone',
      (v: DecisionHistory) => {
        v.checked_at = '2026-09-20T12:00:00+25:00';
      },
    ],
    [
      'unsafe count',
      (v: DecisionHistory) => {
        v.watermarks.receipt_sequence = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'negative revision',
      (v: DecisionHistory) => {
        v.watermarks.account_revision = -1;
      },
    ],
    [
      'bad fact id',
      (v: DecisionHistory) => {
        v.watermarks.last_fact_id = 'private';
      },
    ],
    [
      'bad state',
      (v: DecisionHistory) => {
        v.watermarks.state_hash = 'private';
      },
    ],
    [
      'bad record id',
      (v: DecisionHistory) => {
        v.items[0].id = 'private';
      },
    ],
    [
      'blocked is not consumed',
      (v: DecisionHistory) => {
        Object.assign(v.items[0], { kind: 'blocked' });
      },
    ],
    [
      'unknown no-order reason',
      (v: DecisionHistory) => {
        Object.assign(v.items[0], { reason_code: 'SIGNAL_NO_ORDER' });
      },
    ],
    [
      'no-trade with order',
      (v: DecisionHistory) => {
        v.items[0].order_id = 'unexpected-order';
      },
    ],
    [
      'no-trade no window',
      (v: DecisionHistory) => {
        v.items[0].window_id = null;
      },
    ],
    [
      'no-trade no registered',
      (v: DecisionHistory) => {
        v.items[0].source.registered_observation = null;
      },
    ],
    [
      'future consumption',
      (v: DecisionHistory) => {
        v.items[0].processed_at = '2026-09-21T12:00:00Z';
      },
    ],
    [
      'consumed before close',
      (v: DecisionHistory) => {
        v.items[0].processed_at = '2026-09-19T12:00:00Z';
      },
    ],
    [
      'revision above waterline',
      (v: DecisionHistory) => {
        v.items[0].account_revision = 4;
      },
    ],
    [
      'bad original snapshot',
      (v: DecisionHistory) => {
        v.items[0].source.snapshot_id = 'latest';
      },
    ],
    [
      'bad original calendar',
      (v: DecisionHistory) => {
        v.items[0].source.calendar_id = 'latest';
      },
    ],
    [
      'target greater than one',
      (v: DecisionHistory) => {
        v.items[0].source.target_weight = '1.1';
      },
    ],
    [
      'target not decimal string',
      (v: DecisionHistory) => {
        Object.assign(v.items[0].source, { target_weight: 0 });
      },
    ],
    [
      'future generated',
      (v: DecisionHistory) => {
        v.items[0].source.decision_generated_at = '2026-09-21T12:00:00Z';
      },
    ],
    [
      'future source',
      (v: DecisionHistory) => {
        v.items[0].source.source_observed_at = '2026-09-21T12:00:00Z';
      },
    ],
    [
      'future cutoff',
      (v: DecisionHistory) => {
        v.items[0].source.input_cutoff = '2026-09-21T12:00:00Z';
      },
    ],
    [
      'bad frozen hash',
      (v: DecisionHistory) => {
        v.items[0].source.registered_observation!.contract_hash = 'latest';
      },
    ],
    [
      'bad run',
      (v: DecisionHistory) => {
        v.items[0].source.registered_observation!.run_id = 'latest';
      },
    ],
    [
      'late registered',
      (v: DecisionHistory) => {
        v.items[0].source.registered_observation!.recorded_at = '2026-09-21T12:00:00Z';
      },
    ],
    [
      'expired registered',
      (v: DecisionHistory) => {
        v.items[0].source.registered_observation!.valid_until = v.items[0].processed_at;
      },
    ],
    [
      'zero attempt',
      (v: DecisionHistory) => {
        v.items[0].source.registered_observation!.attempt = 0;
      },
    ],
    [
      'unknown source field',
      (v: DecisionHistory) => {
        Object.assign(v.items[0].source, { raw_proof: 'private' });
      },
    ],
    [
      'unknown record field',
      (v: DecisionHistory) => {
        Object.assign(v.items[0], { raw_proof: 'private' });
      },
    ],
    [
      'unknown outer field',
      (v: DecisionHistory) => {
        Object.assign(v, { raw_proof: 'private' });
      },
    ],
    [
      'duplicate id',
      (v: DecisionHistory) => {
        v.items.push(structuredClone(v.items[0]));
      },
    ],
    [
      'too many rows',
      (v: DecisionHistory) => {
        v.items = Array.from({ length: 11 }, (_, i) => decisionRecord(i));
      },
    ],
    [
      'unsorted',
      (v: DecisionHistory) => {
        v.items = [decisionRecord(1), decisionRecord(0)];
      },
    ],
    [
      'empty nonterminal page',
      (v: DecisionHistory) => {
        v.items = [];
        v.next_cursor = 'next';
      },
    ],
    [
      'private cursor',
      (v: DecisionHistory) => {
        v.next_cursor = 'private?secret';
      },
    ],
  ] as const)('rejects %s', (_, change) => {
    const report = valid();
    change(report);
    expect(() => parseDecisions(report, account, 'fixture')).toThrow('DECISION_RESPONSE_INVALID');
  });
  it('requires submitted orders to have an order id and no no-trade reason', () => {
    const item = decisionRecord(0, 'submitted');
    item.order_id = null;
    expect(() => parseDecisions(decisionHistory(account, [item]), account, 'fixture')).toThrow();
    item.order_id = 'order';
    item.reason_code = 'TARGET_ALREADY_MET';
    expect(() => parseDecisions(decisionHistory(account, [item]), account, 'fixture')).toThrow();
  });
  it('compares microseconds rather than rounded milliseconds', () => {
    const report = valid();
    report.checked_at = '2026-09-20T08:01:00.000001Z';
    report.items[0].processed_at = '2026-09-20T08:01:00.000002Z';
    expect(() => parseDecisions(report, account, 'fixture')).toThrow();
  });
  it('requires the original source observation fingerprint, not a current label or URL', () => {
    const report = valid();
    report.items[0].source.observation_id = 'latest-observation';
    expect(() => parseDecisions(report, account, 'fixture')).toThrow('DECISION_RESPONSE_INVALID');
  });
  it('binds an empty financial prefix to a null fact waterline explicitly', () => {
    const report = decisionHistory(account);
    report.watermarks.account_revision = 0;
    expect(() => parseDecisions(report, account, 'fixture')).toThrow();
    report.watermarks.last_fact_id = null;
    expect(parseDecisions(report, account, 'fixture').items).toEqual([]);
  });
  it('appends only the same context and both exact waterlines regardless of JSON key order', () => {
    const first = valid();
    const next = decisionHistory(account, [decisionRecord(1)]);
    next.watermarks = {
      receipt_sequence: 1,
      state_hash: first.watermarks.state_hash,
      last_fact_id: first.watermarks.last_fact_id,
      account_revision: 3,
    };
    expect(parseDecisions(next, account, 'fixture', pageRequest(first)).items[0].id).toBe(
      next.items[0].id,
    );
  });
  it.each([
    'context',
    'account_revision',
    'last_fact_id',
    'state_hash',
    'receipt_sequence',
    'repeat',
    'reversed',
    'cursor',
    'future_in_batch',
  ] as const)('rejects mixed history: %s', (field) => {
    const first = valid();
    const next = decisionHistory(account, [decisionRecord(1)]);
    if (field === 'context') next.context = 'different';
    else if (field === 'account_revision') next.watermarks.account_revision++;
    else if (field === 'last_fact_id') next.watermarks.last_fact_id = 'f'.repeat(64);
    else if (field === 'state_hash') next.watermarks.state_hash = 'f'.repeat(64);
    else if (field === 'receipt_sequence') next.watermarks.receipt_sequence++;
    else if (field === 'repeat') next.items = [first.items[0]];
    else if (field === 'reversed') {
      next.items = [decisionRecord(-1)];
      next.checked_at = '2026-09-22T12:00:00Z';
    } else if (field === 'cursor') next.next_cursor = 'page-two';
    else {
      next.items[0].processed_at = '2026-09-20T13:00:00Z';
      next.checked_at = '2026-09-20T14:00:00Z';
      next.items[0].source.registered_observation!.valid_until = '2026-09-20T15:00:00Z';
    }
    expect(() => parseDecisions(next, account, 'fixture', pageRequest(first))).toThrow(
      'DECISION_HISTORY_CONTEXT_MISMATCH',
    );
  });
  it('does not freeze the current schedule with paginated history', () => {
    const first = valid();
    const next = decisionHistory(account, [decisionRecord(1)]);
    next.checked_at = '2026-09-20T13:00:00Z';
    expect(parseDecisions(next, account, 'fixture', pageRequest(first)).checked_at).toBe(
      next.checked_at,
    );
  });
});
describe('live decision schedule boundary', () => {
  function scheduled() {
    const report = valid();
    report.current_schedule = {
      id: '6'.repeat(64),
      epoch: '7'.repeat(64),
      status: 'waiting',
      reason_code: null,
      successor_reason_code: null,
      decision_close: '2026-09-21T08:00:00Z',
      window_start: '2026-09-21T08:30:00Z',
      window_end: '2026-09-22T00:00:00Z',
      opens_at: '2026-09-22T01:30:00Z',
      execution_closes_at: '2026-09-22T07:00:00Z',
      last_checked_at: null,
      next_check_at: '2026-09-21T08:30:00Z',
      order_id: null,
    };
    return report;
  }
  it.each([
    'waiting',
    'waiting_input',
    'submitted',
    'no_trade',
    'missed',
    'blocked',
    'superseded',
    'coverage_missing',
  ] as const)(
    'accepts explicit persisted current schedule %s without treating it as a consumed history item',
    (status) => {
      const report = scheduled();
      report.current_schedule!.status = status;
      if (status === 'submitted') report.current_schedule!.order_id = 'original-order';
      expect(parseDecisions(report, account, 'fixture').items).toHaveLength(1);
    },
  );
  it.each([
    'id',
    'epoch',
    'status',
    'reason',
    'successor',
    'reversed',
    'equal',
    'future_check',
    'bad_check',
    'unexpected_order',
    'extra',
  ] as const)(
    'rejects malformed live schedule %s without borrowing its state for frozen history',
    (field) => {
      const report = scheduled();
      const schedule = report.current_schedule!;
      if (field === 'id') schedule.id = 'bad';
      else if (field === 'epoch') schedule.epoch = 'bad';
      else if (field === 'status') Object.assign(schedule, { status: 'online' });
      else if (field === 'reason') schedule.reason_code = 'private://secret';
      else if (field === 'successor') schedule.successor_reason_code = 'private://secret';
      else if (field === 'reversed') schedule.window_start = '2026-09-23T12:00:00Z';
      else if (field === 'equal') schedule.execution_closes_at = schedule.opens_at;
      else if (field === 'future_check') schedule.last_checked_at = '2026-09-23T12:00:00Z';
      else if (field === 'bad_check') schedule.next_check_at = '2026-09-23';
      else if (field === 'unexpected_order') schedule.order_id = 'bad';
      else Object.assign(schedule, { raw_proof: 'private' });
      expect(() => parseDecisions(report, account, 'fixture')).toThrow('DECISION_RESPONSE_INVALID');
    },
  );
});
describe('decision history HTTP boundary', () => {
  it('uses a no-store, GET-only independently paged request with abort signal', async () => {
    const fetcher = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(valid())));
    vi.stubGlobal('fetch', fetcher);
    const signal = new AbortController().signal;
    await getDecisions(account, 'fixture', signal);
    expect(fetcher).toHaveBeenCalledWith(
      '/api/v1/simulations/accounts/fixture-account-1/decisions?scope=fixture&limit=10',
      expect.objectContaining({
        signal,
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      }),
    );
  });
  it('passes only the opaque cursor, never a client revision or financial proof', async () => {
    const first = valid();
    const next = decisionHistory(account, [decisionRecord(1)]);
    const fetcher = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(next)));
    vi.stubGlobal('fetch', fetcher);
    await getDecisions(account, 'fixture', undefined, pageRequest(first));
    expect(String(fetcher.mock.calls[0][0])).toContain('cursor=page-two');
    expect(String(fetcher.mock.calls[0][0])).not.toContain('revision');
  });
  it('never probes a cross-mode or mislabelled account', async () => {
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    await expect(getDecisions(account, 'real')).rejects.toThrow('DECISION_SCOPE_MISMATCH');
    await expect(
      getDecisions({ ...account, instrument_id: 'XSHG:510300' }, 'fixture'),
    ).rejects.toThrow();
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('reads the matching real history through the original no-store GET only', async () => {
    const real = { ...account, data_mode: 'real' as const, instrument_id: 'XSHG:510300' };
    const history = { ...decisionHistory(real, []), data_mode: 'real' as const };
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(history)));
    vi.stubGlobal('fetch', fetcher);
    await expect(getDecisions(real, 'real')).resolves.toEqual(history);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith(
      `/api/v1/simulations/accounts/${real.id}/decisions?scope=real&limit=10`,
      expect.objectContaining({ cache: 'no-store', headers: { Accept: 'application/json' } }),
    );
    expect(fetcher.mock.calls[0][1]).not.toHaveProperty('body');
  });
  it('rejects a fixture response returned to a matching real read rather than relabelling it', async () => {
    const real = { ...account, data_mode: 'real' as const, instrument_id: 'XSHG:510300' };
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(valid())));
    vi.stubGlobal('fetch', fetcher);
    await expect(getDecisions(real, 'real')).rejects.toThrow('DECISION_RESPONSE_INVALID');
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it.each([403, 404, 409, 422, 503])(
    'does not expose server bodies for HTTP %i',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        async () =>
          new Response(
            JSON.stringify({
              detail: { code: 'PRIVATE_SECRET', message: 'postgresql://password' },
            }),
            { status },
          ),
      );
      await expect(getDecisions(account, 'fixture')).rejects.toThrow('DECISION_REQUEST_FAILED');
    },
  );
  it('retains only recognized cursor errors', async () => {
    vi.stubGlobal(
      'fetch',
      async () =>
        new Response(JSON.stringify({ detail: { code: 'INVALID_DECISION_CURSOR' } }), {
          status: 422,
        }),
    );
    await expect(getDecisions(account, 'fixture')).rejects.toThrow('INVALID_DECISION_CURSOR');
  });
  it('rejects an invalid JSON response', async () => {
    vi.stubGlobal('fetch', async () => new Response('private secret'));
    await expect(getDecisions(account, 'fixture')).rejects.toThrow('DECISION_RESPONSE_INVALID');
  });
  it('propagates cancellation instead of turning it into a product failure', async () => {
    const error = new DOMException('aborted', 'AbortError');
    vi.stubGlobal('fetch', async () => {
      throw error;
    });
    await expect(getDecisions(account, 'fixture')).rejects.toBe(error);
  });
  it('renders only curated error guidance', () => {
    expect(decisionError(new Error('postgresql://secret'))).not.toContain('secret');
    expect(decisionError(new DecisionApiError('DECISION_RESPONSE_INVALID'))).toContain(
      '未展示不可信',
    );
  });
});
