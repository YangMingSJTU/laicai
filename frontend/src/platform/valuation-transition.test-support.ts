/// <reference types="node" />
import { createHash } from 'node:crypto';
import type { IncidentRow } from './incident-api';
import type { TimelineEntry, TimelinePage } from './incident-timeline-api';
import { CHECKED, hashId, incident, REQUEST_ID } from './incident-api.test-support';
import { valuationIncident } from './valuation-incident.test-support';
import {
  valuationReferenceChange,
  valuationTransitionState,
  type ValuationAssessment,
  type ValuationFault,
  type ValuationLegacyCheck,
  type ValuationProjection,
  type ValuationResult,
} from './valuation-transition-api';

// Synthetic public contracts only; no actual hidden UUID, raw report or private
// context is present. Commitments below are deliberately opaque fixture values.
export const VALUATION_OWNER = 'b1234567-1234-1234-1234-123456789abc';
export const VALUATION_SUBJECT = hashId(77001);
export const VALUATION_INSTRUMENT = 'TEST:valuation-lifecycle';
export const valuationAt = (seconds: number) =>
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
    source_key: 'account_valuation',
    source_id: VALUATION_SUBJECT,
    instrument_id: VALUATION_INSTRUMENT,
  };
  row.incident_id = createHash('sha256')
    .update(canonical({ contract: 'platform-incident-binding/v1', binding: row.binding }))
    .digest('hex');
  return row;
}
export function valuationProjection(
  id = 10,
  change: 'first' | 'changed' | 'unchanged' = 'first',
): ValuationProjection {
  const initial = {
    status: 'waiting' as const,
    reason_code: null,
    last_seen_revision: null,
    last_input_hash: null,
    last_report_id: null,
    last_checked_at: null,
    next_check_at: valuationAt(20),
  };
  const before =
    change === 'first'
      ? initial
      : {
          status: 'blocked' as const,
          reason_code: 'PRICE_MISSING' as const,
          last_seen_revision: 9,
          last_input_hash: hashId(600),
          last_report_id: change === 'unchanged' ? hashId(500) : hashId(499),
          last_checked_at: valuationAt(90),
          next_check_at: valuationAt(600),
        };
  return {
    contract: 'platform-valuation-projection/v1',
    id,
    source_relation: 'valuation_jobs',
    subject_reference: VALUATION_SUBJECT,
    captured_at: valuationAt(200 + id),
    operation: 'update',
    identity: {
      account_id: VALUATION_OWNER,
      account_role: 'benchmark',
      instrument_id: VALUATION_INSTRUMENT,
      currency: 'CNY',
      data_mode: 'fixture',
      binding_fingerprint: hashId(700),
    },
    head_revision: 9,
    head_fingerprint: hashId(701),
    before,
    after: {
      status: 'blocked',
      reason_code: 'PRICE_MISSING',
      last_seen_revision: 9,
      last_input_hash: null,
      last_report_id: null,
      last_checked_at: valuationAt(100 + id),
      next_check_at: valuationAt(600 + id),
    },
  };
}
export function valuationTransition(
  assessment: ValuationAssessment = 'waiting',
  id = 10,
  options: {
    initial?: boolean;
    fault?: ValuationFault | null;
    legacy?: ValuationLegacyCheck | null;
    change?: 'first' | 'changed' | 'unchanged';
    revision?: number;
    reportRevision?: number;
  } = {},
): IncidentRow {
  const s = valuationProjection(id, options.change);
  s.after.status = (
    {
      waiting: 'blocked',
      fault: 'blocked',
      continuing: 'incomplete',
      ready_verified: 'ready',
      ready_unverified: 'ready',
      source_unverified: 'unknown',
    } as const
  )[assessment];
  s.after.reason_code =
    assessment === 'waiting' || assessment === 'continuing'
      ? 'PRICE_MISSING'
      : assessment === 'fault'
        ? 'VALUATION_PROVIDER_UNAVAILABLE'
        : assessment === 'source_unverified'
          ? 'VALUATION_REASON_UNRECOGNIZED'
          : null;
  if (['ready', 'incomplete'].includes(s.after.status)) {
    s.after.last_input_hash = hashId(600);
    s.after.last_report_id = hashId(500);
  }
  if (options.initial) {
    s.before = null;
    s.operation = 'insert';
    s.after = {
      status: 'waiting',
      reason_code: null,
      last_seen_revision: null,
      last_input_hash: null,
      last_report_id: null,
      last_checked_at: null,
      next_check_at: valuationAt(600),
    };
  }
  if (options.revision !== undefined) {
    s.head_revision = options.revision;
    s.after.last_seen_revision = options.revision;
    if (s.before?.last_seen_revision !== null && s.before)
      s.before.last_seen_revision = options.revision;
  }
  const ownFault: ValuationFault = {
    origin: 'source',
    source_event_id: id,
    platform_event_id: null,
    status: 'blocked',
    reason_code: 'VALUATION_PROVIDER_UNAVAILABLE',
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
          ? { ...ownFault, source_event_id: 10, occurred_at: valuationAt(110) }
          : null;
  const ready = assessment.startsWith('ready_');
  const result: ValuationResult | null = !ready
    ? null
    : assessment === 'ready_unverified'
      ? {
          status: 'unverified',
          reason: 'INPUT_UNVERIFIED',
          source_event_id: id,
          outcome: null,
          source_checked_at: null,
          checked_revision: null,
          reference_change: null,
          report: null,
          head_fingerprint: null,
          prefix_fingerprint: null,
          verification: 'captured_check_and_reproduced_report',
        }
      : {
          status: 'verified',
          reason: 'VERIFIED',
          source_event_id: id,
          outcome: 'ready_report',
          source_checked_at: s.after.last_checked_at,
          checked_revision: s.head_revision,
          reference_change: valuationReferenceChange(s),
          report: {
            report_id: hashId(500),
            sequence: 1,
            account_revision: options.reportRevision ?? 7,
            state_hash: hashId(601),
            input_hash: hashId(600),
            manifest_hash: hashId(602),
            payload_hash: hashId(603),
            as_of: valuationAt(50),
            known_at: valuationAt(60),
            recorded_at: valuationAt(70),
          },
          head_fingerprint: s.head_fingerprint,
          prefix_fingerprint: hashId(702),
          verification: 'captured_check_and_reproduced_report',
        };
  const evidence = {
    source_projection: s,
    capture_started_at: valuationAt(-600),
    source_fingerprint: hashId(78000 + id),
    basis_event_id: ['waiting', 'fault', 'source_unverified'].includes(assessment)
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
  row.state = valuationTransitionState(evidence);
  row.snapshot = { contract: 'platform-valuation-transition/v1', valuation_transition: evidence };
  row.source_occurred_at = s.after.last_checked_at;
  row.first_detected_at = row.detected_at = row.recorded_at = valuationAt(400 + id);
  return row;
}
export function valuationSample(waiting = true): IncidentRow {
  const row = bind(incident()),
    task = row.snapshot.task!;
  task.id = VALUATION_SUBJECT;
  task.kind = 'account_valuation';
  task.object_id = VALUATION_OWNER;
  task.instrument_id = VALUATION_INSTRUMENT;
  task.attempt = null;
  task.reason_code = waiting ? 'ACCOUNT_JOB_WAITING_INPUT' : 'ACCOUNT_JOB_BLOCKED';
  task.severity = waiting ? 'info' : 'error';
  task.state = waiting ? 'waiting' : 'active';
  task.source_status = 'blocked';
  task.occurred_at = valuationAt(50);
  task.message = waiting ? '估值依据待齐' : '估值检查受阻';
  task.account_job = {
    account_id: VALUATION_OWNER,
    account_role: 'benchmark',
    currency: 'CNY',
    current_revision: 9,
    last_seen_revision: 8,
    next_check_at: valuationAt(600),
  };
  row.event_id = hashId(79990);
  row.state = waiting ? 'waiting' : 'open';
  row.source_occurred_at = task.occurred_at;
  row.first_detected_at = row.detected_at = row.recorded_at = valuationAt(410);
  return row;
}
export function valuationTransitionTimeline(
  sample: 'none' | 'waiting' | 'fault' = 'none',
  count = 8,
): TimelinePage {
  const first = sample === 'none' ? valuationTransition() : valuationSample(sample === 'waiting');
  const items: TimelineEntry[] = [
    { sequence: 3, event_type: 'observed', previous_event_id: null, record: first },
  ];
  let fault: ValuationFault | null =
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
      row.recorded_at = valuationAt(410 + i);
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
    const assessment: ValuationAssessment =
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
              : 'continuing';
    const row = valuationTransition(assessment, 10 + i, {
      ...(assessment !== 'fault' ? { fault } : {}),
      change: i === count - 1 ? 'unchanged' : 'first',
    });
    const e = row.snapshot.valuation_transition!;
    const previousSource = prior.record.snapshot.valuation_transition?.source_projection;
    if (previousSource) {
      e.source_projection.before = structuredClone(previousSource.after);
      e.source_projection.operation = 'update';
      if (e.result?.status === 'verified')
        e.result.reference_change = valuationReferenceChange(e.source_projection);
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
export function valuationLegacyTimeline(
  verification: 'verified' | 'unverified' = 'verified',
  ack = false,
): TimelinePage {
  const basis = valuationSample(false);
  basis.first_detected_at = basis.detected_at = basis.recorded_at = valuationAt(55);
  const old = bind(valuationIncident(verification)),
    check = old.snapshot.valuation!;
  old.first_detected_at = basis.first_detected_at;
  old.event_id = hashId(79000);
  old.detected_at = valuationAt(210);
  old.recorded_at = valuationAt(220);
  old.source_occurred_at = verification === 'verified' ? valuationAt(200) : null;
  check.object_id = VALUATION_OWNER;
  check.account_role = 'benchmark';
  check.basis_event_id = basis.event_id;
  check.reference_at = verification === 'verified' ? basis.source_occurred_at! : old.detected_at;
  if (verification === 'verified') {
    check.source_checked_at = valuationAt(200);
    check.next_check_at = valuationAt(600);
    check.report!.report_id = hashId(500);
    check.report!.as_of = valuationAt(50);
    check.report!.known_at = valuationAt(60);
    check.report!.recorded_at = valuationAt(70);
  }
  const chronological: TimelineEntry[] = [
    { sequence: 3, event_type: 'observed', previous_event_id: null, record: basis },
    { sequence: 6, event_type: 'observed', previous_event_id: basis.event_id, record: old },
  ];
  if (ack) {
    const copied = structuredClone(old);
    copied.version++;
    copied.event_id = hashId(79001);
    copied.recorded_at = valuationAt(225);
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
  const legacy: ValuationLegacyCheck = {
    platform_event_id: previous.event_id,
    verification: check.verification,
    reason_code: check.reason_code,
    reference_kind: check.reference_kind,
    reference_at: check.reference_at,
    record_fingerprint: check.record_fingerprint,
    source_checked_at: check.source_checked_at,
    next_check_at: check.next_check_at,
    checked_revision: check.checked_revision,
    report_id: check.report?.report_id ?? null,
  };
  const row = valuationTransition('ready_verified', 300, {
    legacy,
    fault: null,
    change: 'unchanged',
  });
  row.version = previous.version + 1;
  row.first_detected_at = basis.first_detected_at;
  row.snapshot.valuation_transition!.basis_event_id = previous.event_id;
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
