import type { IncidentRow, ValuationCheckEvidence } from './incident-api';
import type { TimelineEntry, TimelinePage } from './incident-timeline-api';
import { CHECKED, hashId, incident, REQUEST_ID } from './incident-api.test-support';

// Explicit TEST-only observations: no database, report payload or monetary values.
export function valuationBasis(): IncidentRow {
  const row = incident();
  const task = row.snapshot.task!;
  task.kind = 'account_valuation';
  task.attempt = null;
  task.state = 'active';
  task.reason_code = 'ACCOUNT_JOB_BLOCKED';
  task.severity = 'error';
  task.source_status = 'blocked';
  task.message = '最近估值检查受阻';
  task.suggested_action = '核对独立账户侧的估值依据。';
  task.account_job = {
    account_id: REQUEST_ID,
    account_role: 'strategy',
    currency: 'CNY',
    current_revision: 9,
    last_seen_revision: 8,
    next_check_at: '2026-10-16T07:10:00Z',
  };
  row.binding.source_key = task.kind;
  return row;
}

export function valuationIncident(
  verification: 'verified' | 'unverified' = 'verified',
): IncidentRow {
  const basis = valuationBasis();
  const valuation: ValuationCheckEvidence = {
    basis_event_id: basis.event_id,
    object_id: REQUEST_ID,
    account_role: 'strategy',
    currency: 'CNY',
    reference_kind: 'source_check',
    reference_at: basis.source_occurred_at!,
    record_fingerprint: hashId(5000),
    verification,
    reason_code: 'VALUATION_REPORT_VERIFIED',
    source_checked_at: '2026-10-16T07:40:00.000001Z',
    next_check_at: '2026-10-16T08:40:00Z',
    checked_revision: 9,
    report: {
      report_id: hashId(6000),
      account_revision: 7,
      last_fact_id: hashId(6001),
      state_hash: hashId(6002),
      binding_hash: hashId(6003),
      input_hash: hashId(6004),
      manifest_hash: hashId(6005),
      payload_hash: hashId(6006),
      as_of: '2026-10-16T06:00:00Z',
      known_at: '2026-10-16T07:38:00Z',
      recorded_at: '2026-10-16T07:39:00Z',
      verification: 'hash_and_anchor',
    },
  };
  if (verification === 'unverified')
    Object.assign(valuation, {
      reference_kind: 'platform_observation',
      reference_at: '2026-10-16T07:41:00Z',
      reason_code: 'VALUATION_RECOVERY_UNVERIFIED',
      source_checked_at: null,
      next_check_at: null,
      checked_revision: null,
      report: null,
    });
  return {
    ...basis,
    version: 2,
    event_id: hashId(4000),
    state: verification === 'verified' ? 'recovered' : 'unverified',
    snapshot: { contract: 'platform-valuation-check/v1', valuation },
    source_occurred_at: valuation.source_checked_at,
    detected_at: '2026-10-16T07:41:00Z',
    recorded_at: '2026-10-16T07:42:00Z',
  };
}

export function valuationTimeline(
  verification: 'verified' | 'unverified' = 'verified',
  copy?: 'acknowledged' | 'not_reported',
): TimelinePage {
  const basis = valuationBasis(),
    head = valuationIncident(verification);
  const items: TimelineEntry[] = [
    { sequence: 4, event_type: 'observed', previous_event_id: basis.event_id, record: head },
    { sequence: 2, event_type: 'observed', previous_event_id: null, record: basis },
  ];
  if (copy) {
    const record: IncidentRow = {
      ...structuredClone(head),
      version: 3,
      event_id: hashId(4001),
      state: copy === 'not_reported' ? 'unverified' : head.state,
      detected_at: copy === 'not_reported' ? '2026-10-16T07:43:00Z' : head.detected_at,
      recorded_at: '2026-10-16T07:44:00Z',
      acknowledgement:
        copy === 'acknowledged'
          ? {
              event_id: hashId(4001),
              request_id: REQUEST_ID,
              acknowledged_event_id: head.event_id,
              acknowledged_at: '2026-10-16T07:44:00Z',
            }
          : null,
    };
    items.unshift({ sequence: 6, event_type: copy, previous_event_id: head.event_id, record });
  }
  return {
    scope: 'fixture',
    incident_id: basis.incident_id,
    head_event_id: items[0].record.event_id,
    checked_at: CHECKED,
    watermark: 100,
    total_events: items.length,
    items,
    next_cursor: null,
  };
}
