/// <reference types="node" />
import { createHash } from 'node:crypto';
import type { IncidentRow } from './incident-api';
import type { TimelineEntry, TimelinePage } from './incident-timeline-api';
import { CHECKED, hashId, incident, REQUEST_ID } from './incident-api.test-support';
import { financialCheckIncident } from './financial-checks.test-support';
import {
  corporateReferenceChange,
  corporateTransitionState,
  type CorporateAssessment,
  type CorporateFault,
  type CorporateLegacyCheck,
  type CorporateProjection,
  type CorporateResult,
} from './corporate-transition-api';

// Synthetic public contracts only; no actual hidden UUID, raw report or private
// context is present. Commitments below are deliberately opaque fixture values.
export const CORPORATE_OWNER = 'b1234567-1234-1234-1234-123456789abc';
export const CORPORATE_SUBJECT = hashId(77001);
export const CORPORATE_INSTRUMENT = 'TEST:corporate-lifecycle';
export const corporateAt = (seconds: number) =>
  new Date(Date.UTC(2026, 9, 16, 7, 0, seconds)).toISOString().replace('.000Z', 'Z');
function canonical(v: unknown): string {
  if (v && typeof v === 'object' && !Array.isArray(v))
    return `{${Object.keys(v)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${canonical((v as Record<string, unknown>)[k])}`)
      .join(',')}}`;
  if (Array.isArray(v)) return `[${v.map(canonical).join(',')}]`;
  return JSON.stringify(v);
}
function bind(row: IncidentRow) {
  row.binding = {
    source_scope: 'fixture',
    source_type: 'task',
    source_key: 'corporate_action',
    source_id: CORPORATE_SUBJECT,
    instrument_id: CORPORATE_INSTRUMENT,
  };
  row.incident_id = createHash('sha256')
    .update(canonical({ contract: 'platform-incident-binding/v1', binding: row.binding }))
    .digest('hex');
  return row;
}
export function corporateProjection(
  id = 10,
  change: 'first' | 'changed' | 'unchanged' = 'first',
): CorporateProjection {
  const initial = {
    status: 'waiting' as const,
    reason_code: null,
    last_seen_revision: null,
    last_input_hash: null,
    last_checked_at: null,
    next_check_at: corporateAt(20),
  };
  const before =
    change === 'first'
      ? initial
      : {
          status: 'blocked' as const,
          reason_code: 'COVERAGE_INCOMPLETE' as const,
          last_seen_revision: 9,
          last_input_hash: change === 'unchanged' ? hashId(600) : hashId(499),
          last_checked_at: corporateAt(90),
          next_check_at: corporateAt(600),
        };
  return {
    contract: 'platform-corporate-projection/v1',
    id,
    source_relation: 'action_jobs',
    subject_reference: CORPORATE_SUBJECT,
    captured_at: corporateAt(200 + id),
    operation: 'update',
    identity: {
      account_id: CORPORATE_OWNER,
      account_role: 'benchmark',
      instrument_id: CORPORATE_INSTRUMENT,
      currency: 'CNY',
      data_mode: 'fixture',
      binding_fingerprint: hashId(700),
    },
    head_revision: 9,
    head_fingerprint: hashId(701),
    before,
    after: {
      status: 'blocked',
      reason_code: 'COVERAGE_INCOMPLETE',
      last_seen_revision: 9,
      last_input_hash: null,
      last_checked_at: corporateAt(100 + id),
      next_check_at: corporateAt(600 + id),
    },
  };
}
export function corporateTransition(
  assessment: CorporateAssessment = 'waiting',
  id = 10,
  options: {
    initial?: boolean;
    fault?: CorporateFault | null;
    legacy?: CorporateLegacyCheck | null;
    change?: 'first' | 'changed' | 'unchanged';
    revision?: number;
    phaseCount?: number;
  } = {},
): IncidentRow {
  const s = corporateProjection(id, options.change);
  s.after.status = (
    {
      waiting: 'blocked',
      fault: 'blocked',
      continuing: 'blocked',
      progress_verified: 'waiting',
      progress_unverified: 'waiting',
      ready_verified: 'ready',
      ready_unverified: 'ready',
      source_unverified: 'unknown',
    } as const
  )[assessment];
  s.after.reason_code =
    assessment === 'waiting' || assessment === 'continuing'
      ? 'COVERAGE_INCOMPLETE'
      : assessment === 'fault'
        ? 'CORPORATE_PROVIDER_UNAVAILABLE'
        : assessment === 'source_unverified'
          ? 'CORPORATE_REASON_UNRECOGNIZED'
          : null;
  if (assessment.startsWith('progress_') || assessment.startsWith('ready_')) {
    s.after.last_input_hash = hashId(600);
  }
  if (options.initial) {
    s.before = null;
    s.operation = 'insert';
    s.after = {
      status: 'waiting',
      reason_code: null,
      last_seen_revision: null,
      last_input_hash: null,
      last_checked_at: null,
      next_check_at: corporateAt(600),
    };
  }
  if (options.revision !== undefined) {
    s.head_revision = options.revision;
    s.after.last_seen_revision = options.revision;
    if (s.before?.last_seen_revision !== null && s.before)
      s.before.last_seen_revision = options.revision;
  }
  const ownFault: CorporateFault = {
    origin: 'source',
    source_event_id: id,
    platform_event_id: null,
    status: 'blocked',
    reason_code: 'CORPORATE_PROVIDER_UNAVAILABLE',
    occurred_at: s.after.last_checked_at!,
    head_revision: s.head_revision,
    checked_revision: s.after.last_seen_revision,
  };
  const fault =
    options.fault !== undefined
      ? options.fault
      : assessment === 'fault'
        ? ownFault
        : assessment === 'continuing'
          ? { ...ownFault, source_event_id: 10, occurred_at: corporateAt(110) }
          : null;
  const ready = assessment.startsWith('ready_'),
    withResult = ready || assessment.startsWith('progress_');
  const result: CorporateResult | null = !withResult
    ? null
    : assessment.endsWith('_unverified')
      ? {
          status: 'unverified',
          reason: 'INPUT_UNVERIFIED',
          source_event_id: id,
          outcome: null,
          source_checked_at: null,
          checked_revision: null,
          reference_change: null,
          receipt: null,
          phase_counts: null,
          latest_phase: null,
          remaining_phase_count: null,
          phases_fingerprint: null,
          head_fingerprint: null,
          prefix_fingerprint: null,
          verification: 'captured_check_frozen_inputs_and_replayed_phases',
        }
      : {
          status: 'verified',
          reason: 'VERIFIED',
          source_event_id: id,
          outcome: ready ? 'check_ready' : 'check_progress',
          source_checked_at: s.after.last_checked_at,
          checked_revision: s.head_revision,
          reference_change: corporateReferenceChange(s),
          receipt: {
            receipt_id: hashId(500),
            input_hash: hashId(600),
            covered_from: corporateAt(-100),
            covered_through: corporateAt(2000),
            available_at: corporateAt(60),
            recorded_at: corporateAt(70),
            valid_until: corporateAt(1800),
            verification: 'frozen_source_gate',
          },
          phase_counts: {
            record: options.phaseCount === 0 ? 0 : 1,
            accrue: options.phaseCount === 0 ? 0 : 1,
            pay: ready && options.phaseCount !== 0 ? 1 : 0,
            split: ready && options.phaseCount !== 0 ? 1 : 0,
          },
          latest_phase:
            options.phaseCount === 0
              ? null
              : {
                  fact_reference: hashId(810),
                  revision: s.head_revision,
                  action_reference: hashId(811),
                  phase: ready ? 'split' : 'accrue',
                  terms_fingerprint: hashId(812),
                  receipt_reference: hashId(813),
                  effective_at: corporateAt(80),
                  processed_at: corporateAt(90),
                },
          remaining_phase_count: ready ? 0 : 2,
          phases_fingerprint: hashId(703),
          head_fingerprint: s.head_fingerprint,
          prefix_fingerprint: hashId(702),
          verification: 'captured_check_frozen_inputs_and_replayed_phases',
        };
  const evidence = {
    source_projection: s,
    capture_started_at: corporateAt(-600),
    source_fingerprint: hashId(78000 + id),
    basis_event_id:
      [
        'waiting',
        'fault',
        'progress_verified',
        'progress_unverified',
        'source_unverified',
      ].includes(assessment) && options.fault == null
        ? null
        : hashId(79999),
    assessment,
    fault,
    legacy_check: options.legacy ?? null,
    historical: false,
    result,
  };
  const row = bind(incident());
  row.version = evidence.basis_event_id === null ? 1 : 2;
  row.event_id = hashId(80000 + id);
  row.state = corporateTransitionState(evidence);
  row.snapshot = { contract: 'platform-corporate-transition/v1', corporate_transition: evidence };
  row.source_occurred_at = s.after.last_checked_at;
  row.first_detected_at = row.detected_at = row.recorded_at = corporateAt(400 + id);
  return row;
}
export function corporateSample(waiting = true): IncidentRow {
  const row = bind(incident()),
    task = row.snapshot.task!;
  task.id = CORPORATE_SUBJECT;
  task.kind = 'corporate_action';
  task.object_id = CORPORATE_OWNER;
  task.instrument_id = CORPORATE_INSTRUMENT;
  task.attempt = null;
  task.reason_code = waiting ? 'ACCOUNT_JOB_WAITING_INPUT' : 'ACCOUNT_JOB_BLOCKED';
  task.severity = waiting ? 'info' : 'error';
  task.state = waiting ? 'waiting' : 'active';
  task.source_status = 'blocked';
  task.occurred_at = corporateAt(50);
  task.message = waiting ? '公司行动依据待齐' : '公司行动检查受阻';
  task.account_job = {
    account_id: CORPORATE_OWNER,
    account_role: 'benchmark',
    currency: 'CNY',
    current_revision: 9,
    last_seen_revision: 8,
    next_check_at: corporateAt(600),
  };
  row.event_id = hashId(79990);
  row.state = waiting ? 'waiting' : 'open';
  row.source_occurred_at = task.occurred_at;
  row.first_detected_at = row.detected_at = row.recorded_at = corporateAt(410);
  return row;
}
export function corporateTransitionTimeline(
  sample: 'none' | 'waiting' | 'fault' = 'none',
  count = 8,
): TimelinePage {
  const first = sample === 'none' ? corporateTransition() : corporateSample(sample === 'waiting');
  const items: TimelineEntry[] = [
    { sequence: 3, event_type: 'observed', previous_event_id: null, record: first },
  ];
  let fault: CorporateFault | null =
    sample === 'fault'
      ? {
          origin: 'sample',
          source_event_id: null,
          platform_event_id: first.event_id,
          status: 'sampled_notice',
          reason_code: 'ACCOUNT_JOB_BLOCKED',
          occurred_at: first.source_occurred_at!,
          head_revision: 9,
          checked_revision: 8,
        }
      : null;
  for (let i = 1; i < count; i++) {
    const prior = items.at(-1)!;
    if (i === 3) {
      const row = structuredClone(prior.record);
      row.version++;
      row.event_id = hashId(90000 + i);
      row.recorded_at = corporateAt(410 + i);
      row.acknowledgement = {
        event_id: row.event_id,
        request_id: REQUEST_ID,
        acknowledged_event_id: prior.record.event_id,
        acknowledged_at: row.recorded_at,
      };
      items.push({
        sequence: row.version * 3,
        event_type: 'acknowledged',
        previous_event_id: prior.record.event_id,
        record: row,
      });
      continue;
    }
    const assessment: CorporateAssessment =
      i === 1
        ? fault
          ? 'continuing'
          : 'waiting'
        : i === 2
          ? 'fault'
          : i === count - 1
            ? 'ready_verified'
            : i === count - 2
              ? 'ready_unverified'
              : i === count - 3
                ? 'progress_verified'
                : 'continuing';
    const row = corporateTransition(assessment, 10 + i, {
      ...(assessment !== 'fault' ? { fault } : {}),
      change: i === count - 1 ? 'unchanged' : 'first',
      ...(assessment === 'ready_verified' ? { revision: 11 } : {}),
    });
    const e = row.snapshot.corporate_transition!;
    if (assessment === 'ready_verified') {
      e.source_projection.head_fingerprint = hashId(710);
      e.result!.head_fingerprint = hashId(710);
      e.result!.prefix_fingerprint = hashId(711);
      e.result!.phases_fingerprint = hashId(712);
    }
    const previousSource = prior.record.snapshot.corporate_transition?.source_projection;
    if (previousSource) {
      e.source_projection.before = structuredClone(previousSource.after);
      e.source_projection.operation = 'update';
      if (e.result?.status === 'verified')
        e.result.reference_change = corporateReferenceChange(e.source_projection);
    }
    if (assessment === 'fault') fault = e.fault;
    e.basis_event_id = prior.record.event_id;
    row.version = prior.record.version + 1;
    row.first_detected_at = first.first_detected_at;
    items.push({
      sequence: row.version * 3,
      event_type: 'observed',
      previous_event_id: prior.record.event_id,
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
// The oldest verified check can be several pages behind the next one. Middle
// faults/unknowns/ACK do not replace its immutable phase-prefix witness.
export function corporateProofGapTimeline(count = 45, growth = true): TimelinePage {
  const first = corporateTransition('progress_verified', 10),
    chronological: TimelineEntry[] = [
      { sequence: 3, event_type: 'observed', previous_event_id: null, record: first },
    ];
  let retainedFault: CorporateFault | null = null;
  for (let index = 1; index < count; index++) {
    const previous = chronological.at(-1)!.record;
    if (index === 3) {
      const row = structuredClone(previous);
      row.version++;
      row.event_id = hashId(93000 + index);
      row.recorded_at = corporateAt(410 + index);
      row.acknowledgement = {
        event_id: row.event_id,
        request_id: REQUEST_ID,
        acknowledged_event_id: previous.event_id,
        acknowledged_at: row.recorded_at,
      };
      chronological.push({
        sequence: row.version * 3,
        event_type: 'acknowledged',
        previous_event_id: previous.event_id,
        record: row,
      });
      continue;
    }
    const final = index === count - 1,
      assessment: CorporateAssessment =
        index === 1
          ? 'fault'
          : final
            ? growth
              ? 'ready_verified'
              : 'progress_verified'
            : index % 5 === 0
              ? 'source_unverified'
              : 'continuing';
    const row = corporateTransition(assessment, 10 + index, {
      ...(assessment === 'fault' ? {} : { fault: retainedFault }),
      ...(final && growth ? { revision: 11 } : {}),
    });
    const e = row.snapshot.corporate_transition!,
      previousSource = previous.snapshot.corporate_transition!.source_projection;
    e.source_projection.before = structuredClone(previousSource.after);
    e.basis_event_id = previous.event_id;
    row.version = previous.version + 1;
    row.first_detected_at = first.first_detected_at;
    if (assessment === 'fault') retainedFault = e.fault;
    if (e.result?.status === 'verified') {
      e.result.reference_change = corporateReferenceChange(e.source_projection);
      if (growth) {
        e.source_projection.head_fingerprint = hashId(710);
        e.result.head_fingerprint = hashId(710);
        e.result.prefix_fingerprint = hashId(711);
        e.result.phases_fingerprint = hashId(712);
      }
    }
    chronological.push({
      sequence: row.version * 3,
      event_type: 'observed',
      previous_event_id: previous.event_id,
      record: row,
    });
  }
  const items = chronological.reverse();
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
export function corporateLegacyTimeline(
  verification: 'verified' | 'unverified' = 'verified',
  ack = false,
): TimelinePage {
  const basis = corporateSample(false);
  basis.first_detected_at = basis.detected_at = basis.recorded_at = corporateAt(55);
  const old = bind(financialCheckIncident('corporate_action', verification)),
    check = old.snapshot.corporate!;
  old.first_detected_at = basis.first_detected_at;
  old.event_id = hashId(79000);
  old.detected_at = corporateAt(210);
  old.recorded_at = corporateAt(220);
  old.source_occurred_at = verification === 'verified' ? corporateAt(200) : null;
  check.object_id = CORPORATE_OWNER;
  check.account_role = 'benchmark';
  check.basis_event_id = basis.event_id;
  check.reference_at = verification === 'verified' ? basis.source_occurred_at! : old.detected_at;
  if (verification === 'verified') {
    check.source_checked_at = corporateAt(200);
    check.next_check_at = corporateAt(600);
    check.receipt!.receipt_id = hashId(500);
    check.receipt!.available_at = corporateAt(60);
    check.receipt!.recorded_at = corporateAt(70);
    check.receipt!.covered_from = corporateAt(-100);
    check.receipt!.covered_through = corporateAt(2000);
    check.receipt!.valid_until = corporateAt(1800);
  }
  const chronological: TimelineEntry[] = [
    { sequence: 3, event_type: 'observed', previous_event_id: null, record: basis },
    { sequence: 6, event_type: 'observed', previous_event_id: basis.event_id, record: old },
  ];
  if (ack) {
    const copied = structuredClone(old);
    copied.version++;
    copied.event_id = hashId(79001);
    copied.recorded_at = corporateAt(225);
    copied.acknowledgement = {
      event_id: copied.event_id,
      request_id: REQUEST_ID,
      acknowledged_event_id: old.event_id,
      acknowledged_at: copied.recorded_at,
    };
    chronological.push({
      sequence: 9,
      event_type: 'acknowledged',
      previous_event_id: old.event_id,
      record: copied,
    });
  }
  const previous = chronological.at(-1)!.record;
  const legacy: CorporateLegacyCheck = {
    platform_event_id: previous.event_id,
    verification: check.verification,
    reason_code: check.reason_code,
    reference_kind: check.reference_kind,
    reference_at: check.reference_at,
    record_fingerprint: check.record_fingerprint,
    source_checked_at: check.source_checked_at,
    next_check_at: check.next_check_at,
    checked_revision: check.checked_revision,
    receipt_id: check.receipt?.receipt_id ?? null,
  };
  const row = corporateTransition('ready_verified', 300, {
    legacy,
    fault: null,
    change: 'unchanged',
  });
  row.version = previous.version + 1;
  row.first_detected_at = basis.first_detected_at;
  row.snapshot.corporate_transition!.basis_event_id = previous.event_id;
  chronological.push({
    sequence: row.version * 3,
    event_type: 'observed',
    previous_event_id: previous.event_id,
    record: row,
  });
  const items = chronological.reverse();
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
