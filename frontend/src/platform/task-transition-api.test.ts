/// <reference types="node" />
import { describe, expect, it } from 'vitest';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { parseIncidentRow, parseIncidentPage } from './incident-api';
import { parseTimelinePage } from './incident-timeline-api';
import { CHECKED, hashId, page } from './incident-api.test-support';
import { taskSource, taskTransition, taskTransitionTimeline } from './task-transition.test-support';
import { validTaskSourceEvent, type TaskTransitionAssessment } from './task-transition-api';

// Deliberately unconstrained only for adversarial external-JSON mutations.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Corruptible = Record<string, any>;

const parse = (row = taskTransition()) => parseIncidentRow(row, 'fixture', CHECKED);
describe('closed captured source row shapes', () => {
  it.each(['research_runs', 'research_attempts', 'backtest_runs', 'backtest_attempts'] as const)(
    'accepts exact own OLD NEW and separate context for %s',
    (relation) => {
      const row = taskTransition('fault', 10, relation);
      expect(parse(row)).toBe(row);
      row.snapshot.task_transition!.source.before = null;
      row.snapshot.task_transition!.source.operation = 'insert';
      expect(parse(row)).toBe(row);
    },
  );
  it.each(['id', 'attempt', 'number'] as const)('rejects unsafe or coerced %s', (field) => {
    for (const bad of [true, '1', -1, 1.2, Number.MAX_SAFE_INTEGER + 1]) {
      const source = taskSource(10, field === 'number' ? 'research_attempts' : 'research_runs');
      const target = field === 'id' ? source : source.after;
      Object.assign(target, { [field]: bad });
      expect(validTaskSourceEvent(source)).toBe(false);
    }
  });
  it.each([
    (s: Corruptible) => {
      s.private_request = 'PRIVATE';
    },
    (s: Corruptible) => {
      s.after.token = 'PRIVATE';
    },
    (s: Corruptible) => {
      s.after.raw_error = 'PRIVATE';
    },
    (s: Corruptible) => {
      s.before.id = 'other';
    },
    (s: Corruptible) => {
      s.before = structuredClone(s.after);
    },
    (s: Corruptible) => {
      s.operation = 'delete';
    },
    (s: Corruptible) => {
      s.source_relation = 'orders';
    },
    (s: Corruptible) => {
      s.after.created_at = '2026-10-17T00:00:00Z';
    },
    (s: Corruptible) => {
      s.after.window_start = '2026-10-17T00:00:00Z';
    },
    (s: Corruptible) => {
      s.after.decision_date = '2026-02-30';
    },
    (s: Corruptible) => {
      s.after.release_id = hashId(50);
    },
    (s: Corruptible) => {
      s.after.status = 'PRIVATE';
    },
    (s: Corruptible) => {
      s.after.reason_code = 'PRIVATE';
    },
    (s: Corruptible) => {
      s.context = {};
    },
  ])('rejects invalid source projection %#', (mutate) => {
    const row = taskTransition();
    mutate(row.snapshot.task_transition!.source);
    expect(() => parse(row)).toThrow('INVALID_RESPONSE');
  });
  it('rejects an attempt context containing parent state, a changed attempt number and impossible chronology', () => {
    for (const modify of [
      (s: Corruptible) => {
        s.context.status = 'succeeded';
      },
      (s: Corruptible) => {
        s.before.number = 2;
      },
      (s: Corruptible) => {
        s.after.finished_at = '2026-10-15T00:00:00Z';
      },
    ]) {
      const source = taskSource(10, 'research_attempts');
      modify(source);
      expect(validTaskSourceEvent(source)).toBe(false);
    }
  });
});
describe('delivered transition assessments are explicit, historical and scope-bound', () => {
  it.each(['continuing', 'success_verified', 'success_unverified'] as const)(
    'keeps the synthetic %s retry separate from the original failed attempt',
    (assessment) => {
      for (const relation of [
        'research_runs',
        'research_attempts',
        'backtest_runs',
        'backtest_attempts',
      ] as const) {
        const row = taskTransition(assessment, 20, relation),
          e = row.snapshot.task_transition!,
          source = e.source;
        expect(parse(row)).toBe(row);
        expect(source.after.reason_code).toBeNull();
        expect(source.before!.reason_code).toBeNull();
        expect('attempt' in source.after ? source.after.attempt : source.after.number).toBe(2);
        expect('attempt' in source.before! ? source.before.attempt : source.before!.number).toBe(2);
        expect(e.fault).toMatchObject({ attempt: 1, reason_code: 'PROCESSING_FAILED' });
        if (assessment === 'success_verified') {
          const isAttempt = relation.endsWith('_attempts');
          expect(e.result!.run_source_event_id).toBe(isAttempt ? source.id - 1 : source.id);
          expect(e.result!.attempt_source_event_id).toBe(isAttempt ? source.id : source.id - 1);
        }
      }
    },
  );
  it.each([
    ['cancelled', 'USER_CANCELLED'],
    ['source_unverified', 'TASK_REASON_UNRECOGNIZED'],
  ] as const)(
    'uses a matching synthetic %s reason without rewriting the original fault',
    (kind, reason) => {
      const row = taskTransition(kind),
        e = row.snapshot.task_transition!;
      expect(parse(row)).toBe(row);
      expect(e.source.after.reason_code).toBe(reason);
      expect(e.fault.reason_code).toBe('PROCESSING_FAILED');
    },
  );
  it.each([
    'fault',
    'continuing',
    'cancelled',
    'success_verified',
    'success_unverified',
    'source_unverified',
  ] as TaskTransitionAssessment[])('uses only the declared %s assessment', (assessment) => {
    const row = taskTransition(assessment);
    expect(parse(row)).toBe(row);
    expect(parseIncidentPage(page([row]), 'fixture', 'all').history_complete).toBe(false);
  });
  it('keeps a first real fault with an unknown reason distinct from a fabricated failure', () => {
    const row = taskTransition('source_unverified');
    row.version = 1;
    const e = row.snapshot.task_transition!;
    e.basis_event_id = null;
    e.fault.source_event_id = e.source.id;
    e.source.after.status = 'failed';
    e.fault.occurred_at = row.source_occurred_at!;
    e.source.after.reason_code = e.fault.reason_code = 'TASK_REASON_UNRECOGNIZED';
    expect(parse(row)).toBe(row);
  });
  it.each([
    (r: Corruptible) => {
      r.snapshot.task = null;
    },
    (r: Corruptible) => {
      r.snapshot.contract = 'platform-task-transition/v2';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.extra = 'PRIVATE';
    },
    (r: Corruptible) => {
      r.binding.source_type = 'scan';
    },
    (r: Corruptible) => {
      r.binding.source_key = 'backtest';
    },
    (r: Corruptible) => {
      r.binding.instrument_id = 'TEST:other';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.source.after.data_mode = 'unknown';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.source.after.kind = 'unknown';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.source.after.instrument_id = 'XSHG:510300';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.capture_started_at = '2026-10-17T00:00:00Z';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.source.captured_at = '2026-10-17T00:00:00Z';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.source_fingerprint = 'invalid';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.assessment = 'recovered';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.basis_event_id = r.event_id;
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.historical = 'false';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.fault.source_event_id = 99;
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.fault.platform_event_id = hashId(70);
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.fault.source_event_id = null;
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.fault.status = 'unknown';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.fault.occurred_at = '2026-10-17T00:00:00Z';
    },
    (r: Corruptible) => {
      r.source_occurred_at = '2026-10-16T07:10:10.000001Z';
    },
    (r: Corruptible) => {
      r.state = 'recovered';
    },
    (r: Corruptible) => {
      r.snapshot.task_transition.result = {};
    },
  ])('withdraws invalid new variant %# rather than weakening the legacy contract', (mutate) => {
    const row = taskTransition();
    mutate(row);
    expect(() => parse(row)).toThrow('INVALID_RESPONSE');
  });
  it('requires explicit proof to classify a succeeded task as recovered', () => {
    const row = taskTransition();
    row.snapshot.task_transition!.source.after.status = 'succeeded';
    expect(() => parse(row)).toThrow();
    const unverified = taskTransition('success_unverified');
    expect(parse(unverified).state).toBe('unverified');
  });
  it('allows future plan clocks without treating them as future source occurrences', () => {
    const row = taskTransition();
    const source = row.snapshot.task_transition!.source;
    Object.assign(source.after, {
      next_attempt_at: '2026-12-01T00:00:00Z',
      lease_until: '2026-12-01T00:00:00Z',
    });
    expect(parse(row)).toBe(row);
  });
  it.each(['status', 'reason_code', 'attempt', 'occurred_at'] as const)(
    'rejects a fabricated own-source fault %s',
    (field) => {
      const row = taskTransition();
      Object.assign(row.snapshot.task_transition!.fault, {
        [field]: {
          status: 'blocked',
          reason_code: 'SOURCE_NOT_VERIFIED',
          attempt: 2,
          occurred_at: '2026-10-16T07:09:00Z',
        }[field],
      });
      expect(() => parse(row)).toThrow();
    },
  );
  it.each([
    'INSUFFICIENT_SAMPLES',
    'OBSERVATION_ALREADY_EFFECTIVE',
    'TASK_REASON_UNRECOGNIZED',
  ] as const)('does not treat %s as a verified new result', (reason) => {
    const row = taskTransition('success_verified');
    row.snapshot.task_transition!.source.after.reason_code = reason;
    expect(() => parse(row)).toThrow();
  });
  it('rejects run captured-identity drift rather than relabeling its OLD row', () => {
    const row = taskTransition();
    Object.assign(row.snapshot.task_transition!.source.before!, { decision_date: '2026-10-15' });
    expect(() => parse(row)).toThrow();
  });
  it.each([
    'status',
    'reason',
    'artifact_id',
    'run_source_event_id',
    'attempt_source_event_id',
    'artifact_kind',
    'verification',
  ] as const)('rejects an incomplete or inconsistent verified result %s', (field) => {
    const row = taskTransition('success_verified');
    Object.assign(row.snapshot.task_transition!.result!, {
      [field]: field === 'artifact_id' || field.endsWith('event_id') ? null : 'invalid',
    });
    expect(() => parse(row)).toThrow();
  });
  it('requires missed history and supports an exact prior sampled fault reference', () => {
    const row = taskTransition('cancelled');
    const e = row.snapshot.task_transition!;
    e.fault.status = 'missed';
    expect(() => parse(row)).toThrow();
    e.historical = row.history_terminal = true;
    e.fault.origin = 'sample';
    e.fault.source_event_id = null;
    e.fault.platform_event_id = hashId(2000);
    expect(parse(row)).toBe(row);
  });
});
describe('mixed old sampling, source deliveries and acknowledgement timeline', () => {
  const parse = (p = taskTransitionTimeline()) =>
    parseTimelinePage(p, 'fixture', p.items[0].record, p.watermark);
  it('accepts distinct Run/Attempt rows, source gaps and ACK without source advancement', () => {
    const value = taskTransitionTimeline();
    expect(parse(value)).toBe(value);
    expect(
      value.items.find((e) => e.event_type === 'acknowledged')!.record.snapshot.task_transition!
        .source.id,
    ).toBe(10);
  });
  it.each([
    'source-order',
    'run-id',
    'capture-start',
    'captured-identity',
    'fault-rebinding',
    'basis',
    'historical',
    'sample-backslide',
    'absence',
    'ack-source',
  ] as const)('rejects broken %s linkage', (kind) => {
    const value = taskTransitionTimeline();
    const head = value.items[0].record,
      e = head.snapshot.task_transition!;
    if (kind === 'source-order') e.source.id = 20;
    if (kind === 'run-id') {
      e.source.run_id = '22222222-2222-4222-8222-222222222222';
      Object.assign(e.source.after, { id: e.source.run_id });
      Object.assign(e.source.before!, { id: e.source.run_id });
    }
    if (kind === 'capture-start') e.capture_started_at = '2026-10-16T06:00:00Z';
    if (kind === 'captured-identity')
      Object.assign(e.source.context!, { decision_date: '2026-10-15' });
    if (kind === 'fault-rebinding') e.fault.source_event_id = 11;
    if (kind === 'basis') e.basis_event_id = hashId(1234);
    if (kind === 'historical') {
      value.items[1].record.history_terminal = true;
      value.items[1].record.snapshot.task_transition!.historical = true;
    }
    if (kind === 'sample-backslide') {
      head.snapshot = structuredClone(value.items.at(-1)!.record.snapshot);
      head.state = 'open';
      head.source_occurred_at = value.items.at(-1)!.record.source_occurred_at;
    }
    if (kind === 'absence') {
      value.items[0].event_type = 'not_reported';
      head.state = 'unverified';
      e.assessment = 'success_unverified';
      e.result!.status = 'unverified';
      e.result!.reason = 'MISSING_REFERENCE';
    }
    if (kind === 'ack-source')
      value.items.find((x) => x.event_type === 'acknowledged')!.record.snapshot.task_transition!
        .source.id++;
    expect(() => parse(value)).toThrow('INVALID_RESPONSE');
  });
});
it('exports only public TEST fixture pages for independent backend schema validation', () => {
  const long = taskTransitionTimeline([
    'fault',
    ...Array.from({ length: 21 }, () => 'continuing' as const),
  ]);
  const cursor = 'c291cmNlLTI';
  const timelines = [
    taskTransitionTimeline(),
    taskTransitionTimeline(['fault', 'cancelled']),
    { ...long, items: long.items.slice(0, 20), next_cursor: cursor },
    { ...long, items: long.items.slice(20), next_cursor: null },
  ];
  const history = [
    page([taskTransition()], { watermark: 1000 }),
    ...timelines
      .slice(0, 3)
      .map((timeline) => page([timeline.items[0].record], { watermark: timeline.watermark })),
  ];
  for (const value of history) expect(parseIncidentPage(value, 'fixture', 'all')).toBe(value);
  const directory = resolve('../artifacts');
  mkdirSync(directory, { recursive: true });
  writeFileSync(
    resolve(directory, 'task-transition-ui-fixtures-20261019.json'),
    JSON.stringify({ history, timelines }, null, 2),
  );
});
