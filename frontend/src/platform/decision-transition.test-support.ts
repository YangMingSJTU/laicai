/// <reference types="node" />
import { createHash } from 'node:crypto';
import type { IncidentRow } from './incident-api';
import type { TimelinePage, TimelineEntry } from './incident-timeline-api';
import { CHECKED, hashId, incident, REQUEST_ID } from './incident-api.test-support';
import {
  decisionTransitionState,
  type DecisionAssessment,
  type DecisionFault,
  type DecisionMissed,
  type DecisionResult,
  type DecisionWindow,
} from './decision-transition-api';

export const DECISION_OWNER = 'b1234567-1234-1234-1234-123456789abc',
  DECISION_RELEASE = 'c1234567-1234-1234-1234-123456789abc',
  DECISION_SUBJECT = hashId(198000),
  DECISION_INSTRUMENT = 'TEST:decision-lifecycle';
export const decisionAt = (seconds: number) =>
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
    source_key: 'decision_window',
    source_id: DECISION_SUBJECT,
    instrument_id: DECISION_INSTRUMENT,
  };
  row.incident_id = createHash('sha256')
    .update(canonical({ contract: 'platform-incident-binding/v1', binding: row.binding }))
    .digest('hex');
  return row;
}
export function decisionTransition(
  assessment: DecisionAssessment = 'waiting',
  id = 10,
  options: {
    initial?: boolean;
    outcome?: 'submitted' | 'no_trade' | 'missed' | 'superseded';
    fault?: DecisionFault | null;
    gap?: boolean;
  } = {},
): IncidentRow {
  const outcome = options.outcome ?? 'no_trade',
    terminal = assessment.startsWith('terminal_');
  const base: DecisionWindow = {
    status: 'waiting',
    reason_code: null,
    successor_reason_code: null,
    last_checked_at: null,
    next_check_at: decisionAt(120),
    order_fingerprint: null,
  };
  const checked = decisionAt(130 + id);
  const after: DecisionWindow = options.initial
    ? { ...base }
    : {
        status: terminal
          ? outcome
          : assessment === 'source_unverified'
            ? 'unknown'
            : assessment === 'fault'
              ? 'blocked'
              : 'waiting_input',
        reason_code: terminal
          ? outcome === 'no_trade'
            ? 'TARGET_ALREADY_MET'
            : outcome === 'missed'
              ? 'WINDOW_EXPIRED'
              : outcome === 'superseded'
                ? 'RESUME_EPOCH_INACTIVE'
                : null
          : assessment === 'fault'
            ? 'DECISION_FAILED'
            : assessment === 'source_unverified'
              ? 'DECISION_REASON_UNRECOGNIZED'
              : 'REGISTERED_FORMAL_OBSERVATION_REQUIRED',
        successor_reason_code: options.gap ? 'NEXT_COVERAGE_MISSING' : null,
        last_checked_at: terminal ? decisionAt(outcome === 'superseded' ? 80 : 350) : checked,
        next_check_at: terminal || assessment === 'source_unverified' ? null : decisionAt(220),
        order_fingerprint: terminal && outcome === 'submitted' ? hashId(702) : null,
      };
  const source = {
    contract: 'platform-decision-projection/v1' as const,
    id,
    source_relation: 'decision_windows' as const,
    subject_reference: DECISION_SUBJECT,
    captured_at: decisionAt(600 + id),
    operation: options.initial ? ('insert' as const) : ('update' as const),
    identity: {
      account_id: DECISION_OWNER,
      release_id: DECISION_RELEASE,
      instrument_id: DECISION_INSTRUMENT,
      currency: 'CNY',
      data_mode: 'fixture' as const,
      binding_fingerprint: hashId(700),
      window_fingerprint: hashId(710),
      resume_fingerprint: hashId(711),
      resume_revision: 3,
      resume_processed_at: decisionAt(0),
      created_at: decisionAt(10),
      decision_close: decisionAt(100),
      window_start: decisionAt(120),
      window_end: decisionAt(240),
      opens_at: decisionAt(240),
      execution_closes_at: decisionAt(500),
    },
    prefix: { revision: 6, state_fingerprint: hashId(701) },
    no_trade:
      terminal && outcome === 'no_trade'
        ? {
            reference_fingerprint: hashId(703),
            sequence: 1,
            account_revision: 5,
            consumed_at: decisionAt(180),
          }
        : null,
    before: options.initial ? null : base,
    after,
  };
  const ownFault: DecisionFault = {
    origin: 'source',
    source_event_id: id,
    platform_event_id: null,
    reason_code: 'DECISION_FAILED',
    occurred_at: checked,
  };
  const fault =
    options.fault !== undefined
      ? options.fault
      : assessment === 'fault'
        ? ownFault
        : assessment === 'continuing'
          ? { ...ownFault, source_event_id: 10, occurred_at: decisionAt(140) }
          : null;
  const missed: DecisionMissed | null =
    terminal && outcome === 'missed'
      ? {
          origin: 'source',
          source_event_id: id,
          platform_event_id: null,
          reason_code: after.reason_code,
          occurred_at: after.last_checked_at!,
        }
      : null;
  const result: DecisionResult | null = !terminal
    ? null
    : assessment === 'terminal_unverified'
      ? {
          status: 'unverified',
          reason: 'INPUT_UNVERIFIED',
          source_event_id: id,
          outcome: null,
          source_checked_at: null,
          verification: null,
          prefix: null,
          reference: null,
        }
      : {
          status: 'verified',
          reason: 'VERIFIED',
          source_event_id: id,
          outcome,
          source_checked_at: after.last_checked_at,
          verification:
            outcome === 'submitted'
              ? 'submit_fact_and_command'
              : outcome === 'no_trade'
                ? 'no_trade_receipt_and_command'
                : 'captured_terminal_and_binding',
          prefix: { ...source.prefix, prefix_fingerprint: hashId(704) },
          reference:
            outcome === 'submitted' || outcome === 'no_trade'
              ? {
                  kind: outcome === 'submitted' ? 'submit_fact' : 'no_trade_receipt',
                  reference_fingerprint: hashId(outcome === 'submitted' ? 705 : 703),
                  original_revision: 5,
                  original_processed_at: decisionAt(180),
                  receipt_sequence: outcome === 'no_trade' ? 1 : null,
                  order_fingerprint: after.order_fingerprint,
                }
              : null,
        };
  const e = {
    source_projection: source,
    capture_started_at: decisionAt(-600),
    source_fingerprint: hashId(199000 + id),
    basis_event_id: fault && assessment !== 'fault' ? hashId(199999) : null,
    assessment,
    fault,
    missed,
    legacy_notice: null,
    historical: missed !== null || !!options.gap,
    result,
  };
  const row = bind(incident());
  row.version = e.basis_event_id === null ? 1 : 2;
  row.event_id = hashId(200000 + id);
  row.state = decisionTransitionState(e);
  row.snapshot = { contract: 'platform-decision-transition/v1', decision_transition: e };
  row.history_terminal = e.historical;
  row.source_occurred_at = after.last_checked_at;
  row.first_detected_at = row.detected_at = row.recorded_at = decisionAt(700 + id);
  return row;
}
export function decisionSample(
  notice:
    | 'DECISION_WINDOW_OVERDUE'
    | 'DECISION_CHECK_BLOCKED'
    | 'DECISION_WINDOW_MISSED'
    | 'DECISION_NEXT_COVERAGE_MISSING' = 'DECISION_WINDOW_OVERDUE',
): IncidentRow {
  const row = bind(incident()),
    task = row.snapshot.task!;
  task.id = DECISION_SUBJECT;
  task.kind = 'decision_window';
  task.object_id = DECISION_OWNER;
  task.instrument_id = DECISION_INSTRUMENT;
  task.reason_code = notice;
  task.severity = ['DECISION_WINDOW_OVERDUE', 'DECISION_NEXT_COVERAGE_MISSING'].includes(notice)
    ? 'warning'
    : 'error';
  task.state = 'active';
  task.attempt = null;
  task.source_status =
    notice === 'DECISION_CHECK_BLOCKED'
      ? 'blocked'
      : notice === 'DECISION_WINDOW_MISSED'
        ? 'missed'
        : notice === 'DECISION_NEXT_COVERAGE_MISSING'
          ? 'no_trade'
          : 'waiting_input';
  task.occurred_at = decisionAt(
    notice === 'DECISION_WINDOW_OVERDUE'
      ? 240
      : notice === 'DECISION_CHECK_BLOCKED'
        ? 230
        : notice === 'DECISION_NEXT_COVERAGE_MISSING'
          ? 350
          : 260,
  );
  task.message = 'TEST：原决策窗口提醒';
  task.decision_window = {
    account_id: DECISION_OWNER,
    window_id: hashId(713),
    release_id: DECISION_RELEASE,
    resume_fact_id: hashId(712),
    decision_close: decisionAt(100),
    window_start: decisionAt(120),
    window_end: decisionAt(240),
    opens_at: decisionAt(240),
    execution_closes_at: decisionAt(500),
    last_checked_at: decisionAt(
      notice === 'DECISION_WINDOW_MISSED'
        ? 260
        : notice === 'DECISION_NEXT_COVERAGE_MISSING'
          ? 350
          : 230,
    ),
    next_check_at: ['DECISION_WINDOW_MISSED', 'DECISION_NEXT_COVERAGE_MISSING'].includes(notice)
      ? null
      : decisionAt(235),
    successor_missing: notice === 'DECISION_NEXT_COVERAGE_MISSING',
  };
  row.event_id = hashId(200099);
  row.source_occurred_at = task.occurred_at;
  row.history_terminal = ['DECISION_WINDOW_MISSED', 'DECISION_NEXT_COVERAGE_MISSING'].includes(
    notice,
  );
  row.first_detected_at = row.detected_at = row.recorded_at = decisionAt(705);
  return row;
}
export function decisionTimeline(
  sample: 'none' | 'overdue' | 'fault' | 'missed' = 'none',
  count = 8,
  outcome: 'submitted' | 'no_trade' | 'missed' | 'superseded' = 'no_trade',
): TimelinePage {
  if (count < 5) throw new Error('At least five explicit source/ACK stages');
  const first =
    sample === 'none'
      ? decisionTransition('waiting', 10, { initial: true })
      : decisionSample(
          sample === 'fault'
            ? 'DECISION_CHECK_BLOCKED'
            : sample === 'missed'
              ? 'DECISION_WINDOW_MISSED'
              : 'DECISION_WINDOW_OVERDUE',
        );
  const items: TimelineEntry[] = [
    { sequence: 3, event_type: 'observed', previous_event_id: null, record: first },
  ];
  let fault: DecisionFault | null =
    sample === 'fault'
      ? {
          origin: 'sample',
          source_event_id: null,
          platform_event_id: first.event_id,
          reason_code: 'DECISION_CHECK_BLOCKED',
          occurred_at: first.source_occurred_at!,
        }
      : null;
  let missed: DecisionMissed | null =
    sample === 'missed'
      ? {
          origin: 'sample',
          source_event_id: null,
          platform_event_id: first.event_id,
          reason_code: 'DECISION_WINDOW_MISSED',
          occurred_at: first.source_occurred_at!,
        }
      : null;
  let legacy: null | {
    platform_event_id: string;
    reason_code: 'DECISION_WINDOW_OVERDUE' | 'DECISION_CHECK_BLOCKED' | 'DECISION_WINDOW_MISSED';
    source_status: 'blocked' | 'waiting_input' | 'missed';
    occurred_at: string;
    source_checked_at: string;
    record_fingerprint: string;
  } = null;
  if (sample !== 'none')
    legacy = {
      platform_event_id: first.event_id,
      reason_code:
        sample === 'fault'
          ? 'DECISION_CHECK_BLOCKED'
          : sample === 'missed'
            ? 'DECISION_WINDOW_MISSED'
            : 'DECISION_WINDOW_OVERDUE',
      source_status:
        sample === 'fault' ? 'blocked' : sample === 'missed' ? 'missed' : 'waiting_input',
      occurred_at: first.source_occurred_at!,
      source_checked_at: first.snapshot.task!.decision_window!.last_checked_at!,
      record_fingerprint: hashId(199998),
    };
  for (let index = 1; index < count; index++) {
    const previous = items.at(-1)!.record,
      old = previous.snapshot.decision_transition;
    if (index === count - 2) {
      const row = structuredClone(previous);
      row.version++;
      row.event_id = hashId(201000 + index);
      row.recorded_at = decisionAt(710 + index);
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
    const isTerminal = index >= count - 3;
    const assessment: DecisionAssessment = isTerminal
      ? 'terminal_verified'
      : sample === 'missed' || sample === 'overdue'
        ? 'source_unverified'
        : index === 2 && sample === 'none'
          ? 'fault'
          : index % 5 === 0
            ? 'source_unverified'
            : fault
              ? 'continuing'
              : 'waiting';
    const target = sample === 'missed' ? 'missed' : outcome;
    const row = decisionTransition(
      assessment,
      10 + index,
      assessment === 'fault'
        ? {}
        : {
            fault,
            outcome: target,
            gap: isTerminal && index === count - 1 && target !== 'superseded',
          },
    );
    const e = row.snapshot.decision_transition!;
    if (old) e.source_projection.before = structuredClone(old.source_projection.after);
    if (legacy) e.legacy_notice = structuredClone(legacy);
    if (legacy && sample !== 'missed' && !isTerminal) {
      e.source_projection.after.last_checked_at = new Date(
        Date.parse(decisionAt(231)) + index,
      ).toISOString();
      if (e.source_projection.after.next_check_at !== null)
        e.source_projection.after.next_check_at = decisionAt(239);
    }
    if (assessment === 'fault') fault = e.fault;
    if (sample === 'missed') {
      e.missed = missed;
      e.historical = true;
      if (isTerminal) {
        e.source_projection.after.last_checked_at = missed!.occurred_at;
        e.result!.source_checked_at = missed!.occurred_at;
      }
    } else if (e.missed) missed = e.missed;
    if (old?.missed) e.missed = old.missed;
    e.basis_event_id = previous.event_id;
    row.version = previous.version + 1;
    row.first_detected_at = first.first_detected_at;
    row.history_terminal = e.historical;
    row.state = decisionTransitionState(e);
    row.source_occurred_at = e.source_projection.after.last_checked_at;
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
