/// <reference types="node" />
import { createHash } from 'node:crypto';
import type { IncidentRow } from './incident-api';
import type { TimelineEntry, TimelinePage } from './incident-timeline-api';
import { CHECKED, hashId, incident, REQUEST_ID } from './incident-api.test-support';
import {
  confirmationOccurredAt,
  confirmationTransitionState,
  type ConfirmationAssessment,
  type ConfirmationFault,
  type ConfirmationProjection,
  type ConfirmationResult,
} from './confirmation-transition-api';

// Independent, explicitly synthetic public DTOs. These commitments are opaque
// fixture values, never a purported reconstruction of private journal hashes.
export const VISIBLE_OWNER = 'b1234567-1234-1234-1234-123456789abc';
export const confirmationAt = (seconds: number) =>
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
export function confirmationProjection(id = 10, attempt = false): ConfirmationProjection {
  const common = {
    contract: 'platform-confirmation-projection/v1' as const,
    id,
    run_id: REQUEST_ID,
    captured_at: confirmationAt(200 + id),
    operation: 'update' as const,
    identity: {
      account_id: VISIBLE_OWNER,
      account_role: 'benchmark' as const,
      instrument_id: 'TEST:confirmation',
      data_mode: 'fixture' as const,
      currency: 'CNY',
      order_id: hashId(777),
      due_at: confirmationAt(0),
      binding_fingerprint: hashId(789),
    },
  };
  if (attempt) {
    const own = {
      run_id: REQUEST_ID,
      number: 1,
      status: 'waiting_evidence' as const,
      reason_code: 'OPEN_EVIDENCE_MISSING' as const,
      queued_at: confirmationAt(0),
      started_at: confirmationAt(10),
      finished_at: confirmationAt(100 + id),
    };
    return {
      ...common,
      source_relation: 'confirmation_attempts',
      before: { ...own, status: 'running', reason_code: null, finished_at: null },
      after: own,
    };
  }
  const own = {
    id: REQUEST_ID,
    status: 'waiting_evidence' as const,
    reason_code: 'OPEN_EVIDENCE_MISSING' as const,
    attempt: 1,
    created_at: confirmationAt(-60),
    updated_at: confirmationAt(100 + id),
    next_attempt_at: confirmationAt(600),
    lease_until: null,
  };
  return {
    ...common,
    source_relation: 'confirmation_runs',
    before: { ...own, status: 'running', reason_code: null },
    after: own,
  };
}
export function confirmationTransition(
  assessment: ConfirmationAssessment = 'waiting',
  id = 10,
  options: {
    fault?: ConfirmationFault | null;
    attempt?: boolean;
    outcome?: ConfirmationResult['outcome'];
    role?: 'strategy' | 'benchmark';
  } = {},
): IncidentRow {
  const source = confirmationProjection(id, options.attempt);
  if (options.role) source.identity.account_role = options.role;
  source.after.status = (
    {
      waiting: 'waiting_evidence',
      fault: 'failed',
      continuing: 'running',
      success_verified: 'succeeded',
      success_unverified: 'succeeded',
      source_unverified: 'unknown',
    } as const
  )[assessment];
  source.after.reason_code =
    assessment === 'waiting'
      ? 'OPEN_EVIDENCE_MISSING'
      : assessment === 'fault'
        ? 'PROCESSING_FAILED'
        : assessment === 'source_unverified'
          ? 'TASK_REASON_UNRECOGNIZED'
          : null;
  const ownFault: ConfirmationFault = {
    origin: 'source',
    source_event_id: id,
    platform_event_id: null,
    status: 'failed',
    reason_code: 'PROCESSING_FAILED',
    attempt: 1,
    occurred_at: confirmationOccurredAt(source),
  };
  const fault =
    options.fault !== undefined
      ? options.fault
      : assessment === 'fault'
        ? ownFault
        : assessment === 'continuing'
          ? { ...ownFault, source_event_id: 10, occurred_at: confirmationAt(110) }
          : null;
  const outcome = options.outcome ?? 'new_confirmation';
  const evidence = {
    source_projection: source,
    capture_started_at: confirmationAt(-600),
    source_fingerprint: hashId(10000 + id),
    basis_event_id: null as string | null,
    assessment,
    fault,
    historical: false,
    result: assessment.startsWith('success')
      ? {
          status:
            assessment === 'success_verified' ? ('verified' as const) : ('unverified' as const),
          reason:
            assessment === 'success_verified'
              ? ('VERIFIED' as const)
              : ('MISSING_REFERENCE' as const),
          outcome: assessment === 'success_verified' ? outcome : null,
          run_source_event_id:
            assessment === 'success_verified' ? id - Number(!!options.attempt) : null,
          attempt_source_event_id:
            assessment === 'success_verified' ? id - Number(!options.attempt) : null,
          command_key: assessment === 'success_verified' ? `confirm:${REQUEST_ID}:1` : null,
          response_revision: assessment === 'success_verified' ? 0 : null,
          response_state_hash: assessment === 'success_verified' ? hashId(800) : null,
          prefix_fingerprint: assessment === 'success_verified' ? hashId(801) : null,
          confirmation_reference:
            assessment === 'success_verified' && outcome === 'new_confirmation'
              ? hashId(802)
              : null,
          verification: 'immutable_command_and_replayed_prefix' as const,
        }
      : null,
  };
  const row = incident();
  row.binding = {
    ...row.binding,
    source_key: 'order_confirmation',
    instrument_id: source.identity.instrument_id,
    source_id: createHash('sha256')
      .update(`alerts/v1:order_confirmation:${REQUEST_ID}`)
      .digest('hex'),
  };
  row.incident_id = createHash('sha256')
    .update(canonical({ contract: 'platform-incident-binding/v1', binding: row.binding }))
    .digest('hex');
  row.version = ['waiting', 'fault', 'source_unverified'].includes(assessment) ? 1 : 2;
  row.event_id = hashId(30000 + id);
  row.state = confirmationTransitionState(evidence);
  row.snapshot = {
    contract: 'platform-confirmation-transition/v1',
    confirmation_transition: evidence,
  };
  row.source_occurred_at = confirmationOccurredAt(source);
  row.first_detected_at = row.detected_at = row.recorded_at = confirmationAt(400 + id);
  if (row.version > 1) evidence.basis_event_id = hashId(30000);
  return row;
}
export function sampledConfirmation(): IncidentRow {
  const row = confirmationTransition();
  const source = row.snapshot.confirmation_transition!.source_projection;
  const task = incident().snapshot.task!;
  task.kind = 'order_confirmation';
  task.object_id = source.run_id;
  task.id = row.binding.source_id;
  task.instrument_id = source.identity.instrument_id;
  task.occurred_at = confirmationAt(50);
  task.state = 'waiting';
  task.severity = 'info';
  task.reason_code = 'CONFIRMATION_WAITING_EVIDENCE';
  task.source_status = 'waiting_evidence';
  task.message = '原开盘证据尚缺';
  task.confirmation = {
    account_id: VISIBLE_OWNER,
    account_role: source.identity.account_role,
    order_id: source.identity.order_id,
    due_at: source.identity.due_at,
    next_attempt_at: confirmationAt(600),
  };
  row.snapshot = { task, scan: null, monitor: null };
  row.source_occurred_at = task.occurred_at;
  row.event_id = hashId(29999);
  return row;
}
export function confirmationTimeline(withSample = false, count = 8): TimelinePage {
  const first = withSample ? sampledConfirmation() : confirmationTransition();
  const items: TimelineEntry[] = [
    { sequence: 3, event_type: 'observed', previous_event_id: null, record: first },
  ];
  let fault: ConfirmationFault | null = null;
  for (let i = 1; i < count; i++) {
    const prior = items.at(-1)!;
    if (i === 3) {
      const row = structuredClone(prior.record);
      row.version++;
      row.event_id = hashId(40000 + i);
      row.recorded_at = confirmationAt(400 + 10 + i);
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
    const assessment: ConfirmationAssessment =
      i === 1
        ? 'waiting'
        : i === 2
          ? 'fault'
          : i === count - 1
            ? 'success_verified'
            : i === count - 2
              ? 'success_unverified'
              : 'continuing';
    const row = confirmationTransition(assessment, 10 + i, {
      attempt: i % 2 === 1,
      ...(assessment !== 'fault' ? { fault } : {}),
    });
    const e = row.snapshot.confirmation_transition!;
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
