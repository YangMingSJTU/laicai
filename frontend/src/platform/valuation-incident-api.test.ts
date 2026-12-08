import { describe, expect, it } from 'vitest';
import { parseIncidentPage, parseIncidentRow, type IncidentRow } from './incident-api';
import { parseTimelinePage } from './incident-timeline-api';
import { CHECKED, hashId, page } from './incident-api.test-support';
import {
  valuationBasis,
  valuationIncident,
  valuationTimeline,
} from './valuation-incident.test-support';

const evidence = (row: IncidentRow) => row.snapshot.valuation!;
const report = (row: IncidentRow) => evidence(row).report!;
const parseTimeline = (value = valuationTimeline()) =>
  parseTimelinePage(value, 'fixture', value.items[0].record, value.watermark);

describe('sealed valuation check observation variant', () => {
  it('accepts the later verified check without adding legacy null keys or claiming latest report revision', () => {
    const row = valuationIncident();
    expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
    expect(parseIncidentPage(page([row]), 'fixture', 'all').counts.recovered).toBe(1);
    expect(Object.keys(row.snapshot)).toEqual(['contract', 'valuation']);
    expect(report(row).account_revision).toBeLessThan(evidence(row).checked_revision!);
    expect(Object.keys(valuationBasis().snapshot)).toEqual(['task', 'scan', 'monitor']);
  });
  it('accepts a zero-prefix report only with no last fact and retains precise UTC boundary clocks', () => {
    const row = valuationIncident();
    report(row).account_revision = 0;
    report(row).last_fact_id = null;
    report(row).recorded_at = evidence(row).source_checked_at!;
    row.detected_at = evidence(row).source_checked_at!;
    row.recorded_at = row.detected_at;
    expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
  });
  it('accepts unverified candidates with only public identity, platform reference and opaque fingerprint', () => {
    const row = valuationIncident('unverified');
    expect(parseIncidentRow(row, 'fixture', CHECKED)).toBe(row);
    expect(evidence(row)).toMatchObject({
      source_checked_at: null,
      next_check_at: null,
      checked_revision: null,
      report: null,
    });
    expect(row.source_occurred_at).toBeNull();
  });
  it.each([
    ['legacy null key', (r: IncidentRow) => Object.assign(r.snapshot, { task: null })],
    ['unknown contract', (r: IncidentRow) => Object.assign(r.snapshot, { contract: 'v2' })],
    ['missing evidence field', (r: IncidentRow) => Reflect.deleteProperty(evidence(r), 'report')],
    ['extra evidence', (r: IncidentRow) => Object.assign(evidence(r), { payload: 'PRIVATE' })],
    ['extra report', (r: IncidentRow) => Object.assign(report(r), { cash: 'PRIVATE' })],
    [
      'wrong source kind',
      (r: IncidentRow) => {
        r.binding.source_key = 'corporate_action';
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
      'real identity',
      (r: IncidentRow) => {
        r.binding.instrument_id = 'XSHG:510300';
      },
    ],
    [
      'bad TEST identity',
      (r: IncidentRow) => {
        r.binding.instrument_id = 'TEST:bad space';
      },
    ],
    [
      'bad owner',
      (r: IncidentRow) => {
        evidence(r).object_id = 'PRIVATE';
      },
    ],
    [
      'uppercase owner',
      (r: IncidentRow) => {
        evidence(r).object_id = evidence(r).object_id.toUpperCase();
      },
    ],
    ['unknown role', (r: IncidentRow) => Object.assign(evidence(r), { account_role: 'private' })],
    [
      'bad currency',
      (r: IncidentRow) => {
        evidence(r).currency = 'cny';
      },
    ],
    [
      'unsafe check revision',
      (r: IncidentRow) => {
        evidence(r).checked_revision = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'boolean report revision',
      (r: IncidentRow) => Object.assign(report(r), { account_revision: true }),
    ],
    [
      'report beyond checked revision',
      (r: IncidentRow) => {
        report(r).account_revision = 10;
      },
    ],
    [
      'zero prefix with fact',
      (r: IncidentRow) => {
        report(r).account_revision = 0;
      },
    ],
    [
      'nonzero prefix without fact',
      (r: IncidentRow) => {
        report(r).last_fact_id = null;
      },
    ],
    [
      'bad report hash',
      (r: IncidentRow) => {
        report(r).payload_hash = 'PRIVATE';
      },
    ],
    [
      'unknown report verification',
      (r: IncidentRow) => Object.assign(report(r), { verification: 'replayed' }),
    ],
    [
      'unknown verification',
      (r: IncidentRow) => Object.assign(evidence(r), { verification: 'success' }),
    ],
    [
      'wrong verified code',
      (r: IncidentRow) => {
        evidence(r).reason_code = 'VALUATION_RECOVERY_UNVERIFIED';
      },
    ],
    [
      'same basis as current event',
      (r: IncidentRow) => {
        evidence(r).basis_event_id = r.event_id;
      },
    ],
    [
      'first event recovery',
      (r: IncidentRow) => {
        r.version = 1;
      },
    ],
    [
      'terminal history flag',
      (r: IncidentRow) => {
        r.history_terminal = true;
      },
    ],
    [
      'open instead of verified',
      (r: IncidentRow) => {
        r.state = 'open';
      },
    ],
    [
      'source occurrence mismatch',
      (r: IncidentRow) => {
        r.source_occurred_at = '2026-10-16T07:40:00Z';
      },
    ],
    [
      'source equal reference',
      (r: IncidentRow) => {
        evidence(r).source_checked_at = evidence(r).reference_at;
      },
    ],
    [
      'source future microsecond',
      (r: IncidentRow) => {
        evidence(r).source_checked_at = '2026-10-16T07:41:00.000001Z';
      },
    ],
    [
      'plan equal check',
      (r: IncidentRow) => {
        evidence(r).next_check_at = evidence(r).source_checked_at;
      },
    ],
    [
      'report sealed after check',
      (r: IncidentRow) => {
        report(r).recorded_at = '2026-10-16T07:40:00.000002Z';
      },
    ],
    [
      'known before asof',
      (r: IncidentRow) => {
        report(r).known_at = '2026-10-16T05:59:59.999999Z';
      },
    ],
    [
      'sealed before known',
      (r: IncidentRow) => {
        report(r).recorded_at = '2026-10-16T07:37:59.999999Z';
      },
    ],
    [
      'offset reference',
      (r: IncidentRow) => {
        evidence(r).reference_at = '2026-10-16T15:00:00+08:00';
      },
    ],
    [
      'offset report',
      (r: IncidentRow) => {
        report(r).as_of = '2026-10-16T14:00:00+08:00';
      },
    ],
  ] as const)('rejects %s without weakening legacy rows', (_name, mutate) => {
    const row = valuationIncident();
    mutate(row);
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it.each(['reference_at', 'source_checked_at', 'next_check_at'] as const)(
    'requires strict UTC for %s',
    (key) => {
      const row = valuationIncident();
      evidence(row)[key] = '2026-10-16T15:00:00+08:00';
      expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
    },
  );
  it.each(['as_of', 'known_at', 'recorded_at'] as const)('rejects impossible %s dates', (key) => {
    const row = valuationIncident();
    report(row)[key] = '2026-02-30T07:00:00Z';
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it.each([
    [
      'source time',
      (r: IncidentRow) => {
        evidence(r).source_checked_at = '2026-10-16T07:40:00Z';
      },
    ],
    [
      'plan',
      (r: IncidentRow) => {
        evidence(r).next_check_at = '2026-10-16T08:40:00Z';
      },
    ],
    [
      'revision',
      (r: IncidentRow) => {
        evidence(r).checked_revision = 9;
      },
    ],
    [
      'report',
      (r: IncidentRow) => {
        evidence(r).report = report(valuationIncident());
      },
    ],
    [
      'source reference',
      (r: IncidentRow) => {
        evidence(r).reference_kind = 'source_check';
      },
    ],
    [
      'verified reason',
      (r: IncidentRow) => {
        evidence(r).reason_code = 'VALUATION_REPORT_VERIFIED';
      },
    ],
    [
      'recovered state',
      (r: IncidentRow) => {
        r.state = 'recovered';
      },
    ],
    [
      'source occurrence',
      (r: IncidentRow) => {
        r.source_occurred_at = '2026-10-16T07:40:00Z';
      },
    ],
    [
      'future reference',
      (r: IncidentRow) => {
        evidence(r).reference_at = '2026-10-16T07:41:00.000001Z';
      },
    ],
  ] as const)('rejects unverified %s', (_name, mutate) => {
    const row = valuationIncident('unverified');
    mutate(row);
    expect(() => parseIncidentRow(row, 'fixture', CHECKED)).toThrow('INVALID_RESPONSE');
  });
  it('does not grant the new fixture-only evidence to real requests', () => {
    const row = valuationIncident();
    row.binding.source_scope = 'real';
    row.binding.instrument_id = 'XSHG:510300';
    expect(() => parseIncidentRow(row, 'real', CHECKED)).toThrow('INVALID_RESPONSE');
  });
});

describe('valuation observations inside a fixed read-only timeline', () => {
  it.each(['verified', 'unverified'] as const)(
    'accepts %s observations linked to the exact old task',
    (kind) => {
      const value = valuationTimeline(kind);
      expect(parseTimeline(value)).toBe(value);
    },
  );
  it.each(['verified', 'unverified'] as const)(
    'preserves %s snapshots in ACK and notReported copies',
    (kind) => {
      for (const copy of ['acknowledged', 'not_reported'] as const) {
        const value = valuationTimeline(kind, copy);
        expect(parseTimeline(value)).toBe(value);
        expect(value.items[0].record.snapshot).toEqual(value.items[1].record.snapshot);
      }
    },
  );
  it.each([
    [
      'wrong basis',
      (r: IncidentRow) => {
        evidence(r).basis_event_id = hashId(9999);
      },
    ],
    [
      'changed visible owner',
      (r: IncidentRow) => {
        evidence(r).object_id = 'b1234567-1234-1234-1234-123456789abc';
      },
    ],
    [
      'changed actual role',
      (r: IncidentRow) => {
        evidence(r).account_role = 'benchmark';
      },
    ],
    [
      'changed currency',
      (r: IncidentRow) => {
        evidence(r).currency = 'USD';
      },
    ],
    [
      'wrong reference kind',
      (r: IncidentRow) => {
        evidence(r).reference_kind = 'platform_observation';
      },
    ],
    [
      'wrong old source time',
      (r: IncidentRow) => {
        evidence(r).reference_at = '2026-10-16T07:00:00.000001Z';
      },
    ],
    [
      'checked revision regressed',
      (r: IncidentRow) => {
        evidence(r).checked_revision = 8;
      },
    ],
  ] as const)('rejects observed %s', (_name, mutate) => {
    const value = valuationTimeline();
    mutate(value.items[0].record);
    expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
  });
  it('requires a newly observed unverified reference at that event, but allows later literal copies', () => {
    const value = valuationTimeline('unverified');
    evidence(value.items[0].record).reference_at = '2026-10-16T07:40:59.999999Z';
    expect(parseIncidentRow(value.items[0].record, 'fixture', CHECKED)).toBe(value.items[0].record);
    expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
    expect(parseTimeline(valuationTimeline('unverified', 'not_reported'))).toBeDefined();
  });
  it('allows a fresh positive check after an unverified candidate with a changed fingerprint and original platform reference', () => {
    const value = valuationTimeline('unverified'),
      previous = value.items[0].record;
    const next = valuationIncident();
    next.version = 3;
    next.event_id = hashId(4010);
    next.source_occurred_at = '2026-10-16T07:45:00Z';
    next.detected_at = '2026-10-16T07:46:00Z';
    next.recorded_at = next.detected_at;
    Object.assign(evidence(next), {
      basis_event_id: previous.event_id,
      reference_kind: 'platform_observation',
      reference_at: evidence(previous).reference_at,
      record_fingerprint: hashId(5010),
      source_checked_at: next.source_occurred_at,
    });
    value.items.unshift({
      sequence: 6,
      event_type: 'observed',
      previous_event_id: previous.event_id,
      record: next,
    });
    value.total_events = 3;
    value.head_event_id = next.event_id;
    expect(parseTimeline(value)).toBe(value);
    evidence(next).record_fingerprint = evidence(previous).record_fingerprint;
    expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
  });
  it('rejects a copy that edits report hashes while retaining the old ACK target', () => {
    const value = valuationTimeline('verified', 'acknowledged');
    report(value.items[0].record).input_hash = hashId(9999);
    expect(() => parseTimeline(value)).toThrow('INVALID_RESPONSE');
  });
  it.each([undefined, 'acknowledged', 'not_reported'] as const)(
    'rejects the same unverified candidate after %s without sliding its original reference',
    (copy) => {
      const value = valuationTimeline('unverified', copy),
        previous = value.items[0].record;
      const next = valuationIncident('unverified');
      next.version = previous.version + 1;
      next.event_id = hashId(4020);
      next.detected_at = '2026-10-16T07:47:00Z';
      next.recorded_at = next.detected_at;
      Object.assign(evidence(next), {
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
      evidence(next).record_fingerprint = hashId(5020);
      expect(parseTimeline(value)).toBe(value);
    },
  );
  it('rejects a routine second verified observation rather than inventing another recovery event', () => {
    const value = valuationTimeline(),
      previous = value.items[0].record;
    const next = structuredClone(previous);
    next.version++;
    next.event_id = hashId(4030);
    next.source_occurred_at = '2026-10-16T07:48:00Z';
    next.detected_at = '2026-10-16T07:49:00Z';
    next.recorded_at = next.detected_at;
    Object.assign(evidence(next), {
      basis_event_id: previous.event_id,
      reference_at: evidence(previous).source_checked_at,
      source_checked_at: next.source_occurred_at,
      record_fingerprint: hashId(5030),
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
