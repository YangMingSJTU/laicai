import { afterEach, describe, expect, it, vi } from 'vitest';
import { testAttention } from './alerts.test-support';
import {
  ALERT_COVERAGE,
  ALERT_REASONS,
  AlertsApiError,
  alertsError,
  getAlerts,
  parseAlertsPage,
  type AlertsPage,
  type SystemAlert,
} from './alerts-api';

const originalFetch = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
const warningReasons = new Set([
  'LEASE_EXPIRED',
  'SOURCE_TEMPORARILY_UNAVAILABLE',
  'INPUT_NOT_READY',
  'RESEARCH_DISABLED',
  'INSTANCE_REVISION_CHANGED',
]);
function record(index = 0, overrides: Partial<SystemAlert> = {}): SystemAlert {
  return {
    id: (1000 - index).toString(16).padStart(64, '0'),
    kind: 'market_research',
    object_id: 'a1234567-1234-1234-1234-123456789abc',
    instrument_id: 'TEST:abc123',
    occurred_at: new Date(Date.UTC(2026, 9, 11, 15, 0, 0) - index * 1000).toISOString(),
    severity: 'warning',
    state: 'active',
    reason_code: 'SOURCE_TEMPORARILY_UNAVAILABLE',
    message: '行情来源暂时不可用',
    suggested_action: '查看来源状态并等待下一次自动重试。',
    attempt: 1,
    source_status: 'retry_wait',
    recovery: null,
    confirmation: null,
    account_job: null,
    comparison_job: null,
    prediction: null,
    decision_window: null,
    ...overrides,
  };
}
function page(items = [record()], overrides: Partial<AlertsPage> = {}): AlertsPage {
  return {
    scope: 'fixture',
    checked_at: '2026-10-11T16:00:00Z',
    coverage: [...ALERT_COVERAGE],
    counts: {
      active: items.filter((x) => x.state === 'active').length,
      recovered: items.filter((x) => x.state === 'recovered').length,
      closed: items.filter((x) => x.state === 'closed').length,
      waiting: items.filter((x) => x.state === 'waiting').length,
    },
    attention: testAttention(items, overrides.counts),
    filtered_count: items.length,
    items,
    next_cursor: null,
    ...overrides,
  };
}
function recovered(): SystemAlert {
  return record(0, {
    state: 'recovered',
    source_status: 'succeeded',
    recovery: {
      occurred_at: '2026-10-11T15:30:00Z',
      attempt: 2,
      message: '同一任务后续尝试已成功。',
    },
  });
}
function confirmation(overrides: Partial<SystemAlert> = {}): SystemAlert {
  return record(0, {
    kind: 'order_confirmation',
    state: 'waiting',
    severity: 'info',
    reason_code: 'CONFIRMATION_WAITING_EVIDENCE',
    source_status: 'waiting_evidence',
    confirmation: {
      account_id: 'b1234567-1234-1234-1234-123456789abc',
      account_role: 'strategy',
      order_id: 'a'.repeat(64),
      due_at: '2026-10-11T14:59:00Z',
      next_attempt_at: '2026-10-11T17:00:00Z',
    },
    ...overrides,
  });
}
function accountJob(
  kind: 'corporate_action' | 'account_valuation' = 'corporate_action',
  overrides: Partial<SystemAlert> = {},
): SystemAlert {
  return record(0, {
    kind,
    state: 'active',
    severity: 'error',
    reason_code: 'ACCOUNT_JOB_BLOCKED',
    source_status: 'blocked',
    attempt: null,
    account_job: {
      account_id: 'a1234567-1234-1234-1234-123456789abc',
      account_role: 'strategy',
      currency: 'CNY',
      current_revision: 7,
      last_seen_revision: 5,
      next_check_at: '2026-10-11T16:15:00Z',
    },
    ...overrides,
  });
}
function comparison(overrides: Partial<SystemAlert> = {}): SystemAlert {
  const head = {
    current_revision: 9,
    last_seen_revision: 7,
    current_valuation_sequence: 14,
    last_seen_valuation_sequence: 12,
    valuation_checked_at: '2026-10-11T15:30:00Z',
  };
  return record(0, {
    kind: 'account_comparison',
    state: 'waiting',
    severity: 'info',
    reason_code: 'COMPARISON_WAITING_INPUT',
    source_status: 'blocked',
    attempt: null,
    comparison_job: {
      account_id: 'a1234567-1234-1234-1234-123456789abc',
      currency: 'CNY',
      next_check_at: '2026-10-11T17:00:00Z',
      strategy: { ...head },
      benchmark: { ...head },
    },
    ...overrides,
  });
}
function prediction(overrides: Partial<SystemAlert> = {}): SystemAlert {
  return record(0, {
    kind: 'prediction_maturity',
    state: 'waiting',
    severity: 'info',
    reason_code: 'PREDICTION_EVALUATION_PENDING',
    source_status: 'awaiting_evaluation',
    attempt: null,
    prediction: {
      prediction_id: 'c'.repeat(64),
      release_id: 'a1234567-1234-1234-1234-123456789abc',
      prediction_kind: 'formal',
      matures_at: '2026-10-11T14:00:00Z',
      evaluation: null,
      issue: null,
      revision_recovery: null,
    },
    ...overrides,
  });
}
function predictionIssue(status: 'missing' | 'anomalous' = 'missing'): SystemAlert {
  const item = prediction({
    state: status === 'missing' ? 'waiting' : 'active',
    severity: status === 'missing' ? 'info' : 'error',
    source_status: status,
    reason_code:
      status === 'missing' ? 'PREDICTION_EVIDENCE_MISSING' : 'PREDICTION_EVALUATION_ANOMALOUS',
  });
  const reference = {
    evaluation_id: 'd'.repeat(64),
    version: 1,
    status,
    recorded_at: item.occurred_at,
  };
  item.prediction!.evaluation = { ...reference, evaluated_at: '2026-10-11T14:30:00Z' };
  item.prediction!.issue = reference;
  return item;
}
function predictionRevision(status: 'missing' | 'anomalous' = 'missing'): SystemAlert {
  const item = predictionIssue(status);
  item.state = 'recovered';
  item.source_status = 'evaluated';
  const reference = { evaluation_id: 'e'.repeat(64), version: 2, recorded_at: item.occurred_at };
  item.prediction!.evaluation = {
    ...reference,
    status: 'evaluated',
    evaluated_at: item.occurred_at,
  };
  item.prediction!.revision_recovery = reference;
  return item;
}
function decisionWindow(
  reason_code: SystemAlert['reason_code'] = 'DECISION_WAITING_INPUT',
): SystemAlert {
  const overdue = reason_code === 'DECISION_WINDOW_OVERDUE';
  const missed = reason_code === 'DECISION_WINDOW_MISSED';
  const successor = reason_code === 'DECISION_NEXT_COVERAGE_MISSING';
  return record(0, {
    kind: 'decision_window',
    reason_code,
    state: reason_code === 'DECISION_WAITING_INPUT' ? 'waiting' : 'active',
    severity:
      reason_code === 'DECISION_WAITING_INPUT'
        ? 'info'
        : overdue || successor
          ? 'warning'
          : 'error',
    source_status: missed ? 'missed' : successor ? 'no_trade' : 'waiting_input',
    occurred_at: overdue ? '2026-10-11T15:30:00Z' : '2026-10-11T15:00:00Z',
    attempt: null,
    decision_window: {
      account_id: 'a1234567-1234-1234-1234-123456789abc',
      window_id: 'a'.repeat(64),
      resume_fact_id: 'b'.repeat(64),
      release_id: 'c1234567-1234-1234-1234-123456789abc',
      decision_close: '2026-10-11T14:00:00Z',
      window_start: '2026-10-11T14:30:00Z',
      window_end: '2026-10-11T15:30:00Z',
      opens_at: '2026-10-11T16:00:00Z',
      execution_closes_at: '2026-10-11T20:00:00Z',
      last_checked_at: '2026-10-11T15:00:00Z',
      next_check_at: missed || successor ? null : '2026-10-11T15:15:00Z',
      successor_missing: successor,
    },
  });
}
function continuation() {
  const first = page(
    Array.from({ length: 20 }, (_, i) => record(i)),
    {
      counts: { active: 21, recovered: 0, closed: 0, waiting: 0 },
      filtered_count: 21,
      next_cursor: 'cGFnZS0y',
    },
  );
  return {
    first,
    cursor: first.next_cursor!,
    previous: first.items.at(-1)!,
    seenIds: first.items.map((x) => x.id),
  };
}
describe('strict background alerts contract', () => {
  it('accepts empty covered history without implying whole-system health', () => {
    expect(parseAlertsPage(page([]), 'fixture', 'active').items).toEqual([]);
  });
  it.each(ALERT_COVERAGE)('accepts covered kind %s', (kind) => {
    expect(
      parseAlertsPage(
        page([
          kind === 'order_confirmation'
            ? confirmation()
            : kind === 'corporate_action' || kind === 'account_valuation'
              ? accountJob(kind)
              : kind === 'account_comparison'
                ? comparison()
                : kind === 'prediction_maturity'
                  ? prediction()
                  : kind === 'decision_window'
                    ? decisionWindow()
                    : record(0, { kind }),
        ]),
        'fixture',
        'active',
      ).items[0].kind,
    ).toBe(kind);
  });
  it.each(ALERT_REASONS)('accepts controlled reason and severity %s', (reason_code) => {
    const item =
      reason_code === 'CONFIRMATION_WAITING_EVIDENCE'
        ? confirmation()
        : reason_code === 'ACCOUNT_JOB_BLOCKED'
          ? accountJob()
          : reason_code === 'ACCOUNT_JOB_WAITING_INPUT'
            ? accountJob('account_valuation', { state: 'waiting', severity: 'info', reason_code })
            : reason_code === 'COMPARISON_WAITING_INPUT'
              ? comparison()
              : reason_code === 'COMPARISON_CHECK_BLOCKED'
                ? comparison({
                    state: 'active',
                    severity: 'error',
                    reason_code,
                    source_status: 'blocked',
                  })
                : reason_code === 'PREDICTION_EVALUATION_PENDING'
                  ? prediction()
                  : reason_code === 'PREDICTION_EVIDENCE_MISSING'
                    ? predictionIssue()
                    : reason_code === 'PREDICTION_EVALUATION_ANOMALOUS'
                      ? predictionIssue('anomalous')
                      : reason_code.startsWith('DECISION_')
                        ? decisionWindow(reason_code)
                        : record(0, {
                            reason_code,
                            severity: warningReasons.has(reason_code) ? 'warning' : 'error',
                          });
    expect(
      parseAlertsPage(page([item]), 'fixture', item.source_status === 'missed' ? 'all' : 'active')
        .items[0],
    ).toEqual(item);
  });
  it.each(['TEST:012abc.def', 'TEST:abc-def_012', 'VEN_UE:abc.Def'])(
    'accepts normative mixed-case symbol %s in its own scope',
    (instrument_id) => {
      const scope = instrument_id.startsWith('TEST:') ? 'fixture' : 'real';
      expect(
        parseAlertsPage(page([record(0, { instrument_id })], { scope }), scope, 'active').items[0]
          .instrument_id,
      ).toBe(instrument_id);
    },
  );
  it('accepts missing backtest identity but does not manufacture an instrument', () => {
    expect(
      parseAlertsPage(
        page([record(0, { kind: 'backtest', instrument_id: null })]),
        'fixture',
        'active',
      ).items[0].instrument_id,
    ).toBeNull();
  });
  it('retains recovered proof and distinguishes cancellation from recovery', () => {
    const items = [
      recovered(),
      record(1, { state: 'closed', source_status: 'cancelled', attempt: null }),
    ];
    expect(parseAlertsPage(page(items), 'fixture', 'all').items).toEqual(items);
  });
  it('allows active succeeded records with incomplete success evidence', () => {
    expect(
      parseAlertsPage(page([record(0, { source_status: 'succeeded' })]), 'fixture', 'active')
        .items[0].state,
    ).toBe('active');
  });
  const badPages: [string, (v: AlertsPage) => void][] = [
    ['extra top field', (v) => Object.assign(v, { environment: 'private' })],
    ['missing field', (v) => Reflect.deleteProperty(v, 'scope')],
    [
      'wrong scope',
      (v) => {
        v.scope = 'real';
      },
    ],
    [
      'naive time',
      (v) => {
        v.checked_at = '2026-10-11T16:00:00';
      },
    ],
    [
      'invalid calendar',
      (v) => {
        v.checked_at = '2026-02-30T16:00:00Z';
      },
    ],
    [
      'hour 24',
      (v) => {
        v.checked_at = '2026-10-11T24:00:00Z';
      },
    ],
    [
      'invalid zone',
      (v) => {
        v.checked_at = '2026-10-11T16:00:00+24:00';
      },
    ],
    [
      'excess precision',
      (v) => {
        v.checked_at = '2026-10-11T16:00:00.0000001Z';
      },
    ],
    [
      'coverage order',
      (v) => {
        v.coverage.reverse();
      },
    ],
    [
      'missing coverage',
      (v) => {
        v.coverage.pop();
      },
    ],
    [
      'negative count',
      (v) => {
        v.counts.closed = -1;
      },
    ],
    [
      'unsafe total',
      (v) => {
        v.counts.closed = Number.MAX_SAFE_INTEGER;
      },
    ],
    ['extra count', (v) => Object.assign(v.counts, { other: 0 })],
    [
      'wrong filtered total',
      (v) => {
        v.filtered_count = 2;
      },
    ],
    [
      'missing remaining cursor',
      (v) => {
        v.counts.active = 21;
        v.filtered_count = 21;
      },
    ],
    [
      'unexpected cursor at end',
      (v) => {
        v.next_cursor = 'cGFnZS0y';
      },
    ],
    [
      'cursor padding',
      (v) => {
        v.next_cursor = 'cA==';
      },
    ],
    [
      'noncanonical cursor',
      (v) => {
        v.next_cursor = 'cB';
      },
    ],
    [
      'impossible cursor length',
      (v) => {
        v.next_cursor = 'a';
      },
    ],
    [
      'oversized cursor',
      (v) => {
        v.next_cursor = 'a'.repeat(2049);
      },
    ],
    ['extra item field', (v) => Object.assign(v.items[0], { request_json: 'private' })],
    [
      'invalid hash',
      (v) => {
        v.items[0].id = 'private';
      },
    ],
    [
      'invalid run id',
      (v) => {
        v.items[0].object_id = 'not-a-uuid';
      },
    ],
    ['uncovered task', (v) => Object.assign(v.items[0], { kind: 'prediction' })],
    [
      'missing research identity',
      (v) => {
        v.items[0].instrument_id = null;
      },
    ],
    [
      'scope cross-contamination',
      (v) => {
        v.items[0].instrument_id = 'SH:510300';
      },
    ],
    [
      'oversized symbol',
      (v) => {
        v.items[0].instrument_id = 'TEST:' + 'a'.repeat(48);
      },
    ],
    [
      'malformed venue',
      (v) => {
        v.items[0].instrument_id = '1TEST:abc';
      },
    ],
    [
      'future incident',
      (v) => {
        v.items[0].occurred_at = '2026-10-11T16:00:00.000001Z';
      },
    ],
    ['uncontrolled reason', (v) => Object.assign(v.items[0], { reason_code: 'PRIVATE_ERROR' })],
    [
      'incorrect severity',
      (v) => {
        v.items[0].severity = 'error';
      },
    ],
    [
      'blank message',
      (v) => {
        v.items[0].message = ' ';
      },
    ],
    [
      'long message',
      (v) => {
        v.items[0].message = '文'.repeat(301);
      },
    ],
    [
      'control characters',
      (v) => {
        v.items[0].message = '文\n文';
      },
    ],
    [
      'long action',
      (v) => {
        v.items[0].suggested_action = '文'.repeat(501);
      },
    ],
    [
      'zero attempt',
      (v) => {
        v.items[0].attempt = 0;
      },
    ],
    [
      'unknown source status',
      (v) => {
        v.items[0].source_status = 'private';
      },
    ],
    [
      'cancelled remains active',
      (v) => {
        v.items[0].source_status = 'cancelled';
      },
    ],
    [
      'closed without cancellation',
      (v) => {
        v.items[0].state = 'closed';
      },
    ],
    [
      'recovered in active filter',
      (v) => {
        v.items[0] = recovered();
      },
    ],
  ];
  it.each(badPages)('rejects %s', (_name, change) => {
    const value = page();
    change(value);
    expect(() => parseAlertsPage(value, 'fixture', 'active')).toThrow('INVALID_RESPONSE');
  });
  it.each([
    [
      'missing proof',
      (v: SystemAlert) => {
        v.recovery = null;
      },
    ],
    [
      'run-level recovery',
      (v: SystemAlert) => {
        v.attempt = null;
      },
    ],
    [
      'unsuccessful source',
      (v: SystemAlert) => {
        v.source_status = 'failed';
      },
    ],
    [
      'same attempt',
      (v: SystemAlert) => {
        v.recovery!.attempt = 1;
      },
    ],
    [
      'same time',
      (v: SystemAlert) => {
        v.recovery!.occurred_at = v.occurred_at;
      },
    ],
    [
      'future recovery',
      (v: SystemAlert) => {
        v.recovery!.occurred_at = '2026-10-11T16:00:00.000001Z';
      },
    ],
    ['extra proof', (v: SystemAlert) => Object.assign(v.recovery!, { private: 'private' })],
  ] as const)('rejects invalid recovery: %s', (_name, change) => {
    const item = recovered();
    change(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it('orders sub-millisecond events exactly and uses descending id as a tie-break', () => {
    const items = [
      record(0, { occurred_at: '2026-10-11T15:00:00.000002Z' }),
      record(1, { occurred_at: '2026-10-11T15:00:00.000001Z' }),
    ];
    expect(parseAlertsPage(page(items), 'fixture', 'active').items).toEqual(items);
    expect(() => parseAlertsPage(page([...items].reverse()), 'fixture', 'active')).toThrow();
    items[1].occurred_at = items[0].occurred_at;
    expect(parseAlertsPage(page(items), 'fixture', 'active').items).toEqual(items);
    expect(() => parseAlertsPage(page([...items].reverse()), 'fixture', 'active')).toThrow();
  });
  it('rejects duplicate IDs and count/state contradictions', () => {
    expect(() => parseAlertsPage(page([record(), record()]), 'fixture', 'active')).toThrow();
    expect(() =>
      parseAlertsPage(
        page([recovered()], { counts: { active: 1, recovered: 0, closed: 0, waiting: 0 } }),
        'fixture',
        'all',
      ),
    ).toThrow();
  });
  it('appends a canonical fixed-context page regardless of JSON count-key order', () => {
    const request = continuation();
    const next = page([record(20)], {
      counts: { closed: 0, recovered: 0, active: 21, waiting: 0 },
      filtered_count: 21,
    });
    expect(parseAlertsPage(next, 'fixture', 'active', 20, request).items).toEqual(next.items);
  });
  it.each([
    [
      'changed time',
      (v: AlertsPage) => {
        v.checked_at = '2026-10-11T16:00:01Z';
      },
    ],
    [
      'changed counts',
      (v: AlertsPage) => {
        v.counts.closed = 1;
      },
    ],
    [
      'repeated id',
      (v: AlertsPage) => {
        v.items[0] = record(1);
      },
    ],
    [
      'backward boundary',
      (v: AlertsPage) => {
        v.items[0] = record(-1);
      },
    ],
    [
      'reused cursor',
      (v: AlertsPage) => {
        v.next_cursor = 'cGFnZS0y';
      },
    ],
  ] as const)('rejects cross-page %s', (_name, change) => {
    const next = page([record(20)], {
      counts: { active: 21, recovered: 0, closed: 0, waiting: 0 },
      filtered_count: 21,
    });
    change(next);
    expect(() => parseAlertsPage(next, 'fixture', 'active', 20, continuation())).toThrow(
      'INVALID_RESPONSE',
    );
  });
});

describe('strict confirmation alert isolation and waiting counts', () => {
  it('includes normal evidence waiting in the open filter without calling it a failure', () => {
    const value = page([confirmation(), record(1)]);
    expect(value.counts).toEqual({ active: 1, waiting: 1, recovered: 0, closed: 0 });
    expect(parseAlertsPage(value, 'fixture', 'active').filtered_count).toBe(2);
  });
  it('retains a future retry plan without treating it as a completed execution', () => {
    expect(
      parseAlertsPage(page([confirmation()]), 'fixture', 'active').items[0].confirmation!
        .next_attempt_at,
    ).toBe('2026-10-11T17:00:00Z');
  });
  it.each(['strategy', 'benchmark'] as const)(
    'keeps a %s role linked to the visible strategy account',
    (account_role) => {
      const item = confirmation();
      item.confirmation!.account_role = account_role;
      expect(
        parseAlertsPage(page([item]), 'fixture', 'active').items[0].confirmation!.account_id,
      ).toBe('b1234567-1234-1234-1234-123456789abc');
    },
  );
  it.each([
    'waiting',
    'retry_wait',
    'waiting_evidence',
    'queued',
    'running',
    'succeeded',
    'failed',
  ])('accepts controlled fault source %s with the exact plan matrix', (source_status) => {
    const item = confirmation({
      state: 'active',
      severity: 'error',
      reason_code: 'PROCESSING_FAILED',
      source_status,
    });
    if (!['waiting', 'retry_wait', 'waiting_evidence'].includes(source_status))
      item.confirmation!.next_attempt_at = null;
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0].source_status).toBe(
      source_status,
    );
  });
  const changes: [string, (item: SystemAlert) => void][] = [
    [
      'missing binding',
      (v) => {
        v.confirmation = null;
      },
    ],
    [
      'missing binding field',
      (v) => {
        Reflect.deleteProperty(v.confirmation!, 'order_id');
      },
    ],
    [
      'extra private field',
      (v) => {
        Object.assign(v.confirmation!, { hidden_account_id: 'secret' });
      },
    ],
    [
      'invalid account',
      (v) => {
        v.confirmation!.account_id = 'private-account';
      },
    ],
    [
      'invalid role',
      (v) => {
        Object.assign(v.confirmation!, { account_role: 'hidden' });
      },
    ],
    [
      'invalid order',
      (v) => {
        v.confirmation!.order_id = 'A'.repeat(64);
      },
    ],
    [
      'future due by microsecond',
      (v) => {
        v.confirmation!.due_at = '2026-10-11T15:00:00.000001Z';
      },
    ],
    [
      'naive due',
      (v) => {
        v.confirmation!.due_at = '2026-10-11T14:59:00';
      },
    ],
    [
      'missing retry plan',
      (v) => {
        v.confirmation!.next_attempt_at = null;
      },
    ],
    [
      'past plan by microsecond',
      (v) => {
        v.confirmation!.next_attempt_at = '2026-10-11T14:59:59.999999Z';
      },
    ],
    [
      'waiting warning',
      (v) => {
        v.severity = 'warning';
      },
    ],
    [
      'waiting without check attempt',
      (v) => {
        v.attempt = null;
      },
    ],
    [
      'waiting failure reason',
      (v) => {
        v.reason_code = 'PROCESSING_FAILED';
        v.severity = 'error';
      },
    ],
    [
      'waiting active reason',
      (v) => {
        v.state = 'active';
      },
    ],
    [
      'waiting queued',
      (v) => {
        v.source_status = 'queued';
        v.confirmation!.next_attempt_at = null;
      },
    ],
    [
      'waiting fake recovery',
      (v) => {
        v.recovery = recovered().recovery;
      },
    ],
    [
      'closed confirmation',
      (v) => {
        v.state = 'closed';
        v.source_status = 'cancelled';
      },
    ],
    [
      'unknown confirmation',
      (v) => {
        v.source_status = 'unknown';
      },
    ],
    [
      'missed confirmation',
      (v) => {
        v.source_status = 'missed';
      },
    ],
    [
      'blocked confirmation',
      (v) => {
        v.source_status = 'blocked';
      },
    ],
    [
      'wrong-scope identity',
      (v) => {
        v.instrument_id = 'XSHG:510300';
      },
    ],
  ];
  it.each(changes)('rejects %s without publishing partial data', (_, mutate) => {
    const item = confirmation();
    mutate(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it.each(['queued', 'running', 'succeeded', 'failed'])('rejects a plan on %s', (source_status) => {
    const item = confirmation({
      state: 'active',
      severity: 'error',
      reason_code: 'PROCESSING_FAILED',
      source_status,
    });
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it.each(['waiting', 'waiting_evidence'])('does not widen old kinds to %s', (source_status) => {
    expect(() => parseAlertsPage(page([record(0, { source_status })]), 'fixture', 'all')).toThrow(
      'INVALID_RESPONSE',
    );
  });
  it('requires null confirmation for all old kinds', () => {
    for (const kind of ALERT_COVERAGE.filter((kind) => kind !== 'order_confirmation')) {
      expect(() =>
        parseAlertsPage(
          page([record(0, { kind, confirmation: confirmation().confirmation })]),
          'fixture',
          'all',
        ),
      ).toThrow('INVALID_RESPONSE');
    }
  });
  it('retains genuine later recovery while requiring terminal plan null', () => {
    const item = {
      ...recovered(),
      kind: 'order_confirmation' as const,
      confirmation: { ...confirmation().confirmation!, next_attempt_at: null },
    };
    expect(parseAlertsPage(page([item]), 'fixture', 'all').items[0].recovery!.attempt).toBe(2);
    item.confirmation.next_attempt_at = '2026-10-11T17:00:00Z' as unknown as null;
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it('requires exact waiting counts and freezes them across pagination', () => {
    const value = page([confirmation()]);
    Reflect.deleteProperty(value.counts, 'waiting');
    expect(() => parseAlertsPage(value, 'fixture', 'active')).toThrow('INVALID_RESPONSE');
    const request = continuation();
    const next = page([record(20)], {
      counts: { active: 20, recovered: 0, closed: 0, waiting: 1 },
      filtered_count: 21,
    });
    expect(() => parseAlertsPage(next, 'fixture', 'active', 20, request)).toThrow(
      'INVALID_RESPONSE',
    );
  });
  it('uses a static exact-isolation error rather than showing server text or falling back', () => {
    expect(alertsError(new AlertsApiError('ALERTS_FIXTURE_ISOLATION_REQUIRED', 403))).toContain(
      '独立测试数据库',
    );
  });
});

describe('strict current account-job diagnostic contract', () => {
  it.each(['corporate_action', 'account_valuation'] as const)(
    'accepts current %s diagnostics without attempts or recovery',
    (kind) => {
      const item = accountJob(kind);
      expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0]).toEqual(item);
      const waiting = accountJob(kind, {
        state: 'waiting',
        severity: 'info',
        reason_code: 'ACCOUNT_JOB_WAITING_INPUT',
      });
      expect(parseAlertsPage(page([waiting]), 'fixture', 'active').counts.waiting).toBe(1);
    },
  );
  it('accepts incomplete only for valuation, including normal input waiting', () => {
    const item = accountJob('account_valuation', {
      source_status: 'incomplete',
      state: 'waiting',
      severity: 'info',
      reason_code: 'ACCOUNT_JOB_WAITING_INPUT',
    });
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0].source_status).toBe(
      'incomplete',
    );
    item.state = 'active';
    item.severity = 'error';
    item.reason_code = 'ACCOUNT_JOB_BLOCKED';
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0].state).toBe('active');
    item.kind = 'corporate_action';
    expect(() => parseAlertsPage(page([item]), 'fixture', 'active')).toThrow('INVALID_RESPONSE');
  });
  it.each(['strategy', 'benchmark'] as const)(
    'retains %s revision identity and links only the visible owner',
    (account_role) => {
      const item = accountJob();
      item.account_job!.account_role = account_role;
      expect(
        parseAlertsPage(page([item]), 'fixture', 'active').items[0].account_job!.account_id,
      ).toBe(item.object_id);
    },
  );
  it('supports real canonical identity without reading fixture objects into real scope', () => {
    const item = accountJob('account_valuation', { instrument_id: 'XSHG:510300' });
    expect(parseAlertsPage(page([item], { scope: 'real' }), 'real', 'active').items[0]).toEqual(
      item,
    );
    expect(() => parseAlertsPage(page([item]), 'fixture', 'active')).toThrow('INVALID_RESPONSE');
  });
  it('accepts safe revision endpoints, zero and the next UTC microsecond', () => {
    const item = accountJob();
    item.account_job!.current_revision = Number.MAX_SAFE_INTEGER;
    item.account_job!.last_seen_revision = 0;
    item.account_job!.next_check_at = '2026-10-11T15:00:00.000001+00:00';
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0]).toEqual(item);
  });
  const invalidJobs: [string, (item: SystemAlert) => void][] = [
    [
      'missing job',
      (v) => {
        v.account_job = null;
      },
    ],
    [
      'extra job field',
      (v) => {
        Object.assign(v.account_job!, { token: 'private' });
      },
    ],
    [
      'missing job field',
      (v) => {
        Reflect.deleteProperty(v.account_job!, 'currency');
      },
    ],
    [
      'noncanonical owner',
      (v) => {
        v.account_job!.account_id = 'visible-owner';
      },
    ],
    [
      'different owner',
      (v) => {
        v.account_job!.account_id = 'b1234567-1234-1234-1234-123456789abc';
      },
    ],
    [
      'invalid role',
      (v) => {
        Object.assign(v.account_job!, { account_role: 'hidden' });
      },
    ],
    [
      'lowercase currency',
      (v) => {
        v.account_job!.currency = 'cny';
      },
    ],
    [
      'short currency',
      (v) => {
        v.account_job!.currency = 'CN';
      },
    ],
    [
      'long currency',
      (v) => {
        v.account_job!.currency = 'ABCDEFGHI';
      },
    ],
    [
      'currency punctuation',
      (v) => {
        v.account_job!.currency = 'CNY/USD';
      },
    ],
    [
      'unsafe revision',
      (v) => {
        v.account_job!.current_revision = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'negative revision',
      (v) => {
        v.account_job!.current_revision = -1;
      },
    ],
    [
      'fraction revision',
      (v) => {
        v.account_job!.last_seen_revision = 1.5;
      },
    ],
    [
      'negative last revision',
      (v) => {
        v.account_job!.last_seen_revision = -1;
      },
    ],
    [
      'last revision beyond current',
      (v) => {
        v.account_job!.last_seen_revision = 8;
      },
    ],
    [
      'next same instant',
      (v) => {
        v.account_job!.next_check_at = v.occurred_at;
      },
    ],
    [
      'next previous microsecond',
      (v) => {
        v.account_job!.next_check_at = '2026-10-11T14:59:59.999999Z';
      },
    ],
    [
      'next naive',
      (v) => {
        v.account_job!.next_check_at = '2026-10-11T16:15:00';
      },
    ],
    [
      'next non-UTC offset',
      (v) => {
        v.account_job!.next_check_at = '2026-10-12T00:15:00+08:00';
      },
    ],
    [
      'next invalid calendar',
      (v) => {
        v.account_job!.next_check_at = '2026-02-30T16:15:00Z';
      },
    ],
    [
      'fake attempt',
      (v) => {
        v.attempt = 1;
      },
    ],
    [
      'fake recovery',
      (v) => {
        v.recovery = recovered().recovery;
      },
    ],
    [
      'confirmation attached',
      (v) => {
        v.confirmation = confirmation().confirmation;
      },
    ],
    [
      'active info',
      (v) => {
        v.severity = 'info';
      },
    ],
    [
      'active input reason',
      (v) => {
        v.reason_code = 'ACCOUNT_JOB_WAITING_INPUT';
        v.severity = 'info';
      },
    ],
    [
      'waiting blocked reason',
      (v) => {
        v.state = 'waiting';
      },
    ],
    [
      'cancelled',
      (v) => {
        v.state = 'closed';
        v.source_status = 'cancelled';
      },
    ],
    [
      'fake recovered',
      (v) => {
        v.state = 'recovered';
        v.source_status = 'succeeded';
      },
    ],
    [
      'ready',
      (v) => {
        v.source_status = 'ready';
      },
    ],
    [
      'waiting status',
      (v) => {
        v.source_status = 'waiting';
      },
    ],
    [
      'unknown',
      (v) => {
        v.source_status = 'unknown';
      },
    ],
  ];
  it.each(invalidJobs)('rejects %s without inventing a usable diagnostic', (_, mutate) => {
    const item = accountJob();
    mutate(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it('requires an exact null account_job on the old four kinds', () => {
    for (const item of [
      record(),
      record(0, { kind: 'registered_observation' }),
      record(0, { kind: 'backtest' }),
      confirmation(),
    ]) {
      item.account_job = accountJob().account_job;
      expect(() => parseAlertsPage(page([item]), 'fixture', 'active')).toThrow('INVALID_RESPONSE');
    }
  });
  it('does not widen old task kinds to account diagnostic reasons or incomplete status', () => {
    for (const reason_code of ['ACCOUNT_JOB_BLOCKED', 'ACCOUNT_JOB_WAITING_INPUT'] as const) {
      const item = record(0, {
        reason_code,
        severity: reason_code === 'ACCOUNT_JOB_BLOCKED' ? 'error' : 'info',
      });
      expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
    }
    expect(() =>
      parseAlertsPage(page([record(0, { source_status: 'incomplete' })]), 'fixture', 'all'),
    ).toThrow('INVALID_RESPONSE');
  });
});

describe('comparison current dual-head diagnostics', () => {
  it('accepts complete independent heads and later valuation checks without calling them included', () => {
    const item = comparison();
    item.comparison_job!.benchmark.valuation_checked_at = null;
    item.comparison_job!.strategy.valuation_checked_at = '2026-10-11T15:00:00.000001Z';
    item.comparison_job!.strategy.current_revision = Number.MAX_SAFE_INTEGER;
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0]).toEqual(item);
  });
  it.each(['blocked', 'incomplete'])('accepts explicit comparison failure %s', (source_status) => {
    const item = comparison({
      state: 'active',
      severity: 'error',
      source_status,
      reason_code: 'COMPARISON_CHECK_BLOCKED',
    });
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0]).toEqual(item);
  });
  const mutations: [string, (v: SystemAlert) => void][] = [
    [
      'missing subject',
      (v) => {
        v.comparison_job = null;
      },
    ],
    [
      'extra subject field',
      (v) => {
        Object.assign(v.comparison_job!, { secret: 'private' });
      },
    ],
    [
      'missing head field',
      (v) => {
        Reflect.deleteProperty(v.comparison_job!.strategy, 'valuation_checked_at');
      },
    ],
    [
      'different visible owner',
      (v) => {
        v.comparison_job!.account_id = 'b1234567-1234-1234-1234-123456789abc';
      },
    ],
    [
      'bad currency',
      (v) => {
        v.comparison_job!.currency = 'cny';
      },
    ],
    [
      'next not UTC',
      (v) => {
        v.comparison_job!.next_check_at = '2026-10-12T01:00:00+08:00';
      },
    ],
    [
      'next not later',
      (v) => {
        v.comparison_job!.next_check_at = v.occurred_at;
      },
    ],
    [
      'future valuation check microsecond',
      (v) => {
        v.comparison_job!.benchmark.valuation_checked_at = '2026-10-11T16:00:00.000001Z';
      },
    ],
    [
      'valuation check not UTC',
      (v) => {
        v.comparison_job!.strategy.valuation_checked_at = '2026-10-11T23:00:00+08:00';
      },
    ],
    [
      'unsafe current revision',
      (v) => {
        v.comparison_job!.strategy.current_revision = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'checked revision ahead',
      (v) => {
        v.comparison_job!.benchmark.last_seen_revision = 10;
      },
    ],
    [
      'checked watermark ahead',
      (v) => {
        v.comparison_job!.strategy.last_seen_valuation_sequence = 15;
      },
    ],
    [
      'negative watermark',
      (v) => {
        v.comparison_job!.benchmark.current_valuation_sequence = -1;
      },
    ],
    [
      'fraction watermark',
      (v) => {
        v.comparison_job!.benchmark.last_seen_valuation_sequence = 1.5;
      },
    ],
    [
      'null checked head',
      (v) => {
        Object.assign(v.comparison_job!.strategy, { last_seen_revision: null });
      },
    ],
    [
      'hidden benchmark id',
      (v) => {
        Object.assign(v.comparison_job!.benchmark, { account_id: 'private' });
      },
    ],
    [
      'incomplete mislabeled normal wait',
      (v) => {
        v.source_status = 'incomplete';
      },
    ],
    [
      'fake recovered',
      (v) => {
        v.state = 'recovered';
      },
    ],
    [
      'fake closed',
      (v) => {
        v.state = 'closed';
      },
    ],
    [
      'fake attempt',
      (v) => {
        v.attempt = 1;
      },
    ],
    [
      'fake recovery',
      (v) => {
        v.recovery = recovered().recovery;
      },
    ],
    [
      'account job mixed',
      (v) => {
        v.account_job = accountJob().account_job;
      },
    ],
    [
      'confirmation mixed',
      (v) => {
        v.confirmation = confirmation().confirmation;
      },
    ],
    [
      'prediction mixed',
      (v) => {
        v.prediction = prediction().prediction;
      },
    ],
    [
      'ready state',
      (v) => {
        v.source_status = 'ready';
      },
    ],
  ];
  it.each(mutations)('rejects %s', (_, mutate) => {
    const item = comparison();
    mutate(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
});

describe('prediction maturity and immutable evaluation revisions', () => {
  it.each(['formal', 'backfill'] as const)(
    'accepts due %s without evaluation or invented attempt',
    (prediction_kind) => {
      const item = prediction();
      item.prediction!.prediction_kind = prediction_kind;
      expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0]).toEqual(item);
    },
  );
  it('accepts old pending evaluation recorded after maturity, but not after the notice', () => {
    const item = prediction();
    item.prediction!.evaluation = {
      evaluation_id: 'd'.repeat(64),
      version: 1,
      status: 'pending',
      evaluated_at: '2026-10-11T13:59:59.999999Z',
      recorded_at: item.occurred_at,
    };
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0]).toEqual(item);
    item.prediction!.evaluation.recorded_at = '2026-10-11T15:00:00.000001Z';
    expect(() => parseAlertsPage(page([item]), 'fixture', 'active')).toThrow('INVALID_RESPONSE');
  });
  it.each(['missing', 'anomalous'] as const)(
    'accepts current %s and same-timestamp later ordinal revision',
    (status) => {
      const issue = predictionIssue(status);
      expect(parseAlertsPage(page([issue]), 'fixture', 'active').items[0]).toEqual(issue);
      const revision = predictionRevision(status);
      expect(parseAlertsPage(page([revision]), 'fixture', 'all').items[0]).toEqual(revision);
    },
  );
  const invalidDue: [string, (v: SystemAlert) => void][] = [
    [
      'missing prediction subject',
      (v) => {
        v.prediction = null;
      },
    ],
    [
      'unknown subject key',
      (v) => {
        Object.assign(v.prediction!, { token: 'private' });
      },
    ],
    [
      'missing evaluation key',
      (v) => {
        Reflect.deleteProperty(v.prediction!, 'evaluation');
      },
    ],
    [
      'bad prediction id',
      (v) => {
        v.prediction!.prediction_id = 'private';
      },
    ],
    [
      'different release',
      (v) => {
        v.prediction!.release_id = 'b1234567-1234-1234-1234-123456789abc';
      },
    ],
    [
      'unknown prediction kind',
      (v) => {
        Object.assign(v.prediction!, { prediction_kind: 'live' });
      },
    ],
    [
      'naive maturity',
      (v) => {
        v.prediction!.matures_at = '2026-10-11T14:00:00';
      },
    ],
    [
      'nonUTC maturity',
      (v) => {
        v.prediction!.matures_at = '2026-10-11T22:00:00+08:00';
      },
    ],
    [
      'immature microsecond',
      (v) => {
        v.prediction!.matures_at = '2026-10-11T15:00:00.000001Z';
      },
    ],
    [
      'fake task attempt',
      (v) => {
        v.attempt = 1;
      },
    ],
    [
      'fake task recovery',
      (v) => {
        v.recovery = recovered().recovery;
      },
    ],
    [
      'confirmation mixed',
      (v) => {
        v.confirmation = confirmation().confirmation;
      },
    ],
    [
      'account job mixed',
      (v) => {
        v.account_job = accountJob().account_job;
      },
    ],
    [
      'comparison mixed',
      (v) => {
        v.comparison_job = comparison().comparison_job;
      },
    ],
    [
      'due as failure',
      (v) => {
        v.state = 'active';
      },
    ],
    [
      'due as recovered',
      (v) => {
        v.state = 'recovered';
      },
    ],
    [
      'due as closed',
      (v) => {
        v.state = 'closed';
      },
    ],
    [
      'invented issue',
      (v) => {
        v.prediction!.issue = predictionIssue().prediction!.issue;
      },
    ],
    [
      'invented revision',
      (v) => {
        v.prediction!.revision_recovery = predictionRevision().prediction!.revision_recovery;
      },
    ],
    [
      'due with anomaly reason',
      (v) => {
        v.reason_code = 'PREDICTION_EVALUATION_ANOMALOUS';
        v.severity = 'error';
      },
    ],
  ];
  it.each(invalidDue)('rejects %s', (_, mutate) => {
    const item = prediction();
    mutate(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  const invalidIssue: [string, (v: SystemAlert) => void][] = [
    [
      'missing current evaluation',
      (v) => {
        v.prediction!.evaluation = null;
      },
    ],
    [
      'missing current issue',
      (v) => {
        v.prediction!.issue = null;
      },
    ],
    [
      'different current evaluation id',
      (v) => {
        v.prediction!.issue!.evaluation_id = 'f'.repeat(64);
      },
    ],
    [
      'different current version',
      (v) => {
        v.prediction!.issue!.version = 2;
      },
    ],
    [
      'different issue status',
      (v) => {
        v.prediction!.issue!.status = 'anomalous';
      },
    ],
    [
      'issue not notice instant',
      (v) => {
        v.prediction!.issue!.recorded_at = '2026-10-11T15:00:00.000001Z';
      },
    ],
    [
      'mature evaluation before due',
      (v) => {
        v.prediction!.evaluation!.evaluated_at = '2026-10-11T13:59:59.999999Z';
      },
    ],
    [
      'evaluation after recording',
      (v) => {
        v.prediction!.evaluation!.evaluated_at = '2026-10-11T15:00:00.000001Z';
      },
    ],
    [
      'future recording',
      (v) => {
        v.prediction!.evaluation!.recorded_at = '2026-10-11T16:00:00.000001Z';
      },
    ],
    [
      'nonUTC recording',
      (v) => {
        v.prediction!.evaluation!.recorded_at = '2026-10-11T23:00:00+08:00';
      },
    ],
    [
      'zero version',
      (v) => {
        v.prediction!.evaluation!.version = 0;
      },
    ],
    [
      'unsafe version',
      (v) => {
        v.prediction!.evaluation!.version = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'unknown evaluation status',
      (v) => {
        Object.assign(v.prediction!.evaluation!, { status: 'success' });
      },
    ],
    [
      'leaked evaluation payload',
      (v) => {
        Object.assign(v.prediction!.evaluation!, { payload: 'private' });
      },
    ],
    [
      'current missing called recovered',
      (v) => {
        v.state = 'recovered';
      },
    ],
  ];
  it.each(invalidIssue)('rejects %s', (_, mutate) => {
    const item = predictionIssue();
    mutate(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  const invalidRevision: [string, (v: SystemAlert) => void][] = [
    [
      'absent revision',
      (v) => {
        v.prediction!.revision_recovery = null;
      },
    ],
    [
      'same evaluation id',
      (v) => {
        v.prediction!.revision_recovery!.evaluation_id = v.prediction!.issue!.evaluation_id;
        v.prediction!.evaluation!.evaluation_id = v.prediction!.issue!.evaluation_id;
      },
    ],
    [
      'same version',
      (v) => {
        v.prediction!.revision_recovery!.version = 1;
        v.prediction!.evaluation!.version = 1;
      },
    ],
    [
      'revision not current id',
      (v) => {
        v.prediction!.revision_recovery!.evaluation_id = 'f'.repeat(64);
      },
    ],
    [
      'revision not current version',
      (v) => {
        v.prediction!.revision_recovery!.version = 3;
      },
    ],
    [
      'revision not current recorded time',
      (v) => {
        v.prediction!.revision_recovery!.recorded_at = '2026-10-11T15:00:00.000001Z';
      },
    ],
    [
      'revision earlier microsecond',
      (v) => {
        v.prediction!.revision_recovery!.recorded_at = '2026-10-11T14:59:59.999999Z';
        v.prediction!.evaluation!.recorded_at = '2026-10-11T14:59:59.999999Z';
        v.prediction!.evaluation!.evaluated_at = '2026-10-11T14:59:59Z';
      },
    ],
    [
      'evaluated called active',
      (v) => {
        v.state = 'active';
      },
    ],
    [
      'pending evaluated at due',
      (v) => {
        v.prediction!.evaluation!.status = 'pending';
      },
    ],
    [
      'mismatch reason',
      (v) => {
        v.reason_code = 'PREDICTION_EVALUATION_ANOMALOUS';
        v.severity = 'error';
      },
    ],
  ];
  it.each(invalidRevision)('rejects %s', (_, mutate) => {
    const item = predictionRevision();
    mutate(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it('does not attach either new subject or reasons to old kinds', () => {
    for (const old of [record(), confirmation(), accountJob()]) {
      for (const subject of ['comparison_job', 'prediction'] as const) {
        const item = structuredClone(old);
        if (subject === 'comparison_job') item.comparison_job = comparison().comparison_job;
        else item.prediction = prediction().prediction;
        expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
        Reflect.deleteProperty(item, subject);
        expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
      }
      for (const reason of [
        'COMPARISON_CHECK_BLOCKED',
        'PREDICTION_EVALUATION_ANOMALOUS',
      ] as const) {
        const item = { ...old, reason_code: reason, severity: 'error' as const };
        expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
      }
    }
  });
});

describe('decision window registration reminders, not execution attempts', () => {
  const reasons = [
    'DECISION_WAITING_INPUT',
    'DECISION_CHECK_BLOCKED',
    'DECISION_WINDOW_MISSED',
    'DECISION_WINDOW_OVERDUE',
    'DECISION_NEXT_COVERAGE_MISSING',
  ] as const;
  const statuses = [
    'waiting',
    'waiting_input',
    'blocked',
    'missed',
    'submitted',
    'no_trade',
  ] as const;
  const allowed: Record<(typeof reasons)[number], readonly string[]> = {
    DECISION_WAITING_INPUT: ['waiting_input', 'blocked'],
    DECISION_CHECK_BLOCKED: ['waiting_input', 'blocked'],
    DECISION_WINDOW_MISSED: ['missed'],
    DECISION_WINDOW_OVERDUE: ['waiting', 'waiting_input', 'blocked'],
    DECISION_NEXT_COVERAGE_MISSING: ['submitted', 'no_trade'],
  };
  it.each(reasons.flatMap((reason) => statuses.map((source) => ({ reason, source }))))(
    'strictly validates $reason/$source without broadening old tasks',
    ({ reason, source }) => {
      const item = decisionWindow(reason);
      item.source_status = source;
      if (source === 'waiting') {
        item.decision_window!.last_checked_at = null;
        item.decision_window!.next_check_at = item.decision_window!.window_start;
      } else if (source === 'submitted' || source === 'no_trade') {
        item.decision_window!.next_check_at = null;
        item.decision_window!.successor_missing = true;
      } else if (source === 'missed') item.decision_window!.next_check_at = null;
      else item.decision_window!.next_check_at = '2026-10-11T15:15:00Z';
      if (allowed[reason].includes(source))
        expect(
          parseAlertsPage(page([item]), 'fixture', source === 'missed' ? 'all' : 'active').items[0],
        ).toEqual(item);
      else
        expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
    },
  );
  it('accepts future legal window values and a plan equal to the window end, not an observed future check', () => {
    const item = decisionWindow();
    Object.assign(item.decision_window!, {
      decision_close: '2026-10-12T14:00:00Z',
      window_start: '2026-10-12T14:00:00Z',
      window_end: '2026-10-12T15:30:00Z',
      opens_at: '2026-10-12T15:30:00Z',
      execution_closes_at: '2026-10-12T20:00:00Z',
      next_check_at: '2026-10-12T15:30:00Z',
    });
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0]).toEqual(item);
  });
  it('keeps exact microseconds for an observed check and its following planned check', () => {
    const item = decisionWindow();
    item.occurred_at = '2026-10-11T15:00:00.000001Z';
    item.decision_window!.last_checked_at = item.occurred_at;
    item.decision_window!.next_check_at = '2026-10-11T15:00:00.000002+00:00';
    expect(parseAlertsPage(page([item]), 'fixture', 'active').items[0]).toEqual(item);
    item.decision_window!.next_check_at = '2026-10-11T15:00:00.000001Z';
    expect(() => parseAlertsPage(page([item]), 'fixture', 'active')).toThrow('INVALID_RESPONSE');
  });
  it('allows persisted missed before the original end and an independent successor gap', () => {
    const item = decisionWindow('DECISION_WINDOW_MISSED');
    item.decision_window!.successor_missing = true;
    expect(parseAlertsPage(page([item]), 'fixture', 'all').items[0]).toEqual(item);
  });
  type Window = NonNullable<SystemAlert['decision_window']>;
  it.each([
    'decision_close',
    'window_start',
    'window_end',
    'opens_at',
    'execution_closes_at',
    'last_checked_at',
    'next_check_at',
  ] as const)('rejects naive and non-UTC %s instead of comparing only milliseconds', (field) => {
    for (const time of [
      '2026-10-11T15:00:00',
      '2026-10-11T23:00:00+08:00',
      '2026-02-30T15:00:00Z',
    ]) {
      const item = decisionWindow();
      item.decision_window![field] = time;
      expect(() => parseAlertsPage(page([item]), 'fixture', 'active')).toThrow('INVALID_RESPONSE');
    }
  });
  const invalid: [string, (v: SystemAlert) => void][] = [
    [
      'absent subject',
      (v) => {
        v.decision_window = null;
      },
    ],
    [
      'missing subject field',
      (v) => {
        Reflect.deleteProperty(v.decision_window!, 'release_id');
      },
    ],
    [
      'extra financial amount',
      (v) => {
        Object.assign(v.decision_window!, { cash: '100' });
      },
    ],
    [
      'different owner',
      (v) => {
        v.decision_window!.account_id = 'b1234567-1234-1234-1234-123456789abc';
      },
    ],
    [
      'noncanonical owner',
      (v) => {
        v.decision_window!.account_id = 'A1234567-1234-1234-1234-123456789abc';
      },
    ],
    [
      'noncanonical release',
      (v) => {
        v.decision_window!.release_id = 'not-a-release';
      },
    ],
    [
      'noncanonical window',
      (v) => {
        v.decision_window!.window_id = 'A'.repeat(64);
      },
    ],
    [
      'noncanonical epoch',
      (v) => {
        v.decision_window!.resume_fact_id = 'resume';
      },
    ],
    [
      'decision after start',
      (v) => {
        v.decision_window!.decision_close = '2026-10-11T14:30:00.000001Z';
      },
    ],
    [
      'equal window endpoints',
      (v) => {
        v.decision_window!.window_end = v.decision_window!.window_start;
      },
    ],
    [
      'end after opening',
      (v) => {
        v.decision_window!.window_end = '2026-10-11T16:00:00.000001Z';
      },
    ],
    [
      'execution equal opening',
      (v) => {
        v.decision_window!.execution_closes_at = v.decision_window!.opens_at;
      },
    ],
    [
      'missing checked input',
      (v) => {
        v.decision_window!.last_checked_at = null;
      },
    ],
    [
      'check later than occurrence',
      (v) => {
        v.decision_window!.last_checked_at = '2026-10-11T15:00:00.000001Z';
      },
    ],
    [
      'check earlier than nonoverdue reference',
      (v) => {
        v.decision_window!.last_checked_at = '2026-10-11T14:59:59.999999Z';
      },
    ],
    [
      'missing plan',
      (v) => {
        v.decision_window!.next_check_at = null;
      },
    ],
    [
      'plan at last check',
      (v) => {
        v.decision_window!.next_check_at = v.decision_window!.last_checked_at;
      },
    ],
    [
      'plan after end microsecond',
      (v) => {
        v.decision_window!.next_check_at = '2026-10-11T15:30:00.000001Z';
      },
    ],
    [
      'false boolean coercion',
      (v) => {
        Object.assign(v.decision_window!, { successor_missing: 'false' });
      },
    ],
    [
      'successor gap on open input window',
      (v) => {
        v.decision_window!.successor_missing = true;
      },
    ],
    [
      'fake attempt',
      (v) => {
        v.attempt = 1;
      },
    ],
    [
      'fake recovery',
      (v) => {
        v.recovery = recovered().recovery;
      },
    ],
    [
      'closed window',
      (v) => {
        v.state = 'closed';
      },
    ],
    [
      'recovered window',
      (v) => {
        v.state = 'recovered';
      },
    ],
    [
      'active info wait',
      (v) => {
        v.state = 'active';
      },
    ],
    [
      'unknown source',
      (v) => {
        v.source_status = 'unknown';
      },
    ],
    [
      'fake order id',
      (v) => {
        Object.assign(v.decision_window!, { order_id: 'private' });
      },
    ],
    [
      'confirmation subject mixed',
      (v) => {
        v.confirmation = confirmation().confirmation;
      },
    ],
    [
      'account diagnostic mixed',
      (v) => {
        v.account_job = accountJob().account_job;
      },
    ],
    [
      'comparison mixed',
      (v) => {
        v.comparison_job = comparison().comparison_job;
      },
    ],
    [
      'prediction mixed',
      (v) => {
        v.prediction = prediction().prediction;
      },
    ],
  ];
  it.each(invalid)('rejects %s', (_, mutate) => {
    const item = decisionWindow();
    mutate(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it.each([
    [
      'overdue before end',
      (v: SystemAlert) => {
        v.occurred_at = '2026-10-11T15:29:59.999999Z';
      },
    ],
    [
      'overdue check at end',
      (v: SystemAlert) => {
        v.decision_window!.last_checked_at = v.decision_window!.window_end;
      },
    ],
    [
      'overdue waiting with check',
      (v: SystemAlert) => {
        v.source_status = 'waiting';
      },
    ],
    [
      'overdue waiting wrong first plan',
      (v: SystemAlert) => {
        v.source_status = 'waiting';
        v.decision_window!.last_checked_at = null;
        v.decision_window!.next_check_at = '2026-10-11T14:30:00.000001Z';
      },
    ],
  ] as const)('rejects %s without claiming a persisted miss', (_, mutate) => {
    const item = decisionWindow('DECISION_WINDOW_OVERDUE');
    mutate(item);
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it.each(['last_checked_at', 'next_check_at', 'successor_missing'] as const)(
    'rejects malformed terminal %s',
    (field) => {
      const item = decisionWindow('DECISION_NEXT_COVERAGE_MISSING');
      if (field === 'last_checked_at') item.decision_window![field] = null;
      else if (field === 'next_check_at') item.decision_window![field] = '2026-10-11T16:00:00Z';
      else item.decision_window![field] = false;
      expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
    },
  );
  it('rejects a miss checked before the legal window and any observed future check', () => {
    const item = decisionWindow('DECISION_WINDOW_MISSED');
    item.occurred_at = '2026-10-11T14:29:59.999999Z';
    item.decision_window!.last_checked_at = item.occurred_at;
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
    item.occurred_at = '2026-10-11T16:00:00.000001Z';
    item.decision_window!.last_checked_at = item.occurred_at;
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
  it('requires the new null discriminator on all old kinds without widening their reasons or statuses', () => {
    const olds = [
      record(),
      record(0, { kind: 'registered_observation' }),
      record(0, { kind: 'backtest' }),
      confirmation(),
      accountJob(),
      accountJob('account_valuation'),
      comparison(),
      prediction(),
    ];
    for (const old of olds) {
      const withSubject = { ...old, decision_window: decisionWindow().decision_window };
      expect(() => parseAlertsPage(page([withSubject]), 'fixture', 'all')).toThrow(
        'INVALID_RESPONSE',
      );
      const missing = structuredClone(old);
      Reflect.deleteProperty(missing, 'decision_window');
      expect(() => parseAlertsPage(page([missing]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
      for (const reason_code of reasons) {
        const sample = decisionWindow(reason_code);
        expect(() =>
          parseAlertsPage(
            page([{ ...old, reason_code, severity: sample.severity }]),
            'fixture',
            'all',
          ),
        ).toThrow('INVALID_RESPONSE');
      }
    }
  });
  it('does not reinterpret an unsafe next-check scalar as a timestamp', () => {
    const item = decisionWindow();
    Object.assign(item.decision_window as Window, { next_check_at: Number.MAX_SAFE_INTEGER + 1 });
    expect(() => parseAlertsPage(page([item]), 'fixture', 'all')).toThrow('INVALID_RESPONSE');
  });
});

describe('GET-only alerts transport', () => {
  it.each([
    { status: 403, body: '', format: 'empty' },
    { status: 403, body: '<html>PRIVATE_DENIAL_TOKEN</html>', format: 'html' },
    { status: 404, body: '', format: 'empty' },
    { status: 404, body: '<html>PRIVATE_DENIAL_TOKEN</html>', format: 'html' },
  ])(
    'preserves malformed access denial $status $format without exposing body text',
    async ({ status, body }) => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response(body, { status })),
      );
      await expect(getAlerts('fixture')).rejects.toMatchObject({
        code: 'ALERTS_UNAVAILABLE',
        status,
      });
      expect(alertsError(new AlertsApiError('ALERTS_UNAVAILABLE', status))).toContain(
        '不允许读取此范围',
      );
      expect(alertsError(new AlertsApiError('ALERTS_UNAVAILABLE', status))).not.toContain(
        'PRIVATE_DENIAL_TOKEN',
      );
    },
  );
  it('uses explicit scope, status, limit, signal and no-store with no body', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(page([]))));
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    await getAlerts('fixture', 'all', controller.signal);
    expect(fetch).toHaveBeenCalledWith('/api/v1/system/alerts?scope=fixture&status=all&limit=20', {
      method: 'GET',
      signal: controller.signal,
      headers: { Accept: 'application/json' },
      cache: 'no-store',
    });
  });
  it('passes only a canonical continuation cursor', async () => {
    const request = continuation();
    const fetch = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify(
          page([record(20)], {
            counts: { active: 21, recovered: 0, closed: 0, waiting: 0 },
            filtered_count: 21,
          }),
        ),
      ),
    );
    vi.stubGlobal('fetch', fetch);
    await getAlerts('fixture', 'active', undefined, request);
    expect(fetch.mock.calls[0][0]).toContain('cursor=cGFnZS0y');
  });
  it.each(['a', 'cB', 'cA==', '?private', 'a'.repeat(2049)])(
    'rejects invalid query cursor without fetching: %s',
    async (cursor) => {
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      await expect(
        getAlerts('fixture', 'active', undefined, { ...continuation(), cursor }),
      ).rejects.toThrow('INVALID_QUERY');
      expect(fetch).not.toHaveBeenCalled();
    },
  );
  it('preserves context errors but never exposes raw server messages', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: { code: 'ALERTS_CONTEXT_CHANGED', message: 'secret-request' },
          }),
          { status: 409 },
        ),
      ),
    );
    await expect(getAlerts('fixture')).rejects.toMatchObject({
      code: 'ALERTS_CONTEXT_CHANGED',
      status: 409,
    });
    expect(alertsError(new AlertsApiError('ALERTS_CONTEXT_CHANGED', 409))).toContain('未混入');
    expect(alertsError(new Error('secret-request'))).not.toContain('secret');
  });
  it('rejects malformed JSON and invalid DTOs', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(new Response('invalid'))
      .mockResolvedValueOnce(new Response('{}'));
    vi.stubGlobal('fetch', fetch);
    await expect(getAlerts('fixture')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
      status: 502,
    });
    await expect(getAlerts('fixture')).rejects.toThrow('INVALID_RESPONSE');
  });
  it('does not relabel transport abort as a successful empty list', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('aborted', 'AbortError')));
    await expect(getAlerts('fixture')).rejects.toMatchObject({ name: 'AbortError' });
  });
});
