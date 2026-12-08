/// <reference types="node" />
import { createHash } from 'node:crypto';
import type { IncidentRow } from './incident-api';
import type { TimelinePage, TimelineEntry } from './incident-timeline-api';
import { CHECKED, hashId, incident, REQUEST_ID } from './incident-api.test-support';
import { financialCheckIncident } from './financial-checks.test-support';
import {
  comparisonReferenceChange,
  comparisonTransitionState,
  type ComparisonAssessment,
  type ComparisonProjection,
  type ComparisonFault,
  type ComparisonLegacyCheck,
  type ComparisonResult,
} from './comparison-transition-api';
export const COMPARISON_OWNER = 'b1234567-1234-1234-1234-123456789abc',
  COMPARISON_SUBJECT = hashId(98000),
  COMPARISON_INSTRUMENT = 'TEST:comparison-lifecycle';
export const comparisonAt = (seconds: number) =>
  new Date(Date.UTC(2026, 9, 16, 7, 0, seconds)).toISOString().replace('.000Z', 'Z');
function canonical(v: unknown): string {
  if (Array.isArray(v)) return '[' + v.map(canonical).join(',') + ']';
  if (v && typeof v === 'object')
    return (
      '{' +
      Object.keys(v)
        .sort()
        .map((k) => JSON.stringify(k) + ':' + canonical((v as Record<string, unknown>)[k]))
        .join(',') +
      '}'
    );
  return JSON.stringify(v);
}
function bind(row: IncidentRow) {
  row.binding = {
    source_scope: 'fixture',
    source_type: 'task',
    source_key: 'account_comparison',
    source_id: COMPARISON_SUBJECT,
    instrument_id: COMPARISON_INSTRUMENT,
  };
  row.incident_id = createHash('sha256')
    .update(canonical({ contract: 'platform-incident-binding/v1', binding: row.binding }))
    .digest('hex');
  return row;
}
export function comparisonProjection(id = 10): ComparisonProjection {
  return {
    contract: 'platform-comparison-projection/v1',
    id,
    source_relation: 'comparison_jobs',
    subject_reference: COMPARISON_SUBJECT,
    captured_at: comparisonAt(200 + id),
    operation: 'update',
    identity: {
      account_id: COMPARISON_OWNER,
      instrument_id: COMPARISON_INSTRUMENT,
      currency: 'CNY',
      data_mode: 'fixture',
      binding_fingerprint: hashId(700),
    },
    strategy: {
      head_revision: 9,
      head_fingerprint: hashId(701),
      valuation_sequence: 17,
      valuation_fingerprint: hashId(702),
    },
    benchmark: {
      head_revision: 11,
      head_fingerprint: hashId(703),
      valuation_sequence: 29,
      valuation_fingerprint: hashId(704),
    },
    before: {
      status: 'waiting',
      reason_code: null,
      last_strategy_revision: null,
      last_benchmark_revision: null,
      last_strategy_valuation_sequence: null,
      last_benchmark_valuation_sequence: null,
      last_input_hash: null,
      last_report_id: null,
      last_checked_at: null,
      next_check_at: comparisonAt(20),
    },
    after: {
      status: 'blocked',
      reason_code: 'COMPARISON_EVIDENCE_MISSING',
      last_strategy_revision: 9,
      last_benchmark_revision: 11,
      last_strategy_valuation_sequence: 17,
      last_benchmark_valuation_sequence: 29,
      last_input_hash: null,
      last_report_id: null,
      last_checked_at: comparisonAt(100 + id),
      next_check_at: comparisonAt(600 + id),
    },
  };
}
export function comparisonTransition(
  assessment: ComparisonAssessment = 'waiting',
  id = 10,
  options: {
    initial?: boolean;
    fault?: ComparisonFault | null;
    legacy?: ComparisonLegacyCheck | null;
    change?: 'first' | 'changed' | 'unchanged';
    zero?: boolean;
  } = {},
): IncidentRow {
  const s = comparisonProjection(id),
    ready = assessment.startsWith('ready_'),
    withResult = ready || assessment.startsWith('incomplete_');
  s.after.status = (
    {
      waiting: 'blocked',
      fault: 'blocked',
      continuing: 'blocked',
      incomplete_verified: 'incomplete',
      incomplete_unverified: 'incomplete',
      ready_verified: 'ready',
      ready_unverified: 'ready',
      source_unverified: 'unknown',
    } as const
  )[assessment];
  s.after.reason_code =
    assessment === 'waiting' || assessment === 'continuing'
      ? 'COMPARISON_EVIDENCE_MISSING'
      : assessment === 'fault'
        ? 'COMPARISON_PROVIDER_UNAVAILABLE'
        : assessment.startsWith('incomplete_')
          ? 'COMPARISON_INCOMPLETE'
          : assessment === 'source_unverified'
            ? 'COMPARISON_REASON_UNRECOGNIZED'
            : null;
  const reportId = hashId(ready ? 501 : 500),
    input = hashId(ready ? 601 : 600);
  if (withResult) {
    s.after.last_input_hash = input;
    s.after.last_report_id = reportId;
  }
  if (options.change && options.change !== 'first') {
    s.before = {
      ...s.after,
      status: 'blocked',
      reason_code: 'COMPARISON_EVIDENCE_MISSING',
      last_report_id: options.change === 'unchanged' ? reportId : hashId(499),
      last_input_hash: input,
      last_checked_at: comparisonAt(90),
      next_check_at: comparisonAt(600),
    };
  }
  if (options.zero) {
    for (const role of ['strategy', 'benchmark'] as const) {
      s[role].head_revision = 0;
      s[role].valuation_sequence = 0;
      s[role].valuation_fingerprint = null;
      s.after[role === 'strategy' ? 'last_strategy_revision' : 'last_benchmark_revision'] = 0;
      s.after[
        role === 'strategy'
          ? 'last_strategy_valuation_sequence'
          : 'last_benchmark_valuation_sequence'
      ] = 0;
      if (s.before?.last_checked_at) {
        s.before[role === 'strategy' ? 'last_strategy_revision' : 'last_benchmark_revision'] = 0;
        s.before[
          role === 'strategy'
            ? 'last_strategy_valuation_sequence'
            : 'last_benchmark_valuation_sequence'
        ] = 0;
      }
    }
  }
  if (options.initial) {
    s.before = null;
    s.operation = 'insert';
    s.after = {
      status: 'waiting',
      reason_code: null,
      last_strategy_revision: null,
      last_benchmark_revision: null,
      last_strategy_valuation_sequence: null,
      last_benchmark_valuation_sequence: null,
      last_input_hash: null,
      last_report_id: null,
      last_checked_at: null,
      next_check_at: comparisonAt(600),
    };
  }
  const ownFault: ComparisonFault = {
    origin: 'source',
    source_event_id: id,
    platform_event_id: null,
    status: 'blocked',
    reason_code: 'COMPARISON_PROVIDER_UNAVAILABLE',
    occurred_at: s.after.last_checked_at!,
    strategy_revision: s.strategy.head_revision,
    benchmark_revision: s.benchmark.head_revision,
    strategy_valuation_sequence: s.strategy.valuation_sequence,
    benchmark_valuation_sequence: s.benchmark.valuation_sequence,
  };
  const fault =
    options.fault !== undefined
      ? options.fault
      : assessment === 'fault'
        ? ownFault
        : assessment === 'continuing'
          ? { ...ownFault, source_event_id: 10, occurred_at: comparisonAt(110) }
          : null;
  const result: ComparisonResult | null = !withResult
    ? null
    : assessment.endsWith('_unverified')
      ? {
          status: 'unverified',
          reason: 'INPUT_UNVERIFIED',
          source_event_id: id,
          outcome: null,
          source_checked_at: null,
          reference_change: null,
          strategy: null,
          benchmark: null,
          report: null,
          quality: null,
          verification: 'captured_check_reproduced_comparison_and_valuations',
        }
      : {
          status: 'verified',
          reason: 'VERIFIED',
          source_event_id: id,
          outcome: ready ? 'complete_report' : 'incomplete_report',
          source_checked_at: s.after.last_checked_at,
          reference_change: comparisonReferenceChange(s),
          strategy: { ...s.strategy, prefix_fingerprint: hashId(705) },
          benchmark: { ...s.benchmark, prefix_fingerprint: hashId(706) },
          report: {
            report_id: reportId,
            sequence: ready ? 2 : 1,
            status: ready ? 'complete' : 'incomplete',
            strategy_revision: s.strategy.head_revision,
            benchmark_revision: s.benchmark.head_revision,
            strategy_valuation_sequence: s.strategy.valuation_sequence,
            benchmark_valuation_sequence: s.benchmark.valuation_sequence,
            input_hash: input,
            manifest_hash: hashId(707),
            payload_hash: hashId(ready ? 709 : 708),
            start_at: comparisonAt(20),
            end_at: comparisonAt(50),
            known_at: comparisonAt(60),
            recorded_at: comparisonAt(70),
          },
          quality: {
            point_count: 3,
            comparable_points: ready ? 3 : 1,
            strategy: {
              complete: ready ? 3 : 2,
              missing: ready ? 0 : 1,
              incomplete: 0,
              invalid: 0,
            },
            benchmark: {
              complete: ready ? 3 : 1,
              missing: ready ? 0 : 1,
              incomplete: ready ? 0 : 1,
              invalid: 0,
            },
            price_mismatch_points: ready ? 0 : 1,
          },
          verification: 'captured_check_reproduced_comparison_and_valuations',
        };
  const e = {
    source_projection: s,
    capture_started_at: comparisonAt(-600),
    source_fingerprint: hashId(99000 + id),
    basis_event_id:
      [
        'waiting',
        'fault',
        'incomplete_verified',
        'incomplete_unverified',
        'source_unverified',
      ].includes(assessment) && fault === null
        ? null
        : assessment === 'fault'
          ? null
          : hashId(99999),
    assessment,
    fault,
    legacy_check: options.legacy ?? null,
    historical: false,
    result,
  };
  const row = bind(incident());
  row.version = e.basis_event_id === null ? 1 : 2;
  row.event_id = hashId(100000 + id);
  row.state = comparisonTransitionState(e);
  row.snapshot = { contract: 'platform-comparison-transition/v1', comparison_transition: e };
  row.source_occurred_at = s.after.last_checked_at;
  row.first_detected_at = row.detected_at = row.recorded_at = comparisonAt(400 + id);
  return row;
}
export function comparisonSample(waiting = false): IncidentRow {
  const row = bind(incident()),
    task = row.snapshot.task!;
  task.id = COMPARISON_SUBJECT;
  task.kind = 'account_comparison';
  task.object_id = COMPARISON_OWNER;
  task.instrument_id = COMPARISON_INSTRUMENT;
  task.attempt = null;
  task.reason_code = waiting ? 'COMPARISON_WAITING_INPUT' : 'COMPARISON_CHECK_BLOCKED';
  task.severity = waiting ? 'info' : 'error';
  task.state = waiting ? 'waiting' : 'active';
  task.source_status = 'blocked';
  task.occurred_at = comparisonAt(50);
  task.message = 'TEST：双侧比较检查';
  task.account_job = null;
  task.comparison_job = {
    account_id: COMPARISON_OWNER,
    currency: 'CNY',
    next_check_at: comparisonAt(600),
    strategy: {
      current_revision: 9,
      last_seen_revision: 8,
      current_valuation_sequence: 17,
      last_seen_valuation_sequence: 16,
      valuation_checked_at: comparisonAt(40),
    },
    benchmark: {
      current_revision: 11,
      last_seen_revision: 10,
      current_valuation_sequence: 29,
      last_seen_valuation_sequence: 28,
      valuation_checked_at: comparisonAt(40),
    },
  };
  row.event_id = hashId(100099);
  row.state = waiting ? 'waiting' : 'open';
  row.source_occurred_at = task.occurred_at;
  row.first_detected_at = row.detected_at = row.recorded_at = comparisonAt(405);
  return row;
}
export function comparisonTransitionTimeline(
  sample: 'none' | 'waiting' | 'fault' = 'none',
  count = 9,
  terminal: 'incomplete' | 'complete' = 'incomplete',
): TimelinePage {
  const first =
      sample === 'none'
        ? comparisonTransition('incomplete_verified')
        : comparisonSample(sample === 'waiting'),
    items: TimelineEntry[] = [
      { sequence: 3, event_type: 'observed', previous_event_id: null, record: first },
    ];
  let fault: ComparisonFault | null =
    sample === 'fault'
      ? {
          origin: 'sample',
          source_event_id: null,
          platform_event_id: first.event_id,
          status: 'sampled_notice',
          reason_code: 'COMPARISON_CHECK_BLOCKED',
          occurred_at: first.source_occurred_at!,
          strategy_revision: 9,
          benchmark_revision: 11,
          strategy_valuation_sequence: 17,
          benchmark_valuation_sequence: 29,
        }
      : null;
  for (let index = 1; index < count; index++) {
    const previous = items.at(-1)!.record;
    if (index === 3) {
      const row = structuredClone(previous);
      row.version++;
      row.event_id = hashId(101000 + index);
      row.recorded_at = comparisonAt(410 + index);
      row.acknowledgement = {
        event_id: row.event_id,
        request_id: REQUEST_ID,
        acknowledged_event_id: previous.event_id,
        acknowledged_at: row.recorded_at,
      };
      items.push({
        sequence: row.version * 3,
        event_type: 'acknowledged',
        previous_event_id: previous.event_id,
        record: row,
      });
      continue;
    }
    const assessment: ComparisonAssessment =
      index === 1
        ? fault
          ? 'continuing'
          : 'waiting'
        : index === 2
          ? 'fault'
          : index === count - 1
            ? terminal === 'complete'
              ? 'ready_verified'
              : 'incomplete_verified'
            : index === count - 2
              ? 'ready_verified'
              : index % 5 === 0
                ? 'source_unverified'
                : 'continuing';
    const row = comparisonTransition(
        assessment,
        10 + index,
        assessment === 'fault' ? {} : { fault },
      ),
      e = row.snapshot.comparison_transition!,
      old = previous.snapshot.comparison_transition?.source_projection;
    if (old) e.source_projection.before = structuredClone(old.after);
    e.basis_event_id = previous.event_id;
    if (e.result?.status === 'verified')
      e.result.reference_change = comparisonReferenceChange(e.source_projection);
    if (assessment === 'fault') fault = e.fault;
    row.version = previous.version + 1;
    row.first_detected_at = first.first_detected_at;
    items.push({
      sequence: row.version * 3,
      event_type: 'observed',
      previous_event_id: previous.event_id,
      record: row,
    });
  }
  items.reverse();
  return {
    scope: 'fixture',
    incident_id: first.incident_id,
    head_event_id: items[0].record.event_id,
    checked_at: CHECKED,
    watermark: 1000,
    total_events: count,
    items,
    next_cursor: null,
  };
}
export function comparisonLegacyTimeline(
  verification: 'verified' | 'unverified' = 'verified',
  ack = true,
): TimelinePage {
  const basis = comparisonSample(),
    old = bind(financialCheckIncident('account_comparison', verification)),
    check = old.snapshot.comparison!;
  basis.first_detected_at = basis.detected_at = basis.recorded_at = comparisonAt(55);
  old.first_detected_at = basis.first_detected_at;
  old.event_id = hashId(102000);
  old.detected_at = comparisonAt(210);
  old.recorded_at = comparisonAt(220);
  old.source_occurred_at = verification === 'verified' ? comparisonAt(200) : null;
  check.object_id = COMPARISON_OWNER;
  check.basis_event_id = basis.event_id;
  check.reference_at = verification === 'verified' ? basis.source_occurred_at! : old.detected_at;
  if (verification === 'verified') {
    check.source_checked_at = comparisonAt(200);
    check.next_check_at = comparisonAt(600);
    check.checked_strategy_revision = check.report!.strategy_revision = 9;
    check.checked_benchmark_revision = check.report!.benchmark_revision = 11;
    check.checked_strategy_valuation_sequence = check.report!.strategy_watermark = 17;
    check.checked_benchmark_valuation_sequence = check.report!.benchmark_watermark = 29;
    check.report!.start_at = comparisonAt(20);
    check.report!.end_at = comparisonAt(50);
    check.report!.known_at = comparisonAt(60);
    check.report!.recorded_at = comparisonAt(70);
  }
  const items: TimelineEntry[] = [
    { sequence: 3, event_type: 'observed', previous_event_id: null, record: basis },
    { sequence: 6, event_type: 'observed', previous_event_id: basis.event_id, record: old },
  ];
  if (ack) {
    const row = structuredClone(old);
    row.version++;
    row.event_id = hashId(102001);
    row.recorded_at = comparisonAt(225);
    row.acknowledgement = {
      event_id: row.event_id,
      request_id: REQUEST_ID,
      acknowledged_event_id: old.event_id,
      acknowledged_at: row.recorded_at,
    };
    items.push({
      sequence: 9,
      event_type: 'acknowledged',
      previous_event_id: old.event_id,
      record: row,
    });
  }
  const previous = items.at(-1)!.record,
    legacy: ComparisonLegacyCheck = {
      platform_event_id: previous.event_id,
      verification: check.verification,
      reason_code: check.reason_code,
      reference_kind: check.reference_kind,
      reference_at: check.reference_at,
      record_fingerprint: check.record_fingerprint,
      source_checked_at: check.source_checked_at,
      next_check_at: check.next_check_at,
      checked_strategy_revision: check.checked_strategy_revision,
      checked_benchmark_revision: check.checked_benchmark_revision,
      checked_strategy_valuation_sequence: check.checked_strategy_valuation_sequence,
      checked_benchmark_valuation_sequence: check.checked_benchmark_valuation_sequence,
      report_id: check.report?.report_id ?? null,
    };
  const row = comparisonTransition('ready_verified', 300, { legacy });
  row.version = previous.version + 1;
  row.first_detected_at = basis.first_detected_at;
  row.snapshot.comparison_transition!.basis_event_id = previous.event_id;
  items.push({
    sequence: row.version * 3,
    event_type: 'observed',
    previous_event_id: previous.event_id,
    record: row,
  });
  items.reverse();
  return {
    scope: 'fixture',
    incident_id: row.incident_id,
    head_event_id: row.event_id,
    checked_at: CHECKED,
    watermark: 1000,
    total_events: items.length,
    items,
    next_cursor: null,
  };
}
