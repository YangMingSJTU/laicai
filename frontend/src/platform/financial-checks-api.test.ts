import { describe, expect, it } from 'vitest';
import { parseIncidentRow, type IncidentRow } from './incident-api';
import { parseTimelinePage } from './incident-timeline-api';
import { CHECKED, hashId } from './incident-api.test-support';
import {
  checkEvidence,
  financialCheckIncident,
  financialCheckTimeline,
  type FinancialCheckKind,
} from './financial-checks.test-support';

const kinds: FinancialCheckKind[] = ['corporate_action', 'account_comparison'];
const parseTimeline = (value: ReturnType<typeof financialCheckTimeline>) =>
  parseTimelinePage(value, 'fixture', value.items[0].record, value.watermark);
describe.each(kinds)('%s sealed observation', (kind) => {
  it.each(['verified', 'unverified'] as const)(
    'accepts the closed %s shape without legacy null fields',
    (state) => {
      const row = financialCheckIncident(kind, state);
      expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
      expect(Object.keys(row.snapshot)).toEqual([
        'contract',
        kind === 'corporate_action' ? 'corporate' : 'comparison',
      ]);
    },
  );
  it.each([
    ['missing contract', (r: IncidentRow) => Reflect.deleteProperty(r.snapshot, 'contract')],
    ['extra legacy key', (r: IncidentRow) => Object.assign(r.snapshot, { task: null })],
    ['mixed variant', (r: IncidentRow) => Object.assign(r.snapshot, { valuation: {} })],
    ['unknown contract', (r: IncidentRow) => Object.assign(r.snapshot, { contract: 'private/v2' })],
    [
      'missing fp',
      (r: IncidentRow) => Reflect.deleteProperty(checkEvidence(r), 'record_fingerprint'),
    ],
    ['extra payload', (r: IncidentRow) => Object.assign(checkEvidence(r), { payload: 'PRIVATE' })],
    [
      'wrong source kind',
      (r: IncidentRow) => {
        r.binding.source_key = 'backtest';
      },
    ],
    [
      'wrong source type',
      (r: IncidentRow) => {
        r.binding.source_type = 'scan';
      },
    ],
    [
      'shared scope',
      (r: IncidentRow) => {
        r.binding.source_scope = 'shared';
      },
    ],
    [
      'real instrument',
      (r: IncidentRow) => {
        r.binding.instrument_id = 'XSHG:510300';
      },
    ],
    [
      'bad identity',
      (r: IncidentRow) => {
        r.binding.instrument_id = 'TEST:private space';
      },
    ],
    [
      'noncanonical owner',
      (r: IncidentRow) => {
        checkEvidence(r).object_id = 'PRIVATE';
      },
    ],
    [
      'bad currency',
      (r: IncidentRow) => {
        checkEvidence(r).currency = 'cny';
      },
    ],
    [
      'bad basis',
      (r: IncidentRow) => {
        checkEvidence(r).basis_event_id = r.event_id;
      },
    ],
    [
      'first event',
      (r: IncidentRow) => {
        r.version = 1;
      },
    ],
    [
      'historical terminal',
      (r: IncidentRow) => {
        r.history_terminal = true;
      },
    ],
    [
      'open verified',
      (r: IncidentRow) => {
        r.state = 'open';
      },
    ],
    [
      'unknown verifier',
      (r: IncidentRow) => Object.assign(checkEvidence(r), { verification: 'replayed' }),
    ],
    [
      'wrong reason',
      (r: IncidentRow) =>
        Object.assign(checkEvidence(r), { reason_code: 'VALUATION_REPORT_VERIFIED' }),
    ],
    [
      'source occurrence',
      (r: IncidentRow) => {
        r.source_occurred_at = '2026-10-16T07:40:00Z';
      },
    ],
    [
      'same reference',
      (r: IncidentRow) => {
        checkEvidence(r).reference_at = checkEvidence(r).source_checked_at!;
      },
    ],
    [
      'future source microsecond',
      (r: IncidentRow) => {
        checkEvidence(r).source_checked_at = '2026-10-16T07:41:00.000001Z';
      },
    ],
    [
      'same next plan',
      (r: IncidentRow) => {
        checkEvidence(r).next_check_at = checkEvidence(r).source_checked_at;
      },
    ],
    [
      'nonUTC reference',
      (r: IncidentRow) => {
        checkEvidence(r).reference_at = '2026-10-16T15:00:00+08:00';
      },
    ],
    [
      'nonUTC source',
      (r: IncidentRow) => {
        checkEvidence(r).source_checked_at = '2026-10-16T15:40:00+08:00';
      },
    ],
    [
      'nonUTC plan',
      (r: IncidentRow) => {
        checkEvidence(r).next_check_at = '2026-10-16T16:40:00+08:00';
      },
    ],
  ] as const)('rejects %s', (_label, mutate) => {
    const row = financialCheckIncident(kind);
    mutate(row);
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it('does not grant financial TEST evidence to a real request', () => {
    const row = financialCheckIncident(kind);
    row.binding.source_scope = 'real';
    row.binding.instrument_id = 'XSHG:510300';
    expect(() => parseIncidentRow(row, 'real', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it.each([
    'source_checked_at',
    'next_check_at',
    kind === 'corporate_action' ? 'checked_revision' : 'checked_strategy_revision',
    kind === 'corporate_action' ? 'receipt' : 'report',
  ])('rejects unverified %s exposure', (field) => {
    const row = financialCheckIncident(kind, 'unverified');
    Reflect.set(
      checkEvidence(row),
      field,
      Reflect.get(checkEvidence(financialCheckIncident(kind)), field),
    );
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it.each(['acknowledged', 'not_reported'] as const)(
    'accepts a literal %s copy without rewriting its basis/reference',
    (copy) => {
      for (const state of ['verified', 'unverified'] as const)
        expect(parseTimeline(financialCheckTimeline(kind, state, copy))).toBeDefined();
    },
  );
  it.each(['object_id', 'currency', 'basis_event_id', 'reference_at'] as const)(
    'rejects observed %s changed from the original source',
    (field) => {
      const value = financialCheckTimeline(kind),
        e = checkEvidence(value.items[0].record);
      const replacement = {
        object_id: 'b1234567-1234-1234-1234-123456789abc',
        currency: 'USD',
        basis_event_id: hashId(9999),
        reference_at: '2026-10-16T07:00:00.000001Z',
      };
      Reflect.set(e, field, replacement[field]);
      expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
    },
  );
  it('requires an observed unverified candidate to reference its exact platform detection, unlike a later copy', () => {
    const value = financialCheckTimeline(kind, 'unverified');
    checkEvidence(value.items[0].record).reference_at = '2026-10-16T07:40:59.999999Z';
    expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
  });
  it.each([undefined, 'acknowledged', 'not_reported'] as const)(
    'rejects same unverified fp after %s, accepting a genuinely different candidate',
    (copy) => {
      const value = financialCheckTimeline(kind, 'unverified', copy),
        previous = value.items[0].record;
      const next = financialCheckIncident(kind, 'unverified');
      next.version = previous.version + 1;
      next.event_id = hashId(4200);
      next.detected_at = next.recorded_at = '2026-10-16T07:47:00Z';
      Object.assign(checkEvidence(next), {
        basis_event_id: previous.event_id,
        reference_at: next.detected_at,
      });
      value.items.unshift({
        sequence: 8,
        event_type: 'observed',
        previous_event_id: previous.event_id,
        record: next,
      });
      value.total_events++;
      value.head_event_id = next.event_id;
      expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
      checkEvidence(next).record_fingerprint = hashId(5200);
      expect(parseTimeline(value)).toBe(value);
    },
  );
  it('requires a changed fp and original platform baseline for a positive check after an unverified candidate', () => {
    const value = financialCheckTimeline(kind, 'unverified'),
      previous = value.items[0].record;
    const next = financialCheckIncident(kind);
    next.version = 3;
    next.event_id = hashId(4200);
    next.source_occurred_at = '2026-10-16T07:46:00Z';
    next.detected_at = next.recorded_at = '2026-10-16T07:47:00Z';
    Object.assign(checkEvidence(next), {
      basis_event_id: previous.event_id,
      reference_kind: 'platform_observation',
      reference_at: checkEvidence(previous).reference_at,
      source_checked_at: next.source_occurred_at,
      record_fingerprint: hashId(5200),
    });
    value.items.unshift({
      sequence: 6,
      event_type: 'observed',
      previous_event_id: previous.event_id,
      record: next,
    });
    value.total_events++;
    value.head_event_id = next.event_id;
    expect(parseTimeline(value)).toBe(value);
    checkEvidence(next).record_fingerprint = checkEvidence(previous).record_fingerprint;
    expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
  });
  it('rejects a routine verified-to-verified observation rather than fabricating another recovery', () => {
    const value = financialCheckTimeline(kind),
      previous = value.items[0].record,
      next = structuredClone(previous);
    next.version++;
    next.event_id = hashId(4200);
    next.source_occurred_at = '2026-10-16T07:46:00Z';
    next.detected_at = next.recorded_at = '2026-10-16T07:47:00Z';
    Object.assign(checkEvidence(next), {
      basis_event_id: previous.event_id,
      reference_at: checkEvidence(previous).source_checked_at,
      source_checked_at: next.source_occurred_at,
      record_fingerprint: hashId(5200),
    });
    value.items.unshift({
      sequence: 6,
      event_type: 'observed',
      previous_event_id: previous.event_id,
      record: next,
    });
    value.total_events++;
    value.head_event_id = next.event_id;
    expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
  });
});

describe('company-action receipt boundaries', () => {
  it.each([
    [
      'unsafe checked revision',
      (r: IncidentRow) => {
        r.snapshot.corporate!.checked_revision = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'changed role',
      (r: IncidentRow) => {
        r.snapshot.corporate!.account_role = 'benchmark';
      },
    ],
    [
      'regressed checked revision',
      (r: IncidentRow) => {
        r.snapshot.corporate!.checked_revision = 8;
      },
    ],
  ] as const)('rejects linked %s', (_label, mutate) => {
    const value = financialCheckTimeline('corporate_action');
    mutate(value.items[0].record);
    expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
  });
  it.each([
    ['extra payload', { payload: 'PRIVATE' }],
    ['bad hash', { input_hash: 'PRIVATE' }],
    ['wrong verification', { verification: 'phase_complete' }],
    ['future source recorded', { recorded_at: '2026-10-16T07:40:00.000002Z' }],
    ['availability after record', { available_at: '2026-10-16T07:39:00.000001Z' }],
    ['coverage starts after check', { covered_from: '2026-10-16T07:40:00.000002Z' }],
    ['coverage ends before check', { covered_through: '2026-10-16T07:40:00Z' }],
    ['expired at check', { valid_until: '2026-10-16T07:40:00.000001Z' }],
    ['valid beyond coverage', { valid_until: '2026-10-16T20:00:00.000001Z' }],
    ['nonUTC source record', { recorded_at: '2026-10-16T15:39:00+08:00' }],
  ] as const)('rejects receipt %s', (_label, fields) => {
    const row = financialCheckIncident('corporate_action');
    Object.assign(row.snapshot.corporate!.receipt!, fields);
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it('accepts inclusive coverage and an exclusive validity deadline one microsecond later', () => {
    const row = financialCheckIncident('corporate_action'),
      e = row.snapshot.corporate!,
      r = e.receipt!;
    r.covered_from = r.recorded_at = e.source_checked_at!;
    r.covered_through = r.valid_until = '2026-10-16T07:40:00.000002Z';
    expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
  });
});

describe('comparison exact heads and global valuation watermarks', () => {
  it.each([
    'strategy_revision',
    'benchmark_revision',
    'strategy_watermark',
    'benchmark_watermark',
  ] as const)('rejects report %s differing from checked heads', (field) => {
    const row = financialCheckIncident('account_comparison'),
      report = row.snapshot.comparison!.report!;
    report[field]++;
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it.each(['strategy', 'benchmark'] as const)(
    'rejects linked %s revision and global watermark regression',
    (side) => {
      for (const field of ['revision', 'valuation_sequence'] as const) {
        const value = financialCheckTimeline('account_comparison'),
          e = value.items[0].record.snapshot.comparison!;
        e[`checked_${side}_${field}`]!--;
        e.report![`${side}_${field === 'revision' ? 'revision' : 'watermark'}`]!--;
        expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
      }
    },
  );
  it.each([
    ['negative revision', { strategy_revision: -1 }],
    ['extra points', { points: ['PRIVATE'] }],
    ['bad payload hash', { payload_hash: 'PRIVATE' }],
    ['wrong verifier', { verification: 'math_replayed' }],
    ['reversed interval', { start_at: '2026-10-16T06:00:00.000001Z' }],
    ['known before end', { known_at: '2026-10-16T05:59:59.999999Z' }],
    ['record before known', { recorded_at: '2026-10-16T07:37:59.999999Z' }],
    ['record after check', { recorded_at: '2026-10-16T07:40:00.000002Z' }],
    ['nonUTC interval', { start_at: '2026-10-15T14:00:00+08:00' }],
  ] as const)('rejects comparison %s', (_label, fields) => {
    const row = financialCheckIncident('account_comparison');
    Object.assign(row.snapshot.comparison!.report!, fields);
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it('rejects comparison role or single-sided revision fields rather than accepting another variant', () => {
    for (const fields of [{ account_role: 'strategy' }, { checked_revision: 9 }]) {
      const row = financialCheckIncident('account_comparison');
      Object.assign(row.snapshot.comparison!, fields);
      expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
    }
  });
});
