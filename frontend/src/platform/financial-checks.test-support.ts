import type { ComparisonCheckEvidence, CorporateCheckEvidence, IncidentRow } from './incident-api';
import type { TimelineEntry, TimelinePage } from './incident-timeline-api';
import { CHECKED, hashId, REQUEST_ID } from './incident-api.test-support';
import { valuationBasis } from './valuation-incident.test-support';

export type FinancialCheckKind = 'corporate_action' | 'account_comparison';
export function financialCheckBasis(kind: FinancialCheckKind): IncidentRow {
  const row = valuationBasis(),
    task = row.snapshot.task!;
  task.kind = row.binding.source_key = kind;
  task.reason_code =
    kind === 'corporate_action' ? 'ACCOUNT_JOB_BLOCKED' : 'COMPARISON_CHECK_BLOCKED';
  task.message = kind === 'corporate_action' ? '公司行动检查受阻' : '比较检查受阻';
  if (kind === 'account_comparison') {
    task.account_job = null;
    task.comparison_job = {
      account_id: REQUEST_ID,
      currency: 'CNY',
      next_check_at: '2026-10-16T07:10:00Z',
      strategy: {
        current_revision: 9,
        last_seen_revision: 8,
        current_valuation_sequence: 20,
        last_seen_valuation_sequence: 18,
        valuation_checked_at: '2026-10-16T06:59:00Z',
      },
      benchmark: {
        current_revision: 7,
        last_seen_revision: 6,
        current_valuation_sequence: 24,
        last_seen_valuation_sequence: 22,
        valuation_checked_at: '2026-10-16T06:59:00Z',
      },
    };
  }
  return row;
}
export function financialCheckIncident(
  kind: FinancialCheckKind,
  verification: 'verified' | 'unverified' = 'verified',
): IncidentRow {
  const basis = financialCheckBasis(kind);
  const common = {
    basis_event_id: basis.event_id,
    object_id: REQUEST_ID,
    currency: 'CNY',
    reference_kind: 'source_check' as const,
    reference_at: basis.source_occurred_at!,
    record_fingerprint: hashId(5100),
    verification,
    source_checked_at: '2026-10-16T07:40:00.000001Z',
    next_check_at: '2026-10-16T08:40:00Z',
  };
  let snapshot: IncidentRow['snapshot'];
  if (kind === 'corporate_action') {
    const corporate: CorporateCheckEvidence = {
      ...common,
      account_role: 'strategy',
      checked_revision: 9,
      reason_code: 'CORPORATE_RECEIPT_VERIFIED',
      receipt: {
        receipt_id: hashId(6100),
        input_hash: hashId(6101),
        covered_from: '2026-10-16T00:00:00Z',
        covered_through: '2026-10-16T20:00:00Z',
        available_at: '2026-10-16T07:30:00Z',
        recorded_at: '2026-10-16T07:39:00Z',
        valid_until: '2026-10-16T09:00:00Z',
        verification: 'hash_and_metadata',
      },
    };
    if (verification === 'unverified')
      Object.assign(corporate, {
        reason_code: 'CORPORATE_RECOVERY_UNVERIFIED',
        reference_kind: 'platform_observation',
        reference_at: '2026-10-16T07:41:00Z',
        source_checked_at: null,
        next_check_at: null,
        checked_revision: null,
        receipt: null,
      });
    snapshot = { contract: 'platform-corporate-check/v1', corporate };
  } else {
    const comparison: ComparisonCheckEvidence = {
      ...common,
      reason_code: 'COMPARISON_REFERENCE_VERIFIED',
      checked_strategy_revision: 9,
      checked_benchmark_revision: 7,
      checked_strategy_valuation_sequence: 20,
      checked_benchmark_valuation_sequence: 24,
      report: {
        report_id: hashId(6200),
        strategy_revision: 9,
        benchmark_revision: 7,
        strategy_state_hash: hashId(6201),
        benchmark_state_hash: hashId(6202),
        strategy_watermark: 20,
        benchmark_watermark: 24,
        input_hash: hashId(6203),
        manifest_hash: hashId(6204),
        payload_hash: hashId(6205),
        start_at: '2026-10-15T06:00:00Z',
        end_at: '2026-10-16T06:00:00Z',
        known_at: '2026-10-16T07:38:00Z',
        recorded_at: '2026-10-16T07:39:00Z',
        verification: 'hash_and_heads',
      },
    };
    if (verification === 'unverified')
      Object.assign(comparison, {
        reason_code: 'COMPARISON_RECOVERY_UNVERIFIED',
        reference_kind: 'platform_observation',
        reference_at: '2026-10-16T07:41:00Z',
        source_checked_at: null,
        next_check_at: null,
        checked_strategy_revision: null,
        checked_benchmark_revision: null,
        checked_strategy_valuation_sequence: null,
        checked_benchmark_valuation_sequence: null,
        report: null,
      });
    snapshot = { contract: 'platform-comparison-check/v1', comparison };
  }
  return {
    ...basis,
    version: 2,
    event_id: hashId(4100),
    state: verification === 'verified' ? 'recovered' : 'unverified',
    snapshot,
    source_occurred_at: verification === 'verified' ? common.source_checked_at : null,
    detected_at: '2026-10-16T07:41:00Z',
    recorded_at: '2026-10-16T07:42:00Z',
  };
}
export function financialCheckTimeline(
  kind: FinancialCheckKind,
  verification: 'verified' | 'unverified' = 'verified',
  copy?: 'acknowledged' | 'not_reported',
): TimelinePage {
  const basis = financialCheckBasis(kind),
    head = financialCheckIncident(kind, verification);
  const items: TimelineEntry[] = [
    { sequence: 4, event_type: 'observed', previous_event_id: basis.event_id, record: head },
    { sequence: 2, event_type: 'observed', previous_event_id: null, record: basis },
  ];
  if (copy) {
    const record: IncidentRow = {
      ...structuredClone(head),
      version: 3,
      event_id: hashId(4101),
      state: copy === 'not_reported' ? 'unverified' : head.state,
      detected_at: copy === 'not_reported' ? '2026-10-16T07:43:00Z' : head.detected_at,
      recorded_at: '2026-10-16T07:44:00Z',
      acknowledgement:
        copy === 'acknowledged'
          ? {
              event_id: hashId(4101),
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
export const checkEvidence = (row: IncidentRow) =>
  (row.snapshot.corporate ?? row.snapshot.comparison)!;
