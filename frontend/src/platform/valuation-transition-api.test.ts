/* eslint-disable @typescript-eslint/no-explicit-any -- Corrupt external JSON deliberately. */
import { describe, expect, it } from 'vitest';
import { CHECKED, hashId, page } from './incident-api.test-support';
import { parseIncidentPage, parseIncidentRow } from './incident-api';
import { parseTimelinePage } from './incident-timeline-api';
import {
  VALUATION_REASONS,
  VALUATION_WAIT_REASONS,
  validValuationProjection,
  valuationNormalWait,
  type ValuationAssessment,
} from './valuation-transition-api';
import {
  valuationAt,
  valuationLegacyTimeline,
  valuationProjection,
  valuationTransition,
  valuationTransitionTimeline,
} from './valuation-transition.test-support';

const parse = (row = valuationTransition()) => parseIncidentRow(row, 'fixture', CHECKED);
describe('strict public valuation source projections', () => {
  it('keeps the 43 controlled reasons and ten dependency waits separate', () => {
    expect(VALUATION_REASONS).toHaveLength(43);
    expect(new Set(VALUATION_REASONS).size).toBe(43);
    expect(VALUATION_WAIT_REASONS).toHaveLength(10);
    for (const reason of VALUATION_WAIT_REASONS)
      expect(valuationNormalWait({ ...valuationProjection().after, reason_code: reason })).toBe(
        true,
      );
  });
  it.each([
    'waiting',
    'fault',
    'continuing',
    'ready_verified',
    'ready_unverified',
    'source_unverified',
  ] as ValuationAssessment[])('accepts closed %s semantics', (assessment) => {
    const row = valuationTransition(assessment, 20);
    expect(parse(row)).toBe(row);
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items).toEqual([row]);
  });
  it('never substitutes capture time for an unchecked initial business occurrence', () => {
    const row = valuationTransition('waiting', 10, { initial: true });
    expect(parse(row)).toBe(row);
    expect(row.source_occurred_at).toBeNull();
    row.source_occurred_at = row.snapshot.valuation_transition!.source_projection.captured_at;
    expect(() => parse(row)).toThrow();
  });
  it.each(['first', 'changed', 'unchanged'] as const)(
    'verifies only exact %s reference change, not report creation',
    (change) => {
      const row = valuationTransition('ready_verified', 20, { change });
      expect(parse(row)).toBe(row);
      expect(row.snapshot.valuation_transition!.result!.outcome).toBe('ready_report');
    },
  );
  it.each([
    [9, 0],
    [0, 0],
    [9, 7],
  ])('permits captured H=%i and old/zero report R=%i', (revision, reportRevision) => {
    const row = valuationTransition('ready_verified', 20, { revision, reportRevision });
    expect(parse(row)).toBe(row);
    expect(row.state).toBe('closed');
  });
  it('allows an old report before a fault when the independently proven new check is later', () => {
    const fault = valuationTransition('fault').snapshot.valuation_transition!.fault!;
    const row = valuationTransition('ready_verified', 20, { fault, change: 'unchanged' });
    expect(parse(row)).toBe(row);
    expect(row.state).toBe('recovered');
    expect(Date.parse(row.snapshot.valuation_transition!.result!.report!.recorded_at)).toBeLessThan(
      Date.parse(fault.occurred_at),
    );
  });
  it('treats the original subject and three fingerprints as opaque, not owner-derived', () => {
    const row = valuationTransition();
    const e = row.snapshot.valuation_transition!;
    e.source_fingerprint = hashId(99991);
    e.source_projection.identity.binding_fingerprint = hashId(99992);
    e.source_projection.head_fingerprint = hashId(99993);
    expect(parse(row)).toBe(row);
  });
  it.each([
    [
      'run identity',
      (s: any) => {
        s.run_id = 'PRIVATE_ACCOUNT';
      },
    ],
    [
      'private context',
      (s: any) => {
        s.context = { pair_id: 'PRIVATE_PAIR' };
      },
    ],
    [
      'OLD account',
      (s: any) => {
        s.before.account_id = 'PRIVATE_ACCOUNT';
      },
    ],
    [
      'NEW account',
      (s: any) => {
        s.after.account_id = 'PRIVATE_ACCOUNT';
      },
    ],
    [
      'raw report',
      (s: any) => {
        s.after.report = { balance: 'PRIVATE_VALUE' };
      },
    ],
    [
      'owner privacy',
      (s: any) => {
        s.identity.benchmark_account_id = 'PRIVATE_ACCOUNT';
      },
    ],
    [
      'real mode',
      (s: any) => {
        s.identity.data_mode = 'real';
      },
    ],
    [
      'real instrument',
      (s: any) => {
        s.identity.instrument_id = 'CN:600519';
      },
    ],
    [
      'numeric source id',
      (s: any) => {
        s.id = '10';
      },
    ],
    [
      'boolean head',
      (s: any) => {
        s.head_revision = true;
      },
    ],
    [
      'unsafe counter',
      (s: any) => {
        s.head_revision = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'unknown status',
      (s: any) => {
        s.after.status = 'completed';
      },
    ],
    [
      'unknown reason',
      (s: any) => {
        s.after.reason_code = 'PRIVATE_ERROR';
      },
    ],
    [
      'numeric check clock',
      (s: any) => {
        s.after.last_checked_at = 1792134000;
      },
    ],
    [
      'numeric captured clock',
      (s: any) => {
        s.captured_at = 1792134000;
      },
    ],
    [
      'local offset',
      (s: any) => {
        s.captured_at = '2026-10-16T15:03:30+08:00';
      },
    ],
    [
      'impossible date',
      (s: any) => {
        s.after.next_check_at = '2026-02-30T07:00:00Z';
      },
    ],
    [
      'future business check',
      (s: any) => {
        s.after.last_checked_at = '2026-10-16T07:20:00Z';
        s.after.next_check_at = '2026-10-16T07:30:00Z';
      },
    ],
    [
      'equal future plan',
      (s: any) => {
        s.after.next_check_at = s.after.last_checked_at;
      },
    ],
    [
      'microsecond plan regression',
      (s: any) => {
        s.after.next_check_at = '2026-10-16T07:01:50.000001Z';
        s.after.last_checked_at = '2026-10-16T07:01:50.000002Z';
      },
    ],
    [
      'missing checked revision',
      (s: any) => {
        s.after.last_seen_revision = null;
      },
    ],
    [
      'check not captured head',
      (s: any) => {
        s.after.last_seen_revision = 8;
      },
    ],
    [
      'before future head',
      (s: any) => {
        s.before.last_seen_revision = 10;
        s.before.last_checked_at = valuationAt(90);
      },
    ],
    [
      'update missing OLD',
      (s: any) => {
        s.before = null;
      },
    ],
    [
      'insert retaining OLD',
      (s: any) => {
        s.operation = 'insert';
      },
    ],
    [
      'equal edge',
      (s: any) => {
        s.before = structuredClone(s.after);
      },
    ],
  ])('rejects %s', (_name, mutate) => {
    const row = valuationTransition();
    mutate(row.snapshot.valuation_transition!.source_projection);
    expect(() => parse(row)).toThrow();
  });
  it('rejects erasing or regressing a previous check', () => {
    for (const change of ['erase', 'clock', 'revision'] as const) {
      const source = valuationProjection(10, 'unchanged');
      source.after.last_input_hash = hashId(600);
      source.after.last_report_id = hashId(500);
      if (change === 'erase') {
        source.after = {
          status: 'waiting',
          reason_code: null,
          last_seen_revision: null,
          last_input_hash: null,
          last_report_id: null,
          last_checked_at: null,
          next_check_at: valuationAt(600),
        };
      }
      if (change === 'clock') source.after.last_checked_at = valuationAt(89);
      if (change === 'revision') {
        source.after.last_seen_revision = 8;
        source.head_revision = 8;
      }
      expect(validValuationProjection(source)).toBe(false);
    }
  });
  it.each([
    [
      'subject mismatch',
      (e: any) => {
        e.source_projection.subject_reference = hashId(999);
      },
    ],
    [
      'fault on a normal dependency',
      (e: any) => {
        e.assessment = 'fault';
        e.fault = valuationTransition('fault').snapshot.valuation_transition!.fault;
      },
    ],
    [
      'continuing without original fault',
      (e: any) => {
        e.assessment = 'continuing';
      },
    ],
    [
      'unknown semantic status',
      (e: any) => {
        e.assessment = 'new_report';
      },
    ],
    [
      'unrecognized fault cause',
      (e: any) => {
        e.source_projection.after.reason_code = 'VALUATION_REASON_UNRECOGNIZED';
        e.assessment = 'fault';
      },
    ],
    [
      'same platform basis',
      (e: any) => {
        e.basis_event_id = hashId(80010);
      },
    ],
    [
      'future capture install',
      (e: any) => {
        e.capture_started_at = '2026-10-16T08:00:00Z';
      },
    ],
    [
      'history flag drift',
      (e: any) => {
        e.historical = true;
      },
    ],
  ])('rejects %s evidence', (_name, mutate) => {
    const row = valuationTransition();
    mutate(row.snapshot.valuation_transition);
    expect(() => parse(row)).toThrow();
  });
  it('never admits the fixture lifecycle into real scope', () => {
    expect(() => parseIncidentRow(valuationTransition(), 'real', CHECKED)).toThrow();
  });
});

describe('valuation report verification is exact and not report creation', () => {
  it.each([
    [
      'new report outcome',
      (r: any) => {
        r.outcome = 'new_report';
      },
    ],
    [
      'different source event',
      (r: any) => {
        r.source_event_id = 19;
      },
    ],
    [
      'different check',
      (r: any) => {
        r.source_checked_at = valuationAt(121);
      },
    ],
    [
      'different captured revision',
      (r: any) => {
        r.checked_revision = 8;
      },
    ],
    [
      'different head fingerprint',
      (r: any) => {
        r.head_fingerprint = hashId(999);
      },
    ],
    [
      'different report id',
      (r: any) => {
        r.report.report_id = hashId(999);
      },
    ],
    [
      'different input',
      (r: any) => {
        r.report.input_hash = hashId(999);
      },
    ],
    [
      'different reference change',
      (r: any) => {
        r.reference_change = 'changed';
      },
    ],
    [
      'report revision beyond check',
      (r: any) => {
        r.report.account_revision = 10;
      },
    ],
    [
      'report after check',
      (r: any) => {
        r.report.recorded_at = valuationAt(121);
      },
    ],
    [
      'report reversed known time',
      (r: any) => {
        r.report.known_at = valuationAt(80);
      },
    ],
    [
      'zero report sequence',
      (r: any) => {
        r.report.sequence = 0;
      },
    ],
    [
      'private report owner',
      (r: any) => {
        r.report.account_id = 'PRIVATE_OWNER';
      },
    ],
    [
      'private report payload',
      (r: any) => {
        r.report.payload = { holdings: ['PRIVATE'] };
      },
    ],
    [
      'unverified trusted references',
      (r: any) => {
        r.status = 'unverified';
        r.reason = 'INPUT_UNVERIFIED';
      },
    ],
    [
      'numeric report time',
      (r: any) => {
        r.report.recorded_at = 1;
      },
    ],
    [
      'unknown proof mode',
      (r: any) => {
        r.verification = 'report_id_changed';
      },
    ],
  ])('rejects %s', (_name, mutate) => {
    const row = valuationTransition('ready_verified', 20);
    mutate(row.snapshot.valuation_transition!.result);
    expect(() => parse(row)).toThrow();
  });
  it('requires a verified check to be strictly later than the fault', () => {
    const fault = valuationTransition('fault').snapshot.valuation_transition!.fault!;
    fault.occurred_at = valuationAt(120);
    expect(() => parse(valuationTransition('ready_verified', 20, { fault }))).toThrow();
  });
  it('withdraws all financial anchors on ready_unverified', () => {
    const row = valuationTransition('ready_unverified', 20);
    expect(parse(row)).toBe(row);
    row.snapshot.valuation_transition!.result!.head_fingerprint = hashId(999);
    expect(() => parse(row)).toThrow();
  });
  it.each(['head_revision', 'checked_revision'] as const)(
    'does not verify a head below the retained fault %s',
    (field) => {
      const fault = valuationTransition('fault').snapshot.valuation_transition!.fault!;
      fault.origin = 'sample';
      fault.source_event_id = null;
      fault.platform_event_id = hashId(999);
      fault.status = 'sampled_notice';
      fault.reason_code = 'ACCOUNT_JOB_BLOCKED';
      fault[field] = 10;
      expect(() => parse(valuationTransition('ready_verified', 20, { fault }))).toThrow();
    },
  );
  it('does not label a current failed check with an older retained fault', () => {
    const fault = valuationTransition('fault').snapshot.valuation_transition!.fault!;
    const row = valuationTransition('fault', 20, { fault });
    row.version = 2;
    row.snapshot.valuation_transition!.basis_event_id = hashId(999);
    expect(() => parse(row)).toThrow();
  });
});

describe('valuation stream preserves visible identity, fault and legacy references', () => {
  const parseTimeline = (value = valuationTransitionTimeline()) =>
    parseTimelinePage(value, 'fixture', value.items[0].record, value.watermark);
  it.each(['none', 'waiting', 'fault'] as const)(
    'links exact source/ACK history from %s baseline',
    (sample) => {
      const value = valuationTransitionTimeline(sample);
      expect(parseTimeline(value)).toBe(value);
    },
  );
  it.each(['verified', 'unverified'] as const)(
    'carries old %s check with no invented fault through its actual ACK head',
    (verification) => {
      for (const ack of [false, true]) {
        const value = valuationLegacyTimeline(verification, ack);
        expect(parseTimeline(value)).toBe(value);
        expect(value.items[0].record.state).toBe('closed');
        expect(value.items[0].record.snapshot.valuation_transition!.fault).toBeNull();
      }
    },
  );
  it('joins a source to the original sampled fault across a real page boundary', () => {
    const all = valuationTransitionTimeline('fault', 21),
      first = { ...all, items: all.items.slice(0, 20), next_cursor: 'cGFnZS0y' },
      last = { ...all, items: all.items.slice(20) };
    parseTimeline(first);
    expect(
      parseTimelinePage(last, 'fixture', all.items[0].record, all.watermark, {
        cursor: first.next_cursor,
        first,
        previous: first.items.at(-1)!,
        seenEventIds: first.items.map((e) => e.record.event_id),
      }),
    ).toBe(last);
    last.items[0].record.snapshot.task!.account_job!.last_seen_revision = 7;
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
      'erased fault',
      (v: any) => {
        v.items[0].record.snapshot.valuation_transition.fault = null;
        v.items[0].record.state = 'closed';
      },
    ],
    [
      'moved stable binding',
      (v: any) => {
        v.items[0].record.snapshot.valuation_transition.source_projection.identity.binding_fingerprint =
          hashId(999);
      },
    ],
    [
      'reused source id',
      (v: any) => {
        v.items[0].record.snapshot.valuation_transition.source_projection.id = 10;
      },
    ],
    [
      'changed installation',
      (v: any) => {
        v.items[0].record.snapshot.valuation_transition.capture_started_at = valuationAt(-500);
      },
    ],
    [
      'wrong preceding event',
      (v: any) => {
        v.items[0].record.snapshot.valuation_transition.basis_event_id = hashId(999);
      },
    ],
    [
      'manufactured not-reported',
      (v: any) => {
        v.items[0].event_type = 'not_reported';
      },
    ],
    [
      'old legacy reference invented',
      (v: any) => {
        v.items[0].record.snapshot.valuation_transition.legacy_check =
          valuationLegacyTimeline().items[0].record.snapshot.valuation_transition!.legacy_check;
      },
    ],
  ])('rejects %s', (_name, mutate) => {
    const value = valuationTransitionTimeline();
    mutate(value);
    expect(() => parseTimeline(value)).toThrow();
  });
  it.each(['platform_event_id', 'record_fingerprint', 'checked_revision', 'report_id'] as const)(
    'rejects original legacy_check %s drift',
    (key) => {
      const value = valuationLegacyTimeline('verified', true),
        legacy = value.items[0].record.snapshot.valuation_transition!.legacy_check!;
      (legacy as any)[key] = key === 'checked_revision' ? 8 : hashId(999);
      expect(() => parseTimeline(value)).toThrow();
    },
  );
  it('does not turn a previous information-only sample into a sampled fault', () => {
    const value = valuationTransitionTimeline('waiting'),
      row = value.items.at(-2)!.record,
      e = row.snapshot.valuation_transition!;
    e.assessment = 'continuing';
    e.fault = {
      origin: 'sample',
      source_event_id: null,
      platform_event_id: value.items.at(-1)!.record.event_id,
      status: 'sampled_notice',
      reason_code: 'ACCOUNT_JOB_BLOCKED',
      occurred_at: valuationAt(50),
      head_revision: 9,
      checked_revision: 8,
    };
    expect(() => parseTimeline(value)).toThrow();
  });
  it('rejects a source with an otherwise valid but regressed captured head', () => {
    const value = valuationTransitionTimeline(),
      row = value.items[0].record,
      e = row.snapshot.valuation_transition!;
    e.source_projection.head_revision = e.source_projection.after.last_seen_revision = 8;
    e.source_projection.before!.last_seen_revision = 8;
    e.assessment = 'ready_unverified';
    e.result = valuationTransition('ready_unverified', 17).snapshot.valuation_transition!.result;
    row.state = 'unverified';
    expect(parse(row)).toBe(row);
    expect(() => parseTimeline(value)).toThrow();
  });
  it.each(['same-head fingerprint', 'OLD edge', 'new INSERT'] as const)(
    'rejects a valid standalone row with mismatched continuous %s',
    (change) => {
      const value = valuationTransitionTimeline(),
        row = value.items[0].record,
        e = row.snapshot.valuation_transition!;
      if (change === 'same-head fingerprint') {
        e.source_projection.head_fingerprint = hashId(999);
        e.result!.head_fingerprint = hashId(999);
      }
      if (change === 'OLD edge') e.source_projection.before!.next_check_at = valuationAt(2000);
      if (change === 'new INSERT') {
        e.source_projection.operation = 'insert';
        e.source_projection.before = null;
        e.result!.reference_change = 'first';
      }
      expect(parse(row)).toBe(row);
      expect(() => parseTimeline(value)).toThrow();
    },
  );
});
