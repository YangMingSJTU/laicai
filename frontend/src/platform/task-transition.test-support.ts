/// <reference types="node" />
import { createHash } from 'node:crypto';
import { CHECKED, hashId, incident, REQUEST_ID } from './incident-api.test-support';
import type { IncidentRow } from './incident-api';
import type { TimelineEntry, TimelinePage } from './incident-timeline-api';
import {
  taskSourceOccurredAt,
  taskTransitionState,
  type TaskSourceEvent,
  type TaskTransitionAssessment,
  type TaskTransitionEvidence,
} from './task-transition-api';

// Synthetic closed DTOs only; no journal, receipt or real source is written.
const at = (minute: number, second = 0) =>
  new Date(Date.UTC(2026, 9, 16, 7, minute, second)).toISOString().replace('.000Z', 'Z');
function canonical(value: unknown): string {
  if (value !== null && typeof value === 'object' && !Array.isArray(value))
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonical((value as Record<string, unknown>)[key])}`)
      .join(',')}}`;
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  return JSON.stringify(value);
}
export function sourceFixtureFingerprint(source: TaskSourceEvent) {
  return createHash('sha256').update(canonical(source)).digest('hex');
}
function bindingIdentity(row: IncidentRow) {
  row.binding.source_id = createHash('sha256')
    .update(`alerts/v1:${row.binding.source_key}:${REQUEST_ID}`)
    .digest('hex');
  if (row.snapshot.task) row.snapshot.task.id = row.binding.source_id;
  row.incident_id = createHash('sha256')
    .update(canonical({ contract: 'platform-incident-binding/v1', binding: row.binding }))
    .digest('hex');
  return row;
}
export function taskSource(
  id = 10,
  relation: TaskSourceEvent['source_relation'] = 'research_runs',
): TaskSourceEvent {
  const identity = {
    job_type: 'market_research' as const,
    instrument_id: 'TEST:sample',
    data_mode: 'fixture' as const,
    kind: 'formal' as const,
    decision_date: '2026-10-16',
    window_start: at(0),
    window_end: at(50),
    release_id: null,
    instance_revision: null,
  };
  const dataset = {
    release_id: REQUEST_ID,
    dataset_id: hashId(900),
    instrument_id: identity.instrument_id,
    data_mode: identity.data_mode,
  };
  const state = { status: 'failed' as const, reason_code: 'PROCESSING_FAILED' as const };
  const run = {
    id: REQUEST_ID,
    ...state,
    attempt: 1,
    created_at: at(0),
    updated_at: at(10, id),
    next_attempt_at: null,
    lease_until: null,
  };
  const attempt = {
    run_id: REQUEST_ID,
    number: 1,
    ...state,
    queued_at: at(0),
    started_at: at(1),
    finished_at: at(10, id),
  };
  const common = {
    id,
    contract: 'platform-task-source/v1' as const,
    run_id: REQUEST_ID,
    captured_at: at(20, id),
    operation: 'update' as const,
  };
  if (relation === 'research_runs')
    return {
      ...common,
      source_relation: relation,
      before: { ...run, ...identity, status: 'running', observation_id: null, snapshot_id: null },
      after: { ...run, ...identity, observation_id: null, snapshot_id: null },
      context: null,
    };
  if (relation === 'backtest_runs')
    return {
      ...common,
      source_relation: relation,
      before: { ...run, ...dataset, status: 'running', report_id: null },
      after: { ...run, ...dataset, report_id: null },
      context: null,
    };
  return {
    ...common,
    source_relation: relation,
    before: { ...attempt, status: 'running', finished_at: null },
    after: attempt,
    context: relation === 'research_attempts' ? identity : dataset,
  } as TaskSourceEvent;
}
export function taskTransition(
  assessment: TaskTransitionAssessment = 'fault',
  id = assessment === 'fault' ? 10 : 20,
  relation?: TaskSourceEvent['source_relation'],
): IncidentRow {
  const source = taskSource(id, relation);
  source.after.status = (
    {
      fault: 'failed',
      continuing: 'running',
      cancelled: 'cancelled',
      success_verified: 'succeeded',
      success_unverified: 'succeeded',
      source_unverified: 'unknown',
    } as const
  )[assessment];
  if (source.before?.status === source.after.status) source.before.status = 'queued';
  if (source.before) source.before.reason_code = null;
  const retry = assessment === 'continuing' || assessment.startsWith('success');
  source.after.reason_code =
    assessment === 'cancelled'
      ? 'USER_CANCELLED'
      : assessment === 'source_unverified'
        ? 'TASK_REASON_UNRECOGNIZED'
        : retry
          ? null
          : 'PROCESSING_FAILED';
  if (retry) {
    for (const own of [source.before, source.after]) {
      if (!own) continue;
      if ('attempt' in own) own.attempt = 2;
      else {
        own.number = 2;
        own.queued_at = at(10, id - 2);
        own.started_at = own.status === 'queued' ? null : at(10, id - 1);
        if (own.status === 'running' || own.status === 'queued') own.finished_at = null;
      }
    }
  }
  if (assessment === 'success_verified') {
    if ('observation_id' in source.after) source.after.observation_id = hashId(8000);
    if ('report_id' in source.after) source.after.report_id = hashId(8000);
  }
  const isAttempt = source.source_relation.endsWith('_attempts');
  const evidence: TaskTransitionEvidence = {
    source,
    capture_started_at: at(0),
    source_fingerprint: sourceFixtureFingerprint(source),
    basis_event_id: assessment === 'fault' ? null : hashId(2000),
    assessment,
    fault: {
      origin: 'source',
      source_event_id: 10,
      platform_event_id: null,
      status: 'failed',
      reason_code: 'PROCESSING_FAILED',
      attempt: 1,
      occurred_at: at(10, 10),
    },
    historical: false,
    result: assessment.startsWith('success')
      ? {
          status: assessment === 'success_verified' ? 'verified' : 'unverified',
          reason: assessment === 'success_verified' ? 'VERIFIED' : 'MISSING_REFERENCE',
          artifact_kind: source.source_relation.startsWith('backtest')
            ? 'backtest_report'
            : 'observation',
          artifact_id: assessment === 'success_verified' ? hashId(8000) : null,
          // Synthetic DTO pairing only, not verification of a real stored artifact.
          run_source_event_id: assessment === 'success_verified' ? id - Number(isAttempt) : null,
          attempt_source_event_id:
            assessment === 'success_verified' ? id - Number(!isAttempt) : null,
          verification: 'hash_and_captured_identity',
        }
      : null,
  };
  const base = incident();
  return bindingIdentity({
    ...base,
    version: assessment === 'fault' ? 1 : 2,
    event_id: hashId(3000 + id),
    state: taskTransitionState(assessment),
    binding: {
      ...base.binding,
      source_key: source.source_relation.startsWith('backtest') ? 'backtest' : 'market_research',
    },
    snapshot: { contract: 'platform-task-transition/v1', task_transition: evidence },
    source_occurred_at: taskSourceOccurredAt(source),
    detected_at: at(30, id),
    recorded_at: at(30, id),
  });
}
export function taskTransitionTimeline(
  assessments: TaskTransitionAssessment[] = [
    'fault',
    'continuing',
    'success_unverified',
    'success_verified',
  ],
): TimelinePage {
  const first = bindingIdentity(incident()),
    chronological: TimelineEntry[] = [
      { sequence: 3, event_type: 'observed', previous_event_id: null, record: first },
    ];
  for (const [index, assessment] of assessments.entries()) {
    const previous = chronological.at(-1)!,
      version = previous.record.version + 1;
    const row = taskTransition(
      assessment,
      10 + index * 10,
      index % 2 ? 'research_attempts' : 'research_runs',
    );
    row.version = version;
    row.first_detected_at = first.first_detected_at;
    row.snapshot.task_transition!.basis_event_id = previous.record.event_id;
    chronological.push({
      sequence: version * 3,
      event_type: 'observed',
      previous_event_id: previous.record.event_id,
      record: row,
    });
    if (index === 0) {
      const ack = structuredClone(row);
      ack.version++;
      ack.event_id = hashId(9999);
      ack.recorded_at = at(30, 11);
      ack.acknowledgement = {
        event_id: ack.event_id,
        request_id: REQUEST_ID,
        acknowledged_event_id: row.event_id,
        acknowledged_at: ack.recorded_at,
      };
      chronological.push({
        sequence: ack.version * 3,
        event_type: 'acknowledged',
        previous_event_id: row.event_id,
        record: ack,
      });
    }
  }
  const items = chronological.reverse(),
    outer = items[0].record;
  return {
    scope: 'fixture',
    incident_id: outer.incident_id,
    head_event_id: outer.event_id,
    checked_at: CHECKED,
    watermark: 1000,
    total_events: items.length,
    items,
    next_cursor: null,
  };
}
