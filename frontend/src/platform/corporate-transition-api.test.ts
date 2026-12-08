/* eslint-disable @typescript-eslint/no-explicit-any -- Deliberately corrupt external JSON. */
import { describe, expect, it } from 'vitest';
import { parseIncidentPage, parseIncidentRow } from './incident-api';
import {
  parseTimelinePage,
  type TimelinePage,
  type TimelineContinuation,
} from './incident-timeline-api';
import { CHECKED, hashId, page } from './incident-api.test-support';
import {
  CORPORATE_REASONS,
  CORPORATE_WAIT_REASONS,
  corporateNormalWait,
  validCorporateProjection,
  corporateProofProgress,
  type CorporateAssessment,
} from './corporate-transition-api';
import {
  corporateAt,
  corporateProjection,
  corporateTransition,
  corporateTransitionTimeline,
  corporateLegacyTimeline,
  corporateProofGapTimeline,
} from './corporate-transition.test-support';

const parse = (row = corporateTransition()) => parseIncidentRow(row, 'fixture', CHECKED);
const evidence = (row = corporateTransition()) => row.snapshot.corporate_transition!;
describe('strict public corporate lifecycle', () => {
  it('keeps all controlled reasons and 13 dependency waits closed', () => {
    expect(CORPORATE_REASONS).toHaveLength(84);
    expect(new Set(CORPORATE_REASONS).size).toBe(CORPORATE_REASONS.length);
    expect(CORPORATE_WAIT_REASONS).toHaveLength(13);
    for (const reason_code of CORPORATE_WAIT_REASONS)
      expect(corporateNormalWait({ ...corporateProjection().after, reason_code })).toBe(true);
  });
  it.each([
    'waiting',
    'fault',
    'continuing',
    'progress_verified',
    'progress_unverified',
    'ready_verified',
    'ready_unverified',
    'source_unverified',
  ] as CorporateAssessment[])('accepts exact %s state', (assessment) => {
    const row = corporateTransition(assessment, 20);
    expect(parse(row)).toBe(row);
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items).toEqual([row]);
  });
  it('keeps initial unchecked time null, never capture time', () => {
    const row = corporateTransition('waiting', 10, { initial: true });
    expect(parse(row)).toBe(row);
    row.source_occurred_at = evidence(row).source_projection.captured_at;
    expect(() => parse(row)).toThrow();
  });
  it.each(CORPORATE_WAIT_REASONS)(
    'treats dependency %s as normal information not fault',
    (reason_code) => {
      const row = corporateTransition();
      evidence(row).source_projection.after.reason_code = reason_code;
      expect(parse(row)).toBe(row);
    },
  );
  it.each(['first', 'changed', 'unchanged'] as const)(
    'binds exact %s input reference behavior',
    (change) => {
      const row = corporateTransition('ready_verified', 20, { change });
      expect(parse(row)).toBe(row);
      evidence(row).result!.reference_change = change === 'changed' ? 'first' : 'changed';
      expect(() => parse(row)).toThrow();
    },
  );
  it('allows zero phases at revision zero without inventing a latest phase', () => {
    const row = corporateTransition('ready_verified', 20, { revision: 0, phaseCount: 0 });
    expect(parse(row)).toBe(row);
    expect(evidence(row).result!.latest_phase).toBeNull();
  });
  it('preserves a fault on progress; only a later verified ready check recovers', () => {
    const fault = evidence(corporateTransition('fault')).fault!;
    const progress = corporateTransition('progress_verified', 20, { fault });
    expect(parse(progress).state).toBe('waiting');
    const ready = corporateTransition('ready_verified', 20, { fault });
    expect(parse(ready).state).toBe('recovered');
    expect(parse(corporateTransition('ready_verified', 20)).state).toBe('closed');
  });
  it('allows progress at the fault time but never recovery at that same time', () => {
    const fault = evidence(corporateTransition('fault')).fault!,
      progress = corporateTransition('progress_verified', 20, { fault });
    fault.occurred_at = evidence(progress).source_projection.after.last_checked_at!;
    evidence(progress).fault = fault;
    expect(parse(progress)).toBe(progress);
    const ready = corporateTransition('ready_verified', 20, { fault });
    expect(() => parse(ready)).toThrow();
  });
  it.each([
    [
      'private run',
      (s: any) => {
        s.run_id = 'PRIVATE';
      },
    ],
    [
      'private context',
      (s: any) => {
        s.context = { pair_id: 'PRIVATE' };
      },
    ],
    [
      'OLD account',
      (s: any) => {
        s.before.account_id = 'PRIVATE';
      },
    ],
    [
      'NEW account',
      (s: any) => {
        s.after.account_id = 'PRIVATE';
      },
    ],
    [
      'identity actual account',
      (s: any) => {
        s.identity.actual_account_id = 'PRIVATE';
      },
    ],
    [
      'identity pair',
      (s: any) => {
        s.identity.pair_id = hashId(1);
      },
    ],
    [
      'unknown reason',
      (s: any) => {
        s.after.reason_code = 'NEW_REASON';
      },
    ],
    [
      'numeric clock',
      (s: any) => {
        s.after.last_checked_at = 1;
      },
    ],
    [
      'nonUTC clock',
      (s: any) => {
        s.after.last_checked_at = '2026-10-16T15:01:50+08:00';
      },
    ],
    [
      'future check',
      (s: any) => {
        s.after.last_checked_at = corporateAt(1000);
      },
    ],
    [
      'bool revision',
      (s: any) => {
        s.head_revision = true;
      },
    ],
    [
      'real identity',
      (s: any) => {
        s.identity.instrument_id = '600519.SH';
      },
    ],
    [
      'negative id',
      (s: any) => {
        s.id = -1;
      },
    ],
    [
      'unsafe revision',
      (s: any) => {
        s.head_revision = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'wrong relation',
      (s: any) => {
        s.source_relation = 'valuation_jobs';
      },
    ],
    [
      'wrong contract',
      (s: any) => {
        s.contract = 'platform-corporate-source/v1';
      },
    ],
    [
      'false insert',
      (s: any) => {
        s.operation = 'insert';
      },
    ],
    [
      'future head checked',
      (s: any) => {
        s.after.last_seen_revision = s.head_revision + 1;
      },
    ],
    [
      'empty edge',
      (s: any) => {
        s.before = structuredClone(s.after);
      },
    ],
    [
      'old check erased',
      (s: any) => {
        s.before = structuredClone(s.after);
        s.before.last_checked_at = corporateAt(50);
        s.after.last_checked_at = null;
      },
    ],
  ])('rejects %s projection', (_label, mutate) => {
    const s = corporateProjection();
    mutate(s);
    expect(validCorporateProjection(s)).toBe(false);
  });
  it.each([
    [
      'wrong outcome',
      (r: any) => {
        r.outcome = 'check_progress';
      },
    ],
    [
      'wrong source',
      (r: any) => {
        r.source_event_id = 999;
      },
    ],
    [
      'wrong H',
      (r: any) => {
        r.checked_revision = 8;
      },
    ],
    [
      'wrong clock',
      (r: any) => {
        r.source_checked_at = corporateAt(119);
      },
    ],
    [
      'wrong head',
      (r: any) => {
        r.head_fingerprint = hashId(999);
      },
    ],
    [
      'wrong input',
      (r: any) => {
        r.receipt.input_hash = hashId(999);
      },
    ],
    [
      'missing prefix',
      (r: any) => {
        r.prefix_fingerprint = null;
      },
    ],
    [
      'extra private payload',
      (r: any) => {
        r.payload = { account_id: 'PRIVATE' };
      },
    ],
    [
      'unrecognized result',
      (r: any) => {
        r.reason = 'OTHER';
      },
    ],
    [
      'negative count',
      (r: any) => {
        r.phase_counts.record = -1;
      },
    ],
    [
      'bool count',
      (r: any) => {
        r.phase_counts.pay = true;
      },
    ],
    [
      'extra phase',
      (r: any) => {
        r.phase_counts.other = 0;
      },
    ],
    [
      'missing phase',
      (r: any) => {
        delete r.phase_counts.accrue;
      },
    ],
    [
      'unsafe count',
      (r: any) => {
        r.phase_counts.pay = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'counts exceed prefix',
      (r: any) => {
        r.phase_counts.pay = 10;
      },
    ],
    [
      'missing latest',
      (r: any) => {
        r.latest_phase = null;
      },
    ],
    [
      'latest nonexistent count',
      (r: any) => {
        r.phase_counts.split = 0;
      },
    ],
    [
      'future latest revision',
      (r: any) => {
        r.latest_phase.revision = 10;
      },
    ],
    [
      'future latest processing',
      (r: any) => {
        r.latest_phase.processed_at = corporateAt(121);
      },
    ],
    [
      'process before effect',
      (r: any) => {
        r.latest_phase.effective_at = corporateAt(100);
      },
    ],
    [
      'unknown phase',
      (r: any) => {
        r.latest_phase.phase = 'dividend';
      },
    ],
    [
      'private phase',
      (r: any) => {
        r.latest_phase.account_id = 'PRIVATE';
      },
    ],
    [
      'ready remaining',
      (r: any) => {
        r.remaining_phase_count = 1;
      },
    ],
    [
      'wrong phase digest',
      (r: any) => {
        r.phases_fingerprint = 'bad';
      },
    ],
    [
      'future receipt',
      (r: any) => {
        r.receipt.recorded_at = corporateAt(121);
      },
    ],
    [
      'receipt before available',
      (r: any) => {
        r.receipt.available_at = corporateAt(80);
      },
    ],
    [
      'expired receipt',
      (r: any) => {
        r.receipt.valid_until = corporateAt(120);
      },
    ],
    [
      'coverage starts later',
      (r: any) => {
        r.receipt.covered_from = corporateAt(121);
      },
    ],
    [
      'coverage ends earlier',
      (r: any) => {
        r.receipt.covered_through = corporateAt(119);
      },
    ],
    [
      'valid outside coverage',
      (r: any) => {
        r.receipt.valid_until = corporateAt(2001);
      },
    ],
    [
      'wrong receipt gate',
      (r: any) => {
        r.receipt.verification = 'hash_and_metadata';
      },
    ],
    [
      'wrong proof type',
      (r: any) => {
        r.verification = 'captured_check_and_reproduced_report';
      },
    ],
  ])('withdraws %s result', (_label, mutate) => {
    const row = corporateTransition('ready_verified', 20);
    mutate(evidence(row).result);
    expect(() => parse(row)).toThrow();
  });
  it.each(['progress_unverified', 'ready_unverified'] as const)(
    'withdraws every financial anchor for %s',
    (assessment) => {
      const row = corporateTransition(assessment, 20);
      expect(parse(row)).toBe(row);
      evidence(row).result!.phase_counts = { record: 0, accrue: 0, pay: 0, split: 0 };
      expect(() => parse(row)).toThrow();
    },
  );
  it('does not recover merely because ready has an unverified result', () => {
    const row = corporateTransition('ready_unverified', 20);
    row.state = 'recovered';
    expect(() => parse(row)).toThrow();
  });
  it('rejects fake source faults from dependency waiting', () => {
    const row = corporateTransition('fault');
    evidence(row).fault!.reason_code = 'COVERAGE_UNPROVEN';
    evidence(row).source_projection.after.reason_code = 'COVERAGE_UNPROVEN';
    expect(() => parse(row)).toThrow();
  });
});
describe('corporate stream continuity and old evidence handoff', () => {
  it.each(['none', 'waiting', 'fault'] as const)(
    'accepts %s baseline, preserved fault, progress and ACK',
    (sample) => {
      const timeline = corporateTransitionTimeline(sample);
      expect(
        parseTimelinePage(timeline, 'fixture', timeline.items[0].record, timeline.watermark),
      ).toEqual(timeline);
    },
  );
  it.each(['verified', 'unverified'] as const)(
    'preserves %s legacy check without creating fault',
    (verification) => {
      const timeline = corporateLegacyTimeline(verification, true);
      expect(
        parseTimelinePage(timeline, 'fixture', timeline.items[0].record, timeline.watermark),
      ).toEqual(timeline);
      expect(evidence(timeline.items[0].record).fault).toBeNull();
    },
  );
  it.each([
    [
      'erased old fault',
      (e: any) => {
        e.fault = null;
      },
    ],
    [
      'fault clock regression',
      (e: any) => {
        e.fault.occurred_at = corporateAt(1);
      },
    ],
    [
      'changed identity',
      (e: any) => {
        e.source_projection.identity.binding_fingerprint = hashId(900);
      },
    ],
    [
      'changed source subject',
      (e: any) => {
        e.source_projection.subject_reference = hashId(900);
      },
    ],
    [
      'same H changed head',
      (e: any) => {
        e.source_projection.head_revision = 9;
        e.source_projection.after.last_seen_revision = 9;
        e.result.checked_revision = 9;
        e.result.latest_phase.revision = 9;
        e.source_projection.head_fingerprint = hashId(900);
        e.result.head_fingerprint = hashId(900);
      },
    ],
    [
      'different OLD',
      (e: any) => {
        e.source_projection.before.next_check_at = corporateAt(1900);
      },
    ],
    [
      'new insertion',
      (e: any) => {
        e.source_projection.before = null;
        e.source_projection.operation = 'insert';
      },
    ],
    [
      'changed installation',
      (e: any) => {
        e.capture_started_at = corporateAt(-500);
      },
    ],
    [
      'basis not actual head',
      (e: any) => {
        e.basis_event_id = hashId(99999);
      },
    ],
  ])('rejects %s across source records', (_label, mutate) => {
    const timeline = corporateTransitionTimeline('fault');
    mutate(evidence(timeline.items[0].record));
    expect(() =>
      parseTimelinePage(timeline, 'fixture', timeline.items[0].record, timeline.watermark),
    ).toThrow();
  });
  it('rejects a legacy check rewritten to invented sampled failure', () => {
    const t = corporateLegacyTimeline('verified', true);
    evidence(t.items[0].record).legacy_check!.receipt_id = hashId(9999);
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
  it('rejects absence overwriting durable source evidence', () => {
    const t = corporateTransitionTimeline();
    t.items[0].event_type = 'not_reported';
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
  it('checks cross-page continuity rather than trusting each valid page alone', () => {
    const t = corporateTransitionTimeline('fault', 21),
      head = { ...t, items: t.items.slice(0, 20), next_cursor: 'Y3Vyc29y' },
      tail = { ...t, items: t.items.slice(20) };
    expect(parseTimelinePage(head, 'fixture', head.items[0].record, t.watermark)).toEqual(head);
    const continuation = {
      cursor: head.next_cursor,
      first: head,
      previous: head.items.at(-1)!,
      seenEventIds: head.items.map((x) => x.record.event_id),
    };
    expect(
      parseTimelinePage(tail, 'fixture', head.items[0].record, t.watermark, continuation),
    ).toEqual(tail);
    tail.items[0].record.snapshot.task!.account_job!.currency = 'USD';
    expect(() =>
      parseTimelinePage(tail, 'fixture', head.items[0].record, t.watermark, continuation),
    ).toThrow();
  });
  it.each(['pay', 'accrue'] as const)('rejects impossible dividend %s count ordering', (key) => {
    const row = corporateTransition('ready_verified', 20);
    evidence(row).result!.phase_counts![key] = 2;
    expect(() => parse(row)).toThrow();
  });
  it('permits remaining work to vary without claiming monotonic economic coverage', () => {
    const prior = evidence(corporateTransition('progress_verified', 20)),
      next = structuredClone(prior);
    next.result!.remaining_phase_count = 6;
    expect(corporateProofProgress(next, prior)).toBe(true);
  });
  it.each([
    [
      'decreased count',
      (e: any) => {
        e.result.phase_counts.record = 0;
      },
    ],
    [
      'same H increased phases',
      (e: any) => {
        e.result.phase_counts.pay = 1;
        e.result.phase_counts.split = 1;
      },
    ],
    [
      'same count changed phase hash',
      (e: any) => {
        e.result.phases_fingerprint = hashId(777);
      },
    ],
    [
      'same count changed latest',
      (e: any) => {
        e.result.latest_phase.fact_reference = hashId(777);
      },
    ],
    [
      'larger H unchanged counts rewrites latest',
      (e: any) => {
        e.source_projection.head_revision++;
        e.result.latest_phase.revision++;
      },
    ],
    [
      'growth without later latest',
      (e: any) => {
        e.source_projection.head_revision += 2;
        e.result.phase_counts.pay = 1;
        e.result.phases_fingerprint = hashId(777);
      },
    ],
    [
      'growth reuses phase hash',
      (e: any) => {
        e.source_projection.head_revision += 2;
        e.result.phase_counts.pay = 1;
        e.result.latest_phase.revision++;
      },
    ],
  ])('rejects verified proof continuity %s', (_label, mutate) => {
    const previous = evidence(corporateTransition('progress_verified', 20)),
      next = structuredClone(previous);
    mutate(next);
    expect(corporateProofProgress(next, previous)).toBe(false);
  });
  it('allows an actual larger prefix to add phases without calling them this-check creations', () => {
    const previous = evidence(corporateTransition('progress_verified', 20)),
      next = evidence(corporateTransition('ready_verified', 21, { revision: 11 }));
    next.result!.phases_fingerprint = hashId(999);
    expect(corporateProofProgress(next, previous)).toBe(true);
  });
});

function gapPage(timeline: TimelinePage, offset: number): TimelinePage {
  return {
    ...timeline,
    items: timeline.items.slice(offset, offset + 20),
    next_cursor: offset + 20 < timeline.total_events ? `cGFnZQ${offset === 0 ? 'AA' : 'AB'}` : null,
  };
}
function gapContinuation(timeline: TimelinePage, offset: number): TimelineContinuation {
  const loaded = timeline.items.slice(0, offset),
    first = gapPage(timeline, 0);
  return {
    cursor: gapPage(timeline, offset - 20).next_cursor!,
    first,
    previous: loaded.at(-1)!,
    seenEventIds: loaded.map((x) => x.record.event_id),
    loadedEntries: loaded,
  };
}
describe('retained verified corporate anchors across gaps and complete loaded prefixes', () => {
  it.each([false, true])(
    'accepts legitimate same/growing prefixes across fault unknown and ACK (%s)',
    (growth) => {
      const t = corporateProofGapTimeline(8, growth);
      expect(parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toEqual(t);
    },
  );
  it.each([
    [
      'phase set replacement',
      (e: any) => {
        e.result.phases_fingerprint = hashId(985);
      },
    ],
    [
      'prefix replacement',
      (e: any) => {
        e.result.prefix_fingerprint = hashId(986);
      },
    ],
    [
      'latest phase replacement',
      (e: any) => {
        e.result.latest_phase.fact_reference = hashId(987);
      },
    ],
    [
      'same H phase growth',
      (e: any) => {
        e.result.phase_counts.record = 2;
      },
    ],
    [
      'phase rollback',
      (e: any) => {
        e.result.phase_counts.accrue = 0;
        e.result.latest_phase.phase = 'record';
      },
    ],
  ])('rejects %s hidden by intervening records', (_label, mutate) => {
    const t = corporateProofGapTimeline(8, false);
    mutate(evidence(t.items[0].record));
    expect(parse(t.items[0].record)).toBe(t.items[0].record);
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
  it('compares proof across three pages, not just the previous entry or first page', () => {
    const t = corporateProofGapTimeline(45, true),
      outer = t.items[0].record;
    expect(parseTimelinePage(gapPage(t, 0), 'fixture', outer, t.watermark)).toEqual(gapPage(t, 0));
    expect(
      parseTimelinePage(gapPage(t, 20), 'fixture', outer, t.watermark, gapContinuation(t, 20)),
    ).toEqual(gapPage(t, 20));
    expect(
      parseTimelinePage(gapPage(t, 40), 'fixture', outer, t.watermark, gapContinuation(t, 40)),
    ).toEqual(gapPage(t, 40));
  });
  it('rejects old proof replacement only revealed on the third page', () => {
    const t = corporateProofGapTimeline(45, false),
      outer = t.items[0].record;
    evidence(t.items.at(-1)!.record).result!.prefix_fingerprint = hashId(999);
    expect(
      parseTimelinePage(gapPage(t, 20), 'fixture', outer, t.watermark, gapContinuation(t, 20)),
    ).toEqual(gapPage(t, 20));
    expect(() =>
      parseTimelinePage(gapPage(t, 40), 'fixture', outer, t.watermark, gapContinuation(t, 40)),
    ).toThrow();
  });
  it('permits missing optional prefix only for the exact first continuation', () => {
    const t = corporateProofGapTimeline(45, true),
      outer = t.items[0].record,
      first = gapContinuation(t, 20),
      third = gapContinuation(t, 40);
    delete first.loadedEntries;
    delete third.loadedEntries;
    expect(parseTimelinePage(gapPage(t, 20), 'fixture', outer, t.watermark, first)).toEqual(
      gapPage(t, 20),
    );
    expect(() => parseTimelinePage(gapPage(t, 40), 'fixture', outer, t.watermark, third)).toThrow();
  });
  it.each([
    [
      'missing prefix entry',
      (c: any) => {
        c.loadedEntries.splice(5, 1);
      },
    ],
    [
      'wrong seen ordering',
      (c: any) => {
        [c.seenEventIds[4], c.seenEventIds[5]] = [c.seenEventIds[5], c.seenEventIds[4]];
      },
    ],
    [
      'changed first retained entry',
      (c: any) => {
        c.loadedEntries[0] = structuredClone(c.loadedEntries[0]);
        c.loadedEntries[0].record.recorded_at = corporateAt(999);
      },
    ],
    [
      'changed previous retained entry',
      (c: any) => {
        c.previous = structuredClone(c.previous);
        c.previous.record.recorded_at = corporateAt(999);
      },
    ],
    [
      'broken middle link',
      (c: any) => {
        c.loadedEntries[25] = structuredClone(c.loadedEntries[25]);
        c.loadedEntries[25].previous_event_id = hashId(1);
      },
    ],
    [
      'invalid middle row',
      (c: any) => {
        c.loadedEntries[25] = null;
      },
    ],
    [
      'fabricated first page',
      (c: any) => {
        c.first = structuredClone(c.first);
        c.first.items[0].record.version = 100;
      },
    ],
  ])('rejects %s in continuation history', (_label, mutate) => {
    const t = corporateProofGapTimeline(45, true),
      c = gapContinuation(t, 40);
    mutate(c);
    expect(() =>
      parseTimelinePage(gapPage(t, 40), 'fixture', t.items[0].record, t.watermark, c),
    ).toThrow();
  });
});
