/* eslint-disable @typescript-eslint/no-explicit-any -- Deliberately corrupt public JSON. */
import { describe, expect, it } from 'vitest';
import { parseIncidentRow, parseIncidentPage } from './incident-api';
import {
  parseTimelinePage,
  type TimelinePage,
  type TimelineContinuation,
} from './incident-timeline-api';
import { CHECKED, hashId, page } from './incident-api.test-support';
import {
  COMPARISON_REASONS,
  COMPARISON_WAIT_REASONS,
  type ComparisonAssessment,
} from './comparison-transition-api';
import {
  comparisonAt,
  comparisonTransition,
  comparisonTransitionTimeline,
  comparisonLegacyTimeline,
} from './comparison-transition.test-support';
const evidence = (row = comparisonTransition()) => row.snapshot.comparison_transition!;
const parse = (row = comparisonTransition()) => parseIncidentRow(row, 'fixture', CHECKED);
describe('strict comparison public projection and result contracts', () => {
  it('matches 57 controlled reasons and four normal dependency waits', () => {
    expect(COMPARISON_REASONS).toHaveLength(57);
    expect(new Set(COMPARISON_REASONS).size).toBe(57);
    expect(COMPARISON_WAIT_REASONS).toHaveLength(4);
  });
  it.each([
    'waiting',
    'fault',
    'continuing',
    'incomplete_verified',
    'incomplete_unverified',
    'ready_verified',
    'ready_unverified',
    'source_unverified',
  ] as ComparisonAssessment[])('accepts %s with its exact state', (a) => {
    const row = comparisonTransition(a, 20);
    expect(parse(row)).toBe(row);
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items).toEqual([row]);
  });
  it.each(COMPARISON_WAIT_REASONS)('keeps normal dependency %s fault-free', (reason) => {
    const row = comparisonTransition();
    evidence(row).source_projection.after.reason_code = reason;
    expect(parse(row)).toBe(row);
  });
  it('keeps initial unchecked time null', () => {
    const row = comparisonTransition('waiting', 10, { initial: true });
    expect(parse(row)).toBe(row);
    row.source_occurred_at = evidence(row).source_projection.captured_at;
    expect(() => parse(row)).toThrow();
  });
  it('preserves zero H/W witnesses without treating missing valuations as fake hashes', () => {
    const row = comparisonTransition('ready_verified', 20, { zero: true });
    expect(parse(row)).toBe(row);
    expect(evidence(row).source_projection.strategy.valuation_fingerprint).toBeNull();
  });
  it('reproduces incomplete quality without recovering the original fault', () => {
    const fault = evidence(comparisonTransition('fault')).fault!,
      row = comparisonTransition('incomplete_verified', 20, { fault });
    expect(parse(row).state).toBe('waiting');
    row.state = 'recovered';
    expect(() => parse(row)).toThrow();
  });
  it('requires a strictly later complete check but allows equal-clock incomplete evidence', () => {
    const fault = evidence(comparisonTransition('fault')).fault!;
    fault.occurred_at = comparisonAt(120);
    expect(parse(comparisonTransition('incomplete_verified', 20, { fault })).state).toBe('waiting');
    expect(() => parse(comparisonTransition('ready_verified', 20, { fault }))).toThrow();
  });
  it.each(['first', 'changed', 'unchanged'] as const)(
    'preserves %s reference behavior, never creation semantics',
    (change) => {
      expect(parse(comparisonTransition('ready_verified', 20, { change }))).toBeTruthy();
    },
  );
  it.each([
    [
      'run ID',
      (s: any) => {
        s.run_id = 'PRIVATE_PAIR';
      },
    ],
    [
      'pair',
      (s: any) => {
        s.pair_id = hashId(9);
      },
    ],
    [
      'private context',
      (s: any) => {
        s.context = { benchmark_account_id: 'PRIVATE' };
      },
    ],
    [
      'hidden account',
      (s: any) => {
        s.identity.benchmark_account_id = 'PRIVATE';
      },
    ],
    [
      'OLD owner',
      (s: any) => {
        s.before.account_id = 'PRIVATE';
      },
    ],
    [
      'NEW owner',
      (s: any) => {
        s.after.account_id = 'PRIVATE';
      },
    ],
    [
      'wrong relation',
      (s: any) => {
        s.source_relation = 'valuation_jobs';
      },
    ],
    [
      'bool H',
      (s: any) => {
        s.strategy.head_revision = true;
      },
    ],
    [
      'negative W',
      (s: any) => {
        s.benchmark.valuation_sequence = -1;
      },
    ],
    [
      'zero W with reference',
      (s: any) => {
        s.strategy.valuation_sequence = 0;
      },
    ],
    [
      'positive W without witness',
      (s: any) => {
        s.strategy.valuation_fingerprint = null;
      },
    ],
    [
      'unsafe sequence',
      (s: any) => {
        s.id = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'real instrument',
      (s: any) => {
        s.identity.instrument_id = '600519.SH';
      },
    ],
    [
      'unknown reason',
      (s: any) => {
        s.after.reason_code = 'OTHER';
      },
    ],
    [
      'numeric clock',
      (s: any) => {
        s.captured_at = 1;
      },
    ],
    [
      'nonUTC clock',
      (s: any) => {
        s.captured_at = '2026-10-16T15:03:30+08:00';
      },
    ],
    [
      'future check',
      (s: any) => {
        s.after.last_checked_at = comparisonAt(999);
      },
    ],
    [
      'nonedge',
      (s: any) => {
        s.before = structuredClone(s.after);
      },
    ],
    [
      'false insert',
      (s: any) => {
        s.operation = 'insert';
      },
    ],
    [
      'erased check',
      (s: any) => {
        s.before = { ...s.after, last_checked_at: comparisonAt(90) };
        s.after.last_checked_at = null;
      },
    ],
    [
      'unchecked anchors',
      (s: any) => {
        s.after.last_checked_at = null;
      },
    ],
    [
      'not current checked H',
      (s: any) => {
        s.after.last_strategy_revision = 8;
      },
    ],
    [
      'not current checked W',
      (s: any) => {
        s.after.last_benchmark_valuation_sequence = 28;
      },
    ],
    [
      'future OLD H',
      (s: any) => {
        s.before = { ...s.after, last_checked_at: comparisonAt(90), last_strategy_revision: 10 };
      },
    ],
  ])('rejects projection %s', (_label, mutate) => {
    const row = comparisonTransition();
    mutate(evidence(row).source_projection);
    expect(() => parse(row)).toThrow();
  });
  it.each([
    [
      'wrong source',
      (r: any) => {
        r.source_event_id = 888;
      },
    ],
    [
      'wrong status',
      (r: any) => {
        r.outcome = 'incomplete_report';
      },
    ],
    [
      'wrong input',
      (r: any) => {
        r.report.input_hash = hashId(9);
      },
    ],
    [
      'wrong report',
      (r: any) => {
        r.report.report_id = hashId(9);
      },
    ],
    [
      'wrong check',
      (r: any) => {
        r.source_checked_at = comparisonAt(119);
      },
    ],
    [
      'wrong H',
      (r: any) => {
        r.strategy.head_revision = 8;
      },
    ],
    [
      'wrong W',
      (r: any) => {
        r.benchmark.valuation_sequence = 28;
      },
    ],
    [
      'wrong captured head',
      (r: any) => {
        r.strategy.head_fingerprint = hashId(9);
      },
    ],
    [
      'wrong captured valuation',
      (r: any) => {
        r.benchmark.valuation_fingerprint = hashId(9);
      },
    ],
    [
      'missing prefix',
      (r: any) => {
        r.strategy.prefix_fingerprint = null;
      },
    ],
    [
      'extra payload',
      (r: any) => {
        r.report.points = [];
      },
    ],
    [
      'extra money',
      (r: any) => {
        r.quality.nav = '1';
      },
    ],
    [
      'raw report pair',
      (r: any) => {
        r.report.pair_id = hashId(9);
      },
    ],
    [
      'empty interval',
      (r: any) => {
        r.report.start_at = r.report.end_at;
      },
    ],
    [
      'wrong timeorder',
      (r: any) => {
        r.report.known_at = comparisonAt(80);
      },
    ],
    [
      'future receipt',
      (r: any) => {
        r.report.recorded_at = comparisonAt(121);
      },
    ],
    [
      'invalid proof type',
      (r: any) => {
        r.verification = 'hash_and_heads';
      },
    ],
    [
      'unknown proof reason',
      (r: any) => {
        r.reason = 'OTHER';
      },
    ],
    [
      'mismatched report H',
      (r: any) => {
        r.report.strategy_revision = 8;
      },
    ],
    [
      'mismatched report W',
      (r: any) => {
        r.report.benchmark_valuation_sequence = 28;
      },
    ],
    [
      'invalid reference change',
      (r: any) => {
        r.reference_change = 'changed';
      },
    ],
  ])('rejects result %s', (_label, mutate) => {
    const row = comparisonTransition('ready_verified', 20);
    mutate(evidence(row).result);
    expect(() => parse(row)).toThrow();
  });
  it.each([
    [
      'one point',
      (q: any) => {
        q.point_count = 1;
      },
    ],
    [
      'bool points',
      (q: any) => {
        q.point_count = true;
      },
    ],
    [
      'unsafe counts',
      (q: any) => {
        q.strategy.complete = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'negative points',
      (q: any) => {
        q.strategy.missing = -1;
      },
    ],
    [
      'extra category',
      (q: any) => {
        q.strategy.pending = 1;
      },
    ],
    [
      'missing category',
      (q: any) => {
        delete q.benchmark.invalid;
      },
    ],
    [
      'wrong side sum',
      (q: any) => {
        q.strategy.complete = 1;
      },
    ],
    [
      'comparable exceeds total',
      (q: any) => {
        q.comparable_points = 4;
      },
    ],
    [
      'comparable exceeds complete side',
      (q: any) => {
        q.comparable_points = 2;
      },
    ],
    [
      'price mismatch exceeds gaps',
      (q: any) => {
        q.price_mismatch_points = 3;
      },
    ],
    [
      'fully comparable labelled incomplete',
      (q: any) => {
        q.strategy = { complete: 3, missing: 0, incomplete: 0, invalid: 0 };
        q.benchmark = { ...q.strategy };
        q.comparable_points = 3;
        q.price_mismatch_points = 0;
      },
    ],
  ])('rejects impossible quality %s', (_label, mutate) => {
    const row = comparisonTransition('incomplete_verified', 20);
    mutate(evidence(row).result!.quality);
    expect(() => parse(row)).toThrow();
  });
  it('requires complete quality for a complete result', () => {
    const row = comparisonTransition('ready_verified', 20);
    evidence(row).result!.quality!.comparable_points = 2;
    expect(() => parse(row)).toThrow();
  });
  it.each(['incomplete_unverified', 'ready_unverified'] as const)(
    'withdraws all anchors for %s',
    (a) => {
      const row = comparisonTransition(a, 20);
      expect(parse(row)).toBe(row);
      evidence(row).result!.quality = {
        point_count: 2,
        comparable_points: 0,
        strategy: { complete: 0, missing: 2, incomplete: 0, invalid: 0 },
        benchmark: { complete: 0, missing: 2, incomplete: 0, invalid: 0 },
        price_mismatch_points: 0,
      };
      expect(() => parse(row)).toThrow();
    },
  );
  it('does not turn known incompleteness into a new source fault', () => {
    const row = comparisonTransition('fault');
    evidence(row).source_projection.after.reason_code = 'COMPARISON_INCOMPLETE';
    evidence(row).fault!.reason_code = 'COMPARISON_INCOMPLETE';
    expect(() => parse(row)).toThrow();
  });
  it('does not misclassify blocked incomplete reason as an execution fault', () => {
    const row = comparisonTransition('source_unverified');
    evidence(row).source_projection.after.status = 'blocked';
    evidence(row).source_projection.after.reason_code = 'COMPARISON_INCOMPLETE';
    expect(parse(row)).toBe(row);
  });
  it.each(['zero-comparable', 'all-missing'] as const)(
    'rejects %s quality that erases the comparable inception',
    (kind) => {
      const row = comparisonTransition('incomplete_verified', 20),
        q = evidence(row).result!.quality!;
      q.comparable_points = 0;
      if (kind === 'all-missing') {
        q.strategy = { complete: 0, missing: 3, incomplete: 0, invalid: 0 };
        q.benchmark = { ...q.strategy };
      }
      expect(() => parse(row)).toThrow();
    },
  );
  it('permits fully complete source points to be incomparable only through enough price mismatches', () => {
    const row = comparisonTransition('incomplete_verified', 20),
      q = evidence(row).result!.quality!;
    q.strategy = { complete: 3, missing: 0, incomplete: 0, invalid: 0 };
    q.benchmark = { ...q.strategy };
    q.price_mismatch_points = 2;
    expect(parse(row)).toBe(row);
    q.price_mismatch_points = 1;
    expect(() => parse(row)).toThrow();
  });
});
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
describe('comparison source history immutable witnesses and report reuse', () => {
  it.each(['none', 'waiting', 'fault'] as const)(
    'accepts %s baseline and A to B to original A',
    (sample) => {
      const t = comparisonTransitionTimeline(sample);
      expect(parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toEqual(t);
      expect(evidence(t.items[0].record).result!.reference_change).toBe('changed');
    },
  );
  it.each(['verified', 'unverified'] as const)(
    'retains exact %s legacy references without fake fault',
    (verification) => {
      const t = comparisonLegacyTimeline(verification);
      expect(parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toEqual(t);
      expect(evidence(t.items[0].record).fault).toBeNull();
    },
  );
  it.each([
    [
      'source H fork',
      (e: any) => {
        e.source_projection.strategy.head_fingerprint = hashId(99);
        e.result.strategy.head_fingerprint = hashId(99);
      },
    ],
    [
      'source W fork',
      (e: any) => {
        e.source_projection.benchmark.valuation_fingerprint = hashId(99);
        e.result.benchmark.valuation_fingerprint = hashId(99);
      },
    ],
    [
      'prefix fork',
      (e: any) => {
        e.result.strategy.prefix_fingerprint = hashId(99);
      },
    ],
    [
      'erased fault',
      (e: any) => {
        e.fault = null;
      },
    ],
    [
      'fault regressed',
      (e: any) => {
        e.fault.occurred_at = comparisonAt(1);
      },
    ],
    [
      'changed identity',
      (e: any) => {
        e.source_projection.identity.binding_fingerprint = hashId(99);
      },
    ],
    [
      'wrong OLD',
      (e: any) => {
        e.source_projection.before.next_check_at = comparisonAt(1800);
      },
    ],
    [
      'wrong basis',
      (e: any) => {
        e.basis_event_id = hashId(99);
      },
    ],
  ])('rejects %s through intervening records', (_label, mutate) => {
    const t = comparisonTransitionTimeline('none');
    mutate(evidence(t.items[0].record));
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
  it.each([
    [
      'report payload',
      (r: any) => {
        r.report.payload_hash = hashId(99);
      },
    ],
    [
      'report original receipt',
      (r: any) => {
        r.report.recorded_at = comparisonAt(80);
      },
    ],
    [
      'report allocated sequence',
      (r: any) => {
        r.report.sequence = 99;
      },
    ],
    [
      'quality',
      (r: any) => {
        r.quality.strategy = { complete: 1, missing: 2, incomplete: 0, invalid: 0 };
      },
    ],
    [
      'price mismatch count',
      (r: any) => {
        r.quality.price_mismatch_points = 0;
      },
    ],
  ])('rejects reused report ID with changed %s across A B A', (_label, mutate) => {
    const t = comparisonTransitionTimeline('none');
    mutate(evidence(t.items.at(-1)!.record).result);
    expect(parse(t.items.at(-1)!.record)).toBeTruthy();
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
  it('keeps prefix and every report reuse across three pages', () => {
    const t = comparisonTransitionTimeline('none', 45);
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
  });
  it('compares immutable original report clocks at microsecond precision, not spelling', () => {
    const t = comparisonTransitionTimeline('none');
    evidence(t.items.at(-1)!.record).result!.report!.recorded_at =
      '2026-10-16T07:01:10.000000+00:00';
    expect(parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toEqual(t);
    evidence(t.items.at(-1)!.record).result!.report!.recorded_at =
      '2026-10-16T07:01:10.000001+00:00';
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
  it.each(['prefix', 'quality'] as const)(
    'rejects old %s drift revealed only by page three',
    (field) => {
      const t = comparisonTransitionTimeline('none', 45),
        r = evidence(t.items.at(-1)!.record).result!;
      if (field === 'prefix') r.benchmark!.prefix_fingerprint = hashId(99);
      else r.quality!.price_mismatch_points = 0;
      expect(
        parseTimelinePage(
          chunk(t, 20),
          'fixture',
          t.items[0].record,
          t.watermark,
          continuation(t, 20),
        ),
      ).toEqual(chunk(t, 20));
      expect(() =>
        parseTimelinePage(
          chunk(t, 40),
          'fixture',
          t.items[0].record,
          t.watermark,
          continuation(t, 40),
        ),
      ).toThrow();
    },
  );
  it('refuses absence to overwrite durable comparison history', () => {
    const t = comparisonTransitionTimeline();
    t.items[0].event_type = 'not_reported';
    expect(() => parseTimelinePage(t, 'fixture', t.items[0].record, t.watermark)).toThrow();
  });
});
