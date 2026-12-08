/* eslint-disable @typescript-eslint/no-explicit-any -- Deliberately corrupt untrusted wire DTOs. */
import { describe, expect, it } from 'vitest';
import { parseIncidentPage, parseIncidentRow } from './incident-api';
import { CHECKED, hashId, page, REQUEST_ID } from './incident-api.test-support';
import { parseTimelinePage } from './incident-timeline-api';
import {
  confirmationProjection,
  confirmationAt,
  confirmationTimeline,
  confirmationTransition,
} from './confirmation-transition.test-support';
import {
  confirmationTransitionState,
  validConfirmationProjection,
  type ConfirmationAssessment,
} from './confirmation-transition-api';

describe('public confirmation transition contract', () => {
  it.each([
    'waiting',
    'fault',
    'continuing',
    'success_verified',
    'success_unverified',
    'source_unverified',
  ] as ConfirmationAssessment[])('accepts a closed %s public projection', (assessment) => {
    for (const attempt of [false, true]) {
      const row = confirmationTransition(assessment, 20, { attempt });
      expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
      expect(parseIncidentPage(page([row]), 'fixture', 'unacknowledged').items).toEqual([row]);
    }
  });
  it('does not claim a normal wait had an earlier failure', () => {
    const row = confirmationTransition();
    expect(row.snapshot.confirmation_transition!.fault).toBeNull();
    expect(row.state).toBe('waiting');
  });
  it('distinguishes completed from recovery and new confirmation from old terminal', () => {
    const row = confirmationTransition('success_verified', 20);
    const e = row.snapshot.confirmation_transition!;
    expect(confirmationTransitionState(e)).toBe('closed');
    expect(e.result!.response_revision).toBe(0);
    const prior = confirmationTransition('fault').snapshot.confirmation_transition!.fault;
    e.fault = prior;
    row.state = 'recovered';
    expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
    const terminal = confirmationTransition('success_verified', 20, {
      outcome: 'existing_terminal',
    });
    expect(terminal.snapshot.confirmation_transition!.result!.confirmation_reference).toBeNull();
    expect(parseIncidentRow(terminal, 'fixture', CHECKED)).toBe(terminal);
  });
  it('keeps private fingerprint opaque rather than hashing the public projection', () => {
    const row = confirmationTransition();
    row.snapshot.confirmation_transition!.source_fingerprint = hashId(99999);
    row.snapshot.confirmation_transition!.source_projection.identity.binding_fingerprint =
      hashId(99998);
    expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
  });
  it('accepts sampled_notice with no invented attempt number', () => {
    const row = confirmationTransition('continuing');
    row.snapshot.confirmation_transition!.fault = {
      origin: 'sample',
      source_event_id: null,
      platform_event_id: hashId(700),
      status: 'sampled_notice',
      reason_code: null,
      attempt: null,
      occurred_at: '2026-10-16T07:00:00Z',
    };
    expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
  });
  const invalid: [string, (e: Record<string, any>, row: Record<string, any>) => void][] = [
    [
      'raw source',
      (e) => {
        e.source = e.source_projection;
      },
    ],
    [
      'private context',
      (e) => {
        e.source_projection.context = { pair_id: 'PRIVATE' };
      },
    ],
    [
      'hidden benchmark',
      (e) => {
        e.source_projection.identity.benchmark_account_id = 'PRIVATE';
      },
    ],
    [
      'submit identity',
      (e) => {
        e.source_projection.after.submit_fact_id = 'PRIVATE';
      },
    ],
    [
      'unknown identity key',
      (e) => {
        e.source_projection.identity.token = 'PRIVATE';
      },
    ],
    [
      'real identity',
      (e) => {
        e.source_projection.identity.data_mode = 'real';
      },
    ],
    [
      'real instrument',
      (e) => {
        e.source_projection.identity.instrument_id = 'CN:600519';
      },
    ],
    [
      'uppercase hash',
      (e) => {
        e.source_fingerprint = 'A'.repeat(64);
      },
    ],
    [
      'numeric text id',
      (e) => {
        e.source_projection.id = '10';
      },
    ],
    [
      'boolean attempt',
      (e) => {
        e.source_projection.after.attempt = true;
      },
    ],
    [
      'unsafe counter',
      (e) => {
        e.source_projection.after.attempt = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'unknown reason',
      (e) => {
        e.source_projection.after.reason_code = 'PRIVATE_REASON';
      },
    ],
    [
      'unknown status',
      (e) => {
        e.source_projection.after.status = 'filled';
      },
    ],
    [
      'wrong relation',
      (e) => {
        e.source_projection.source_relation = 'confirmation_attempts';
      },
    ],
    [
      'wrong run',
      (e) => {
        e.source_projection.after.id = 'c1234567-1234-1234-1234-123456789abc';
      },
    ],
    [
      'insert OLD',
      (e) => {
        e.source_projection.operation = 'insert';
      },
    ],
    [
      'update no OLD',
      (e) => {
        e.source_projection.before = null;
      },
    ],
    [
      'run later than due',
      (e) => {
        e.source_projection.after.created_at = '2026-10-16T07:00:01Z';
      },
    ],
    [
      'run reversed chronology',
      (e) => {
        e.source_projection.after.updated_at = '2026-10-16T06:58:00Z';
      },
    ],
    [
      'future occurrence',
      (e) => {
        e.source_projection.captured_at = '2026-10-16T07:00:01Z';
      },
    ],
    [
      'future capture',
      (e) => {
        e.source_projection.captured_at = '2026-10-16T08:00:00Z';
      },
    ],
    [
      'non UTC',
      (e) => {
        e.source_projection.captured_at = '2026-10-16T15:00:00+08:00';
      },
    ],
    [
      'microsecond chronology',
      (e) => {
        e.capture_started_at = '2026-10-16T07:03:30.000001Z';
      },
    ],
    [
      'invalid date',
      (e) => {
        e.source_projection.identity.due_at = '2026-02-30T07:00:00Z';
      },
    ],
    [
      'basis self',
      (e, row) => {
        e.basis_event_id = row.event_id;
      },
    ],
    [
      'first basis',
      (e) => {
        e.basis_event_id = hashId(55);
      },
    ],
    [
      'historical mismatch',
      (e) => {
        e.historical = true;
      },
    ],
    [
      'wrong state',
      (_e, row) => {
        row.state = 'recovered';
      },
    ],
    [
      'wrong source clock',
      (_e, row) => {
        row.source_occurred_at = '2026-10-16T07:00:01Z';
      },
    ],
    [
      'wrong binding',
      (_e, row) => {
        row.binding.source_key = 'market_research';
      },
    ],
    [
      'missing fault',
      (e) => {
        e.assessment = 'fault';
      },
    ],
    [
      'continuing no fault',
      (e) => {
        e.assessment = 'continuing';
      },
    ],
    [
      'unexpected result',
      (e) => {
        e.result = {};
      },
    ],
  ];
  it.each(invalid)('rejects %s without rendering untrusted values', (_label, mutate) => {
    const row = structuredClone(confirmationTransition()) as unknown as Record<string, any>;
    mutate(row.snapshot.confirmation_transition, row);
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow();
  });
  it.each(['source_event_id', 'platform_event_id', 'status', 'attempt'] as const)(
    'rejects a mismatched current fault %s',
    (key) => {
      const row = confirmationTransition('fault');
      const fault = row.snapshot.confirmation_transition!.fault! as unknown as Record<
        string,
        unknown
      >;
      fault[key] = {
        source_event_id: 11,
        platform_event_id: hashId(22),
        status: 'expired',
        attempt: null,
      }[key];
      expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow();
    },
  );
  it.each([
    [
      'unverified trusted anchors',
      (r: Record<string, any>) => {
        r.status = 'unverified';
        r.reason = 'MISSING_REFERENCE';
      },
    ],
    [
      'missing confirmation',
      (r: Record<string, any>) => {
        r.confirmation_reference = null;
      },
    ],
    [
      'terminal with new confirmation',
      (r: Record<string, any>) => {
        r.outcome = 'existing_terminal';
      },
    ],
    [
      'future source',
      (r: Record<string, any>) => {
        r.attempt_source_event_id = 21;
      },
    ],
    [
      'different command run',
      (r: Record<string, any>) => {
        r.command_key = 'confirm:b1234567-1234-1234-1234-123456789abc:1';
      },
    ],
    [
      'account in command',
      (r: Record<string, any>) => {
        r.command_key = `confirm:${REQUEST_ID}:account:1`;
      },
    ],
    [
      'zero command attempt',
      (r: Record<string, any>) => {
        r.command_key = `confirm:${REQUEST_ID}:0`;
      },
    ],
    [
      'different command attempt',
      (r: Record<string, any>) => {
        r.command_key = `confirm:${REQUEST_ID}:2`;
      },
    ],
    [
      'old paired sources',
      (r: Record<string, any>) => {
        r.run_source_event_id = 18;
        r.attempt_source_event_id = 19;
      },
    ],
    [
      'private result field',
      (r: Record<string, any>) => {
        r.submit_fact_id = 'PRIVATE';
      },
    ],
    [
      'missing paired source',
      (r: Record<string, any>) => {
        r.run_source_event_id = null;
      },
    ],
    [
      'unknown proof',
      (r: Record<string, any>) => {
        r.verification = 'browser_recomputed';
      },
    ],
  ])('rejects %s', (_label, mutate) => {
    const row = confirmationTransition('success_verified', 20);
    mutate(row.snapshot.confirmation_transition!.result!);
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow();
  });
  it('checks attempt original close, identity, number and submillisecond chronology', () => {
    for (const mutate of [
      (p: Record<string, any>) => {
        p.after.queued_at = '2026-10-16T06:59:59Z';
      },
      (p: Record<string, any>) => {
        p.after.number = 2;
      },
      (p: Record<string, any>) => {
        p.after.run_id = 'b1234567-1234-1234-1234-123456789abc';
      },
      (p: Record<string, any>) => {
        p.after.started_at = '2026-10-16T07:01:50.000001Z';
      },
      (p: Record<string, any>) => {
        p.after.status = 'retry_wait';
      },
    ]) {
      const p = confirmationProjection(10, true);
      mutate(p);
      expect(validConfirmationProjection(p)).toBe(false);
    }
  });
  it('never treats a succeeded row with a reason as verified success', () => {
    const row = confirmationTransition('success_verified', 20);
    row.snapshot.confirmation_transition!.source_projection.after.reason_code =
      'OPEN_EVIDENCE_MISSING';
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow();
  });
  it('never accepts confirmation source history in real scope', () => {
    expect(() => parseIncidentRow(confirmationTransition(), 'real', CHECKED)).toThrow();
  });
});

describe('exact original confirmation fault provenance', () => {
  const parse = (value: ReturnType<typeof confirmationTimeline>) =>
    parseTimelinePage(value, 'fixture', value.items[0].record, value.watermark);
  function legacyFaultTimeline(acknowledged = false) {
    const value = confirmationTimeline(true),
      original = value.items.at(-1)!.record,
      sampled = original.snapshot.task!,
      next = value.items.at(-2)!.record,
      e = next.snapshot.confirmation_transition!;
    sampled.reason_code = 'PROCESSING_FAILED';
    sampled.severity = 'error';
    sampled.state = 'active';
    sampled.source_status = 'failed';
    sampled.confirmation!.next_attempt_at = null;
    original.state = 'open';
    e.assessment = 'continuing';
    e.fault = {
      origin: 'sample',
      source_event_id: null,
      platform_event_id: original.event_id,
      status: 'sampled_notice',
      reason_code: sampled.reason_code,
      attempt: sampled.attempt,
      occurred_at: sampled.occurred_at,
    };
    if (acknowledged) {
      const ack = structuredClone(original);
      ack.version = 2;
      ack.event_id = hashId(55555);
      ack.recorded_at = confirmationAt(411);
      ack.acknowledgement = {
        event_id: ack.event_id,
        request_id: REQUEST_ID,
        acknowledged_event_id: original.event_id,
        acknowledged_at: ack.recorded_at,
      };
      for (const entry of value.items.slice(0, -1)) {
        entry.record.version++;
        entry.sequence += 3;
      }
      e.basis_event_id = ack.event_id;
      e.fault.platform_event_id = ack.event_id;
      value.items.splice(value.items.length - 1, 0, {
        sequence: 6,
        event_type: 'acknowledged',
        previous_event_id: original.event_id,
        record: ack,
      });
      value.items.at(-3)!.previous_event_id = ack.event_id;
      value.total_events++;
    }
    return value;
  }
  it.each([false, true])('keeps exact legacy sampled fault across ACK=%s', (ack) => {
    const value = legacyFaultTimeline(ack);
    expect(parse(value)).toBe(value);
  });
  it('retains an absent attempt number rather than inventing one for a legacy fault', () => {
    const value = legacyFaultTimeline();
    value.items.at(-1)!.record.snapshot.task!.attempt = null;
    value.items.at(-2)!.record.snapshot.confirmation_transition!.fault!.attempt = null;
    expect(parse(value)).toBe(value);
  });
  it.each([
    'origin',
    'platform_event_id',
    'status',
    'reason_code',
    'attempt',
    'occurred_at',
    'missing',
  ] as const)('rejects legacy fault %s drift', (key) => {
    const value = legacyFaultTimeline(),
      e = value.items.at(-2)!.record.snapshot.confirmation_transition!;
    if (key === 'missing') {
      e.fault = null;
      e.assessment = 'waiting';
    } else {
      const fault = e.fault! as unknown as Record<string, unknown>;
      fault[key] = {
        origin: 'source',
        platform_event_id: hashId(22222),
        status: 'failed',
        reason_code: 'INPUT_NOT_READY',
        attempt: 2,
        occurred_at: confirmationAt(51),
      }[key];
    }
    expect(() => parse(value)).toThrow();
  });
  it('rejects an invented fault on an original information-only waiting notice', () => {
    const value = confirmationTimeline(true),
      old = value.items.at(-1)!.record,
      next = value.items.at(-2)!.record,
      e = next.snapshot.confirmation_transition!;
    e.assessment = 'continuing';
    e.fault = {
      origin: 'sample',
      source_event_id: null,
      platform_event_id: old.event_id,
      status: 'sampled_notice',
      reason_code: null,
      attempt: null,
      occurred_at: old.source_occurred_at!,
    };
    expect(() => parse(value)).toThrow();
  });
  it('uses the actual legacy ACK head, not the earlier observed event as the sample reference', () => {
    const value = legacyFaultTimeline(true),
      next = value.items.at(-3)!.record;
    next.snapshot.confirmation_transition!.fault!.platform_event_id =
      value.items.at(-1)!.record.event_id;
    expect(() => parse(value)).toThrow();
  });
  it('rejects a later source that tries to replace the retained fault with an older occurrence', () => {
    const value = confirmationTimeline(),
      row = value.items[0].record;
    const changed = confirmationTransition('fault', 17);
    const e = changed.snapshot.confirmation_transition!;
    if ('updated_at' in e.source_projection.after)
      e.source_projection.after.updated_at = confirmationAt(111);
    e.fault!.occurred_at = confirmationAt(111);
    e.basis_event_id = value.items[0].previous_event_id;
    row.snapshot = changed.snapshot;
    row.state = 'open';
    row.source_occurred_at = confirmationAt(111);
    expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
    expect(() => parse(value)).toThrow();
  });
  it.each([false, true])(
    'late older current fault respects information-only exception=%s',
    (informationOnly) => {
      const value = informationOnly ? confirmationTimeline(true) : legacyFaultTimeline();
      const old = value.items.at(-1)!.record,
        next = value.items.at(-2)!.record;
      old.snapshot.task!.occurred_at = old.source_occurred_at = confirmationAt(250);
      const e = confirmationTransition('fault', 11, { attempt: true }).snapshot
        .confirmation_transition!;
      e.basis_event_id = old.event_id;
      next.snapshot = {
        contract: 'platform-confirmation-transition/v1',
        confirmation_transition: e,
      };
      next.state = 'open';
      next.source_occurred_at = confirmationAt(111);
      expect(parseIncidentRow(next, 'fixture', CHECKED)).toBe(next);
      if (informationOnly) expect(parse(value)).toBe(value);
      else expect(() => parse(value)).toThrow();
    },
  );
});

describe('confirmation source handover and fixed event prefix', () => {
  const parse = (value = confirmationTimeline()) =>
    parseTimelinePage(value, 'fixture', value.items[0].record, value.watermark);
  it.each([false, true])('preserves source/ACK/history with sampled origin %s', (withSample) => {
    const value = confirmationTimeline(withSample);
    expect(parse(value)).toBe(value);
    expect(value.items.find((e) => e.event_type === 'acknowledged')).toBeDefined();
  });
  it('validates cross-page original sampled handoff without a source-id watermark claim', () => {
    const all = confirmationTimeline(true, 21);
    const first = { ...all, items: all.items.slice(0, 20), next_cursor: 'cGFnZS0y' };
    const last = { ...all, items: all.items.slice(20) };
    parse(first);
    expect(
      parseTimelinePage(last, 'fixture', all.items[0].record, all.watermark, {
        cursor: first.next_cursor,
        first,
        previous: first.items.at(-1)!,
        seenEventIds: first.items.map((e) => e.record.event_id),
      }),
    ).toBe(last);
    last.items[0].record.snapshot.task!.confirmation!.order_id = hashId(9876);
    expect(() =>
      parseTimelinePage(last, 'fixture', all.items[0].record, all.watermark, {
        cursor: first.next_cursor,
        first,
        previous: first.items.at(-1)!,
        seenEventIds: first.items.map((e) => e.record.event_id),
      }),
    ).toThrow();
  });
  it.each([
    [
      'fault erased',
      (v: ReturnType<typeof confirmationTimeline>) => {
        const e = v.items[0].record.snapshot.confirmation_transition!;
        e.fault = null;
        v.items[0].record.state = 'closed';
      },
    ],
    [
      'visible identity changed',
      (v: ReturnType<typeof confirmationTimeline>) => {
        v.items[0].record.snapshot.confirmation_transition!.source_projection.identity.binding_fingerprint =
          hashId(999);
      },
    ],
    [
      'source id replay',
      (v: ReturnType<typeof confirmationTimeline>) => {
        v.items[0].record.snapshot.confirmation_transition!.source_projection.id = 15;
      },
    ],
    [
      'capture boundary changed',
      (v: ReturnType<typeof confirmationTimeline>) => {
        v.items[0].record.snapshot.confirmation_transition!.capture_started_at =
          '2026-10-16T06:49:00Z';
      },
    ],
    [
      'false missing recovery',
      (v: ReturnType<typeof confirmationTimeline>) => {
        v.items[0].event_type = 'not_reported';
        v.items[0].record.state = 'unverified';
      },
    ],
    [
      'wrong head basis',
      (v: ReturnType<typeof confirmationTimeline>) => {
        v.items[0].record.snapshot.confirmation_transition!.basis_event_id = hashId(88);
      },
    ],
  ])('rejects %s', (_label, mutate) => {
    const value = confirmationTimeline();
    mutate(value);
    expect(() => parse(value)).toThrow();
  });
});
