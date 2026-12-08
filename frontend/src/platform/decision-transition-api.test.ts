/* eslint-disable @typescript-eslint/no-explicit-any -- Deliberately corrupt public JSON. */
import { describe, expect, it } from 'vitest';
import { createHash } from 'node:crypto';
import { parseIncidentRow, parseIncidentPage } from './incident-api';
import {
  parseTimelinePage,
  type TimelinePage,
  type TimelineContinuation,
} from './incident-timeline-api';
import { CHECKED, hashId, page } from './incident-api.test-support';
import {
  DECISION_REASONS,
  DECISION_WAIT_REASONS,
  NO_TRADE_REASONS,
  decisionProofProgress,
  type DecisionAssessment,
} from './decision-transition-api';
import {
  decisionAt,
  decisionTransition,
  decisionTimeline,
  decisionSample,
} from './decision-transition.test-support';
const evidence = (row = decisionTransition()) => row.snapshot.decision_transition!;
function modeRow(row: ReturnType<typeof decisionTransition>, scope: 'fixture' | 'real') {
  const instrument = scope === 'fixture' ? 'TEST:decision-lifecycle' : 'XSHG:510300';
  Object.assign(evidence(row).source_projection.identity, {
    instrument_id: instrument,
    data_mode: scope,
  });
  Object.assign(row.binding, { source_scope: scope, instrument_id: instrument });
  row.incident_id = createHash('sha256')
    .update(
      JSON.stringify({
        binding: Object.fromEntries(
          Object.entries(row.binding).sort(([a], [b]) => a.localeCompare(b)),
        ),
        contract: 'platform-incident-binding/v1',
      }),
    )
    .digest('hex');
  return row;
}
const parse = (row = decisionTransition()) => parseIncidentRow(row, 'fixture', CHECKED);
const chunk = (t: TimelinePage, offset: number): TimelinePage => ({
  ...t,
  items: t.items.slice(offset, offset + 20),
  next_cursor: offset + 20 < t.total_events ? (offset === 0 ? 'cGFnZQAA' : 'cGFnZQAB') : null,
});
const continuation = (t: TimelinePage, offset: number): TimelineContinuation => ({
  cursor: chunk(t, offset - 20).next_cursor!,
  first: chunk(t, 0),
  previous: t.items[offset - 1],
  seenEventIds: t.items.slice(0, offset).map((x) => x.record.event_id),
  loadedEntries: t.items.slice(0, offset),
});
describe('strict decision-window captured public contract', () => {
  it.each([
    'waiting',
    'continuing',
    'fault',
    'terminal_verified',
    'terminal_unverified',
    'source_unverified',
  ] as const)(
    'admits a matching real %s projection without granting execution permission',
    (assessment) => {
      const row = modeRow(decisionTransition(assessment, 20), 'real');
      expect(parseIncidentRow(row, 'real', CHECKED)).toBe(row);
      expect(parseIncidentPage(page([row], { scope: 'real' }), 'real', 'all').items).toEqual([row]);
      expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow();
    },
  );
  it.each([
    'fixture-as-real',
    'real-as-fixture',
    'foreign-binding',
    'foreign-mode',
    'invalid-mode',
    'malformed-id',
  ])('rejects %s instead of relabelling the original decision identity', (kind) => {
    const row = modeRow(decisionTransition(), 'real');
    const identity = evidence(row).source_projection.identity;
    if (kind === 'fixture-as-real')
      identity.instrument_id = row.binding.instrument_id = 'TEST:decision-lifecycle';
    else if (kind === 'real-as-fixture') identity.data_mode = 'fixture';
    else if (kind === 'foreign-binding') row.binding.source_scope = 'fixture';
    else if (kind === 'foreign-mode') {
      identity.data_mode = 'fixture';
      identity.instrument_id = 'TEST:decision-lifecycle';
    } else if (kind === 'invalid-mode') Object.assign(identity, { data_mode: 'unknown' });
    else identity.instrument_id = row.binding.instrument_id = 'XSHG:510300\n';
    expect(() => parseIncidentRow(row, 'real', CHECKED)).toThrow();
  });
  it('keeps real full-prefix progress and ACK checks independent of mode admission', () => {
    const timeline = decisionTimeline('none', 12);
    timeline.scope = 'real';
    timeline.items.forEach((entry) => modeRow(entry.record, 'real'));
    timeline.incident_id = timeline.items[0].record.incident_id;
    expect(
      parseTimelinePage(timeline, 'real', timeline.items[0].record, timeline.watermark),
    ).toEqual(timeline);
    const old = timeline.items.at(-1)!.record;
    evidence(old).source_projection.identity.data_mode = 'fixture';
    evidence(old).source_projection.identity.instrument_id = 'TEST:decision-lifecycle';
    expect(() =>
      parseTimelinePage(timeline, 'real', timeline.items[0].record, timeline.watermark),
    ).toThrow();
  });
  it('closes all currently declared reasons and normal waits', () => {
    expect(DECISION_REASONS).toHaveLength(210);
    expect(new Set(DECISION_REASONS).size).toBe(210);
    expect(DECISION_WAIT_REASONS).toHaveLength(6);
    expect(NO_TRADE_REASONS).toHaveLength(3);
  });
  it.each([
    'waiting',
    'continuing',
    'fault',
    'terminal_verified',
    'terminal_unverified',
    'source_unverified',
  ] as DecisionAssessment[])('accepts %s only with exact state', (a) => {
    const row = decisionTransition(a, 20);
    expect(parse(row)).toBe(row);
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items).toEqual([row]);
    row.state = row.state === 'open' ? 'closed' : 'open';
    expect(() => parse(row)).toThrow();
  });
  it.each(['submitted', 'no_trade', 'missed', 'superseded'] as const)(
    'limits %s to its own proof scope',
    (outcome) => {
      const row = decisionTransition('terminal_verified', 20, { outcome });
      expect(parse(row)).toBe(row);
      expect(evidence(row).result!.outcome).toBe(outcome);
    },
  );
  it('does not invent a business clock for an unchecked INSERT', () => {
    const row = decisionTransition('waiting', 10, { initial: true });
    expect(parse(row)).toBe(row);
    row.source_occurred_at = evidence(row).source_projection.captured_at;
    expect(() => parse(row)).toThrow();
  });
  it.each(DECISION_WAIT_REASONS)('keeps dependency %s fault-free', (reason) => {
    const row = decisionTransition(),
      a = evidence(row).source_projection.after;
    a.status = reason === 'REGISTERED_FORMAL_OBSERVATION_REQUIRED' ? 'waiting_input' : 'blocked';
    a.reason_code = reason;
    expect(parse(row)).toBe(row);
  });
  it('allows a late repair check, never a late original consumption', () => {
    const row = decisionTransition('terminal_verified');
    expect(parse(row)).toBe(row);
    const e = evidence(row);
    e.result!.reference!.original_processed_at = e.source_projection.identity.window_end;
    e.source_projection.no_trade!.consumed_at = e.source_projection.identity.window_end;
    expect(() => parse(row)).toThrow();
  });
  it('accepts registered-validity missed before the deadline and superseded before start', () => {
    const row = decisionTransition('terminal_verified', 20, { outcome: 'missed' }),
      e = evidence(row);
    e.source_projection.after.reason_code = 'REGISTERED_VALIDITY_EXPIRED';
    e.source_projection.after.last_checked_at =
      e.result!.source_checked_at =
      e.missed!.occurred_at =
        decisionAt(180);
    e.missed!.reason_code = 'REGISTERED_VALIDITY_EXPIRED';
    row.source_occurred_at = decisionAt(180);
    expect(parse(row)).toBe(row);
    expect(
      parse(decisionTransition('terminal_verified', 20, { outcome: 'superseded' })),
    ).toBeTruthy();
    e.source_projection.after.reason_code = e.missed!.reason_code = 'WINDOW_EXPIRED';
    expect(() => parse(row)).toThrow();
  });
  it('does not confuse historical successor gaps with a missed marker', () => {
    const row = decisionTransition('terminal_verified', 20, { gap: true });
    expect(parse(row)).toBe(row);
    expect(evidence(row).missed).toBeNull();
    expect(row.state).toBe('open');
    evidence(row).historical = false;
    row.history_terminal = false;
    expect(() => parse(row)).toThrow();
  });
  it.each([
    [
      'private run',
      (s: any) => {
        s.run_id = 'PRIVATE_RUN';
      },
    ],
    [
      'private pair',
      (s: any) => {
        s.pair_id = hashId(1);
      },
    ],
    [
      'private payload',
      (s: any) => {
        s.context = { benchmark_account_id: 'PRIVATE' };
      },
    ],
    [
      'raw contract',
      (s: any) => {
        s.contract = 'platform-decision-source/v1';
      },
    ],
    [
      'private owner',
      (s: any) => {
        s.identity.benchmark_account_id = 'PRIVATE';
      },
    ],
    [
      'real identity',
      (s: any) => {
        s.identity.instrument_id = 'SSE:600519';
      },
    ],
    [
      'numeric clock',
      (s: any) => {
        s.captured_at = 1;
      },
    ],
    [
      'unknown reason',
      (s: any) => {
        s.after.reason_code = 'SOME_NEW_UNKNOWN';
      },
    ],
    [
      'bool P',
      (s: any) => {
        s.prefix.revision = true;
      },
    ],
    [
      'zero P',
      (s: any) => {
        s.prefix.revision = 0;
      },
    ],
    [
      'P before resume',
      (s: any) => {
        s.prefix.revision = 2;
      },
    ],
    [
      'window chronology',
      (s: any) => {
        s.identity.created_at = s.identity.decision_close;
      },
    ],
    [
      'unchecked update',
      (s: any) => {
        s.after.last_checked_at = null;
      },
    ],
    [
      'active after deadline',
      (s: any) => {
        s.after.last_checked_at = s.identity.window_end;
        s.after.next_check_at = decisionAt(241);
      },
    ],
    [
      'order on waiting',
      (s: any) => {
        s.after.order_fingerprint = hashId(9);
      },
    ],
    [
      'no-trade on waiting',
      (s: any) => {
        s.no_trade = {
          reference_fingerprint: hashId(1),
          sequence: 1,
          account_revision: 5,
          consumed_at: decisionAt(180),
        };
      },
    ],
  ])('rejects %s', (_label, mutate) => {
    const row = decisionTransition();
    mutate(evidence(row).source_projection);
    expect(() => parse(row)).toThrow();
  });
  it.each([
    [
      'wrong original reference',
      (e: any) => {
        e.result.reference.reference_fingerprint = hashId(99);
      },
    ],
    [
      'wrong sequence',
      (e: any) => {
        e.result.reference.receipt_sequence = 9;
      },
    ],
    [
      'wrong revision',
      (e: any) => {
        e.result.reference.original_revision = 4;
      },
    ],
    [
      'wrong original clock',
      (e: any) => {
        e.result.reference.original_processed_at = decisionAt(181);
      },
    ],
    [
      'wrong scope',
      (e: any) => {
        e.result.verification = 'captured_terminal_and_binding';
      },
    ],
    [
      'fake source',
      (e: any) => {
        e.result.source_event_id = 1;
      },
    ],
    [
      'wrong prefix',
      (e: any) => {
        e.result.prefix.revision = 5;
      },
    ],
    [
      'wrong state commitment',
      (e: any) => {
        e.result.prefix.state_fingerprint = hashId(99);
      },
    ],
    [
      'fake self fault',
      (e: any) => {
        e.fault = {
          origin: 'source',
          source_event_id: e.source_projection.id,
          platform_event_id: null,
          reason_code: 'DECISION_FAILED',
          occurred_at: decisionAt(140),
        };
      },
    ],
    [
      'fake missed',
      (e: any) => {
        e.missed = {
          origin: 'source',
          source_event_id: e.source_projection.id,
          platform_event_id: null,
          reason_code: 'WINDOW_EXPIRED',
          occurred_at: decisionAt(350),
        };
        e.historical = true;
      },
    ],
    [
      'private result',
      (e: any) => {
        e.result.command_key = 'PRIVATE';
      },
    ],
  ])('rejects terminal %s', (_label, mutate) => {
    const row = decisionTransition('terminal_verified');
    mutate(evidence(row));
    expect(() => parse(row)).toThrow();
  });
  it('withdraws every proof anchor on unverified results', () => {
    const row = decisionTransition('terminal_unverified');
    expect(parse(row)).toBe(row);
    evidence(row).result!.prefix = {
      revision: 6,
      state_fingerprint: hashId(701),
      prefix_fingerprint: hashId(704),
    };
    expect(() => parse(row)).toThrow();
  });
  it('requires a consumed result check strictly after the retained fault', () => {
    const fault = evidence(decisionTransition('fault')).fault!;
    fault.occurred_at = decisionAt(350);
    expect(() => parse(decisionTransition('terminal_verified', 20, { fault }))).toThrow();
  });
});
describe('decision journal original-window continuity', () => {
  it('keeps a sampled terminal successor gap open before its delayed gap edge arrives', () => {
    const old = decisionSample('DECISION_NEXT_COVERAGE_MISSING'),
      row = decisionTransition('terminal_verified', 20),
      e = evidence(row);
    e.basis_event_id = old.event_id;
    e.legacy_notice = {
      platform_event_id: old.event_id,
      reason_code: 'DECISION_NEXT_COVERAGE_MISSING',
      source_status: 'no_trade',
      occurred_at: old.source_occurred_at!,
      source_checked_at: old.snapshot.task!.decision_window!.last_checked_at,
      record_fingerprint: hashId(1),
    };
    e.historical = row.history_terminal = true;
    row.version = 2;
    row.first_detected_at = old.first_detected_at;
    row.state = 'open';
    const t: TimelinePage = {
      scope: 'fixture',
      incident_id: row.incident_id,
      head_event_id: row.event_id,
      checked_at: CHECKED,
      watermark: 100,
      total_events: 2,
      next_cursor: null,
      items: [
        { sequence: 6, event_type: 'observed', previous_event_id: old.event_id, record: row },
        { sequence: 3, event_type: 'observed', previous_event_id: null, record: old },
      ],
    };
    expect(parseTimelinePage(t, 'fixture', row, 100)).toEqual(t);
    row.state = 'closed';
    expect(() => parse(row)).toThrow();
    row.state = 'open';
    e.legacy_notice.source_status = 'submitted';
    expect(() => parse(row)).toThrow();
  });
  it('rejects a first historical marker with no original missed or successor gap', () => {
    const row = decisionTransition();
    evidence(row).historical = row.history_terminal = true;
    expect(() => parse(row)).toThrow();
  });
  it.each(['old_missed', 'unsupported_historical'] as const)(
    'rejects newly invented %s through an otherwise unverified source',
    (kind) => {
      const t = decisionTimeline('none', 12);
      const row = t.items.find(
        (x) => x.record.snapshot.decision_transition?.assessment === 'source_unverified',
      )!.record;
      const e = evidence(row);
      e.historical = row.history_terminal = true;
      if (kind === 'old_missed')
        e.missed = {
          origin: 'source',
          source_event_id: 10,
          platform_event_id: null,
          reason_code: 'WINDOW_EXPIRED',
          occurred_at: decisionAt(140),
        };
      expect(parse(row)).toBe(row);
      expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
    },
  );
  it('cannot turn a pre-deadline check into a post-overdue normal continuation', () => {
    const t = decisionTimeline('overdue');
    const row = t.items.at(-2)!.record,
      e = evidence(row);
    expect(parse(row)).toBe(row);
    e.assessment = 'waiting';
    row.state = 'waiting';
    e.source_projection.after.status = 'waiting_input';
    e.source_projection.after.reason_code = 'REGISTERED_FORMAL_OBSERVATION_REQUIRED';
    e.source_projection.after.next_check_at = decisionAt(239);
    expect(() => parse(row)).toThrow();
  });
  it.each(['none', 'overdue', 'fault', 'missed'] as const)(
    'retains %s history with same-check gap and ACK',
    (sample) => {
      const t = decisionTimeline(sample);
      for (const entry of t.items)
        expect(() => parse(entry.record), `version ${entry.record.version}`).not.toThrow();
      expect(parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toEqual(t);
    },
  );
  it.each([
    [
      'wrong OLD',
      (e: any) => {
        e.source_projection.before.reason_code = 'CASH_RESERVE_LIMIT';
      },
    ],
    [
      'changed window',
      (e: any) => {
        e.source_projection.identity.window_fingerprint = hashId(99);
      },
    ],
    [
      'changed epoch',
      (e: any) => {
        e.source_projection.identity.resume_fingerprint = hashId(99);
      },
    ],
    [
      'wrong basis',
      (e: any) => {
        e.basis_event_id = hashId(99);
      },
    ],
    [
      'changed P',
      (e: any) => {
        e.source_projection.prefix.state_fingerprint = hashId(99);
        e.result.prefix.state_fingerprint = hashId(99);
      },
    ],
    [
      'erased fault',
      (e: any) => {
        e.fault = null;
      },
    ],
    [
      'terminal clock rewrite',
      (e: any) => {
        e.source_projection.after.last_checked_at = decisionAt(351);
        e.result.source_checked_at = decisionAt(351);
      },
    ],
  ])('rejects %s through later ACK', (_label, mutate) => {
    const t = decisionTimeline(),
      row = t.items[1].record;
    mutate(evidence(row));
    t.items[0].record.snapshot = structuredClone(row.snapshot);
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
  it('keeps all 45 active/fault/unknown source edges over three pages, not fabricated terminal rechecks', () => {
    const t = decisionTimeline('none', 45);
    for (const offset of [0, 20, 40])
      expect(
        parseTimelinePage(
          chunk(t, offset),
          'fixture',
          t.items[0].record,
          t.watermark,
          offset ? continuation(t, offset) : undefined,
        ),
      ).toEqual(chunk(t, offset));
    const c = continuation(t, 40);
    delete c.loadedEntries;
    expect(() =>
      parseTimelinePage(chunk(t, 40), 'fixture', t.items[0].record, t.watermark, c),
    ).toThrow();
  });
  it('rejects a same-P fork discovered only on the third page', () => {
    const t = decisionTimeline('none', 45);
    evidence(t.items.at(-1)!.record).source_projection.prefix.state_fingerprint = hashId(99);
    expect(parseTimelinePage(chunk(t, 0), 'fixture', t.items[0].record, t.watermark)).toBeTruthy();
    expect(
      parseTimelinePage(
        chunk(t, 20),
        'fixture',
        t.items[0].record,
        t.watermark,
        continuation(t, 20),
      ),
    ).toBeTruthy();
    expect(() =>
      parseTimelinePage(
        chunk(t, 40),
        'fixture',
        t.items[0].record,
        t.watermark,
        continuation(t, 40),
      ),
    ).toThrow();
  });
  it('checks consumed-reference and verified-prefix immutability independently of legal terminal edge count', () => {
    const a = evidence(decisionTransition('terminal_verified', 20)),
      b = structuredClone(a);
    expect(decisionProofProgress(a, b)).toBe(true);
    b.result!.prefix!.prefix_fingerprint = hashId(99);
    expect(decisionProofProgress(a, b)).toBe(false);
    b.result!.prefix!.prefix_fingerprint = a.result!.prefix!.prefix_fingerprint;
    b.result!.reference!.receipt_sequence = 2;
    expect(decisionProofProgress(a, b)).toBe(false);
    b.result!.reference = structuredClone(a.result!.reference);
    b.result!.reference!.original_processed_at = '2026-10-16T07:03:00.000000+00:00';
    expect(decisionProofProgress(a, b)).toBe(true);
    b.result!.reference!.original_processed_at = '2026-10-16T07:03:00.000001Z';
    expect(decisionProofProgress(a, b)).toBe(false);
  });
  it('rejects a new fault whose own valid check predates the retained fault', () => {
    const t = decisionTimeline('none', 12),
      newer = t.items.find(
        (x) => x.record.snapshot.decision_transition?.assessment === 'continuing',
      )!;
    const e = evidence(newer.record),
      a = e.source_projection.after;
    a.status = 'blocked';
    a.reason_code = 'DECISION_FAILED';
    e.assessment = 'fault';
    a.last_checked_at = decisionAt(139);
    e.fault = {
      origin: 'source',
      source_event_id: e.source_projection.id,
      platform_event_id: null,
      reason_code: 'DECISION_FAILED',
      occurred_at: decisionAt(139),
    };
    newer.record.source_occurred_at = decisionAt(139);
    newer.record.state = 'open';
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
  it.each([
    'subject',
    'release',
    'instrument',
    'clock',
    'notice',
    'sample_fault',
    'missed_clear',
    'historical',
  ] as const)('rejects altered legacy %s', (field) => {
    const t = decisionTimeline(
        field === 'missed_clear' || field === 'historical' ? 'missed' : 'fault',
      ),
      e = evidence(t.items.at(-2)!.record);
    if (field === 'subject') e.source_projection.subject_reference = hashId(99);
    if (field === 'release')
      e.source_projection.identity.release_id = 'd1234567-1234-1234-1234-123456789abc';
    if (field === 'instrument') e.source_projection.identity.instrument_id = 'TEST:other';
    if (field === 'clock') e.source_projection.identity.opens_at = decisionAt(241);
    if (field === 'notice') e.legacy_notice!.record_fingerprint = 'bad';
    if (field === 'sample_fault') e.fault!.occurred_at = decisionAt(229);
    if (field === 'missed_clear') e.missed = null;
    if (field === 'historical') {
      e.historical = false;
      t.items.at(-2)!.record.history_terminal = false;
    }
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
});
