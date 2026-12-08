import type { AlertScope } from './alerts-api';
import { TASK_SOURCE_REASONS, type TaskSourceReason } from './task-transition-api';

export const CONFIRMATION_REASONS = [
  ...TASK_SOURCE_REASONS,
  'OPEN_EVIDENCE_MISSING',
  'CORPORATE_EVIDENCE_WAIT',
] as const;
export type ConfirmationReason =
  | TaskSourceReason
  | 'OPEN_EVIDENCE_MISSING'
  | 'CORPORATE_EVIDENCE_WAIT';
export type ConfirmationAssessment =
  | 'waiting'
  | 'fault'
  | 'continuing'
  | 'success_verified'
  | 'success_unverified'
  | 'source_unverified';
export type ConfirmationIdentity = {
  account_id: string;
  account_role: 'strategy' | 'benchmark';
  instrument_id: string;
  data_mode: 'fixture';
  currency: string;
  order_id: string;
  due_at: string;
  binding_fingerprint: string;
};
export type ConfirmationRun = {
  id: string;
  status:
    | 'waiting'
    | 'queued'
    | 'running'
    | 'retry_wait'
    | 'waiting_evidence'
    | 'succeeded'
    | 'failed'
    | 'unknown';
  reason_code: ConfirmationReason | null;
  attempt: number;
  created_at: string;
  updated_at: string;
  next_attempt_at: string | null;
  lease_until: string | null;
};
export type ConfirmationAttempt = {
  run_id: string;
  number: number;
  status:
    | 'queued'
    | 'running'
    | 'waiting_evidence'
    | 'succeeded'
    | 'failed'
    | 'expired'
    | 'unknown';
  reason_code: ConfirmationReason | null;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
};
export type ConfirmationProjection = {
  contract: 'platform-confirmation-projection/v1';
  id: number;
  run_id: string;
  captured_at: string;
  operation: 'insert' | 'update';
  identity: ConfirmationIdentity;
} & (
  | { source_relation: 'confirmation_runs'; before: ConfirmationRun | null; after: ConfirmationRun }
  | {
      source_relation: 'confirmation_attempts';
      before: ConfirmationAttempt | null;
      after: ConfirmationAttempt;
    }
);
export type ConfirmationFault = {
  origin: 'source' | 'sample';
  source_event_id: number | null;
  platform_event_id: string | null;
  status: 'failed' | 'expired' | 'retry_wait' | 'sampled_notice';
  reason_code: ConfirmationReason | null;
  attempt: number | null;
  occurred_at: string;
};
export type ConfirmationResult = {
  status: 'verified' | 'unverified';
  reason:
    | 'VERIFIED'
    | 'MISSING_REFERENCE'
    | 'IDENTITY_MISMATCH'
    | 'HASH_MISMATCH'
    | 'INCOMPLETE_RESULT'
    | 'ATTEMPT_UNCONFIRMED'
    | 'SOURCE_UNRECOGNIZED'
    | 'PREFIX_UNAVAILABLE';
  outcome: 'new_confirmation' | 'existing_terminal' | null;
  run_source_event_id: number | null;
  attempt_source_event_id: number | null;
  command_key: string | null;
  response_revision: number | null;
  response_state_hash: string | null;
  prefix_fingerprint: string | null;
  confirmation_reference: string | null;
  verification: 'immutable_command_and_replayed_prefix';
};
export type ConfirmationEvidence = {
  source_projection: ConfirmationProjection;
  capture_started_at: string;
  // Opaque commitments to private backend material, not hashes of this public projection.
  source_fingerprint: string;
  basis_event_id: string | null;
  assessment: ConfirmationAssessment;
  fault: ConfirmationFault | null;
  historical: boolean;
  result: ConfirmationResult | null;
};
export type ConfirmationTransitionSnapshot = {
  contract: 'platform-confirmation-transition/v1';
  confirmation_transition: ConfirmationEvidence;
  task?: never;
  scan?: never;
  monitor?: never;
  valuation?: never;
  corporate?: never;
  comparison?: never;
  task_transition?: never;
};

const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: Record<string, unknown>, keys: readonly string[]) =>
  Object.keys(v).length === keys.length && keys.every((k) => Object.hasOwn(v, k));
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const positive = (v: unknown): v is number => count(v) && v > 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(v);
const nullable = (v: unknown, check: (v: unknown) => boolean) => v === null || check(v);
const reason = (v: unknown) => v === null || CONFIRMATION_REASONS.includes(v as ConfirmationReason);
function utc(v: unknown): v is string {
  return (
    typeof v === 'string' &&
    /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(v) &&
    !v.startsWith('0000') &&
    Number.isFinite(Date.parse(v)) &&
    new Date(`${v.slice(0, 19)}Z`).toISOString().slice(0, 19) === v.slice(0, 19)
  );
}
const micros = (v: string) =>
  BigInt(Date.parse(v)) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
export const sameConfirmationClock = (a: string, b: string) => micros(a) === micros(b);
const identityKeys = [
  'account_id',
  'account_role',
  'instrument_id',
  'data_mode',
  'currency',
  'order_id',
  'due_at',
  'binding_fingerprint',
];
export function sameConfirmationIdentity(a: ConfirmationIdentity, b: ConfirmationIdentity) {
  return identityKeys.every((k) =>
    k === 'due_at'
      ? sameConfirmationClock(a.due_at, b.due_at)
      : a[k as keyof ConfirmationIdentity] === b[k as keyof ConfirmationIdentity],
  );
}
function validIdentity(v: unknown): v is ConfirmationIdentity {
  return (
    object(v) &&
    exact(v, identityKeys) &&
    uuid(v.account_id) &&
    ['strategy', 'benchmark'].includes(String(v.account_role)) &&
    typeof v.instrument_id === 'string' &&
    v.instrument_id.length <= 64 &&
    /^TEST:[A-Za-z0-9._-]{1,47}$/.test(v.instrument_id) &&
    v.data_mode === 'fixture' &&
    typeof v.currency === 'string' &&
    /^[A-Z]{3,8}$/.test(v.currency) &&
    hash(v.order_id) &&
    utc(v.due_at) &&
    hash(v.binding_fingerprint)
  );
}
function ownRow(v: unknown, attempt: boolean): boolean {
  if (!object(v) || !reason(v.reason_code)) return false;
  if (attempt)
    return (
      exact(v, [
        'run_id',
        'number',
        'status',
        'reason_code',
        'queued_at',
        'started_at',
        'finished_at',
      ]) &&
      uuid(v.run_id) &&
      positive(v.number) &&
      [
        'queued',
        'running',
        'waiting_evidence',
        'succeeded',
        'failed',
        'expired',
        'unknown',
      ].includes(String(v.status)) &&
      utc(v.queued_at) &&
      nullable(v.started_at, utc) &&
      nullable(v.finished_at, utc) &&
      (v.started_at === null || micros(v.started_at as string) >= micros(v.queued_at)) &&
      (v.finished_at === null ||
        micros(v.finished_at as string) >= micros((v.started_at ?? v.queued_at) as string))
    );
  return (
    exact(v, [
      'id',
      'status',
      'reason_code',
      'attempt',
      'created_at',
      'updated_at',
      'next_attempt_at',
      'lease_until',
    ]) &&
    uuid(v.id) &&
    count(v.attempt) &&
    [
      'waiting',
      'queued',
      'running',
      'retry_wait',
      'waiting_evidence',
      'succeeded',
      'failed',
      'unknown',
    ].includes(String(v.status)) &&
    utc(v.created_at) &&
    utc(v.updated_at) &&
    micros(v.created_at) <= micros(v.updated_at) &&
    nullable(v.next_attempt_at, utc) &&
    nullable(v.lease_until, utc)
  );
}
export function confirmationOccurredAt(source: ConfirmationProjection) {
  const row = source.after;
  return 'updated_at' in row
    ? row.updated_at
    : (row.finished_at ?? row.started_at ?? row.queued_at);
}
export function validConfirmationProjection(v: unknown): v is ConfirmationProjection {
  if (
    !object(v) ||
    !exact(v, [
      'contract',
      'id',
      'source_relation',
      'run_id',
      'captured_at',
      'operation',
      'identity',
      'before',
      'after',
    ]) ||
    v.contract !== 'platform-confirmation-projection/v1' ||
    !positive(v.id) ||
    !uuid(v.run_id) ||
    !utc(v.captured_at) ||
    !['insert', 'update'].includes(String(v.operation)) ||
    (v.operation === 'insert') !== (v.before === null) ||
    !validIdentity(v.identity) ||
    !['confirmation_runs', 'confirmation_attempts'].includes(String(v.source_relation))
  )
    return false;
  const attempt = v.source_relation === 'confirmation_attempts';
  if (!ownRow(v.after, attempt) || (v.before !== null && !ownRow(v.before, attempt))) return false;
  const after = v.after as Record<string, unknown>,
    before = v.before as Record<string, unknown> | null,
    identity = v.identity;
  if (
    [before, after].some(
      (row) =>
        row &&
        ((row.run_id ?? row.id) !== v.run_id ||
          (attempt
            ? micros(row.queued_at as string) < micros(identity.due_at)
            : micros(row.created_at as string) > micros(identity.due_at))),
    )
  )
    return false;
  if (attempt && before && before.number !== after.number) return false;
  return micros(confirmationOccurredAt(v as ConfirmationProjection)) <= micros(v.captured_at);
}
export const confirmationTransitionState = (
  e: Pick<ConfirmationEvidence, 'assessment' | 'fault'>,
) =>
  (
    ({
      waiting: 'waiting',
      fault: 'open',
      continuing: 'waiting',
      success_verified: e.fault === null ? 'closed' : 'recovered',
      success_unverified: 'unverified',
      source_unverified: 'unverified',
    }) as const
  )[e.assessment];
export const confirmationAssessmentText = (e: ConfirmationEvidence) =>
  ({
    waiting: '等待原订单依据，未记为故障',
    fault: '当时确认需处理',
    continuing: '后续仍在处理，此前故障保留',
    success_verified: e.fault === null ? '该次确认结果已核对' : '原故障后的确认结果已核对',
    success_unverified: '执行已返回，确认结果未通过核验',
    source_unverified: '来源状态尚未核验',
  })[e.assessment];

function validFault(v: unknown, source: ConfirmationProjection, row: Record<string, unknown>) {
  if (v === null) return true;
  if (
    !object(v) ||
    !exact(v, [
      'origin',
      'source_event_id',
      'platform_event_id',
      'status',
      'reason_code',
      'attempt',
      'occurred_at',
    ]) ||
    !['source', 'sample'].includes(String(v.origin)) ||
    !nullable(v.source_event_id, positive) ||
    !nullable(v.platform_event_id, hash) ||
    (v.origin === 'source') !== (v.source_event_id !== null) ||
    (v.origin === 'sample') !== (v.platform_event_id !== null) ||
    (v.origin === 'sample') !== (v.status === 'sampled_notice') ||
    !['failed', 'expired', 'retry_wait', 'sampled_notice'].includes(String(v.status)) ||
    !reason(v.reason_code) ||
    !nullable(v.attempt, count) ||
    (v.origin === 'source' && v.attempt === null) ||
    !utc(v.occurred_at) ||
    micros(v.occurred_at) > micros(row.detected_at as string) ||
    v.platform_event_id === row.event_id ||
    (v.source_event_id !== null && (v.source_event_id as number) > source.id)
  )
    return false;
  return (
    v.source_event_id !== source.id ||
    (v.status === source.after.status &&
      v.reason_code === source.after.reason_code &&
      sameConfirmationClock(v.occurred_at, confirmationOccurredAt(source)) &&
      v.attempt === ('number' in source.after ? source.after.number : source.after.attempt))
  );
}
function validResult(
  v: unknown,
  source: ConfirmationProjection,
  assessment: ConfirmationAssessment,
) {
  if (
    !object(v) ||
    !exact(v, [
      'status',
      'reason',
      'outcome',
      'run_source_event_id',
      'attempt_source_event_id',
      'command_key',
      'response_revision',
      'response_state_hash',
      'prefix_fingerprint',
      'confirmation_reference',
      'verification',
    ]) ||
    !['verified', 'unverified'].includes(String(v.status)) ||
    ![
      'VERIFIED',
      'MISSING_REFERENCE',
      'IDENTITY_MISMATCH',
      'HASH_MISMATCH',
      'INCOMPLETE_RESULT',
      'ATTEMPT_UNCONFIRMED',
      'SOURCE_UNRECOGNIZED',
      'PREFIX_UNAVAILABLE',
    ].includes(String(v.reason)) ||
    (v.status === 'verified') !== (v.reason === 'VERIFIED') ||
    (v.status === 'verified') !== (assessment === 'success_verified') ||
    !nullable(v.outcome, (x) => ['new_confirmation', 'existing_terminal'].includes(String(x))) ||
    !nullable(v.run_source_event_id, positive) ||
    !nullable(v.attempt_source_event_id, positive) ||
    !nullable(
      v.command_key,
      (x) =>
        typeof x === 'string' &&
        x.length <= 128 &&
        /^confirm:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}:[1-9][0-9]{0,15}$/.test(x) &&
        x.startsWith(`confirm:${source.run_id}:`),
    ) ||
    !nullable(v.response_revision, count) ||
    !nullable(v.response_state_hash, hash) ||
    !nullable(v.prefix_fingerprint, hash) ||
    !nullable(v.confirmation_reference, hash) ||
    v.verification !== 'immutable_command_and_replayed_prefix' ||
    ['run_source_event_id', 'attempt_source_event_id'].some(
      (k) => v[k] !== null && (v[k] as number) > source.id,
    )
  )
    return false;
  const anchors = [
    v.outcome,
    v.command_key,
    v.response_revision,
    v.response_state_hash,
    v.prefix_fingerprint,
  ];
  return v.status === 'verified'
    ? [...anchors, v.run_source_event_id, v.attempt_source_event_id].every((x) => x !== null) &&
        (v.outcome === 'new_confirmation') === (v.confirmation_reference !== null) &&
        source.after.reason_code === null &&
        v.command_key ===
          `confirm:${source.run_id}:${'attempt' in source.after ? source.after.attempt : source.after.number}` &&
        [v.run_source_event_id, v.attempt_source_event_id].includes(source.id)
    : [...anchors, v.confirmation_reference].every((x) => x === null);
}
export function validConfirmationTransitionRow(
  v: Record<string, unknown>,
  scope: AlertScope,
): boolean {
  const s = v.snapshot,
    b = v.binding;
  if (
    !object(s) ||
    !object(b) ||
    !exact(s, ['contract', 'confirmation_transition']) ||
    s.contract !== 'platform-confirmation-transition/v1' ||
    !object(s.confirmation_transition)
  )
    return false;
  const e = s.confirmation_transition;
  if (
    !exact(e, [
      'source_projection',
      'capture_started_at',
      'source_fingerprint',
      'basis_event_id',
      'assessment',
      'fault',
      'historical',
      'result',
    ]) ||
    !validConfirmationProjection(e.source_projection) ||
    !utc(e.capture_started_at) ||
    !hash(e.source_fingerprint) ||
    !nullable(e.basis_event_id, hash) ||
    e.basis_event_id === v.event_id ||
    ![
      'waiting',
      'fault',
      'continuing',
      'success_verified',
      'success_unverified',
      'source_unverified',
    ].includes(String(e.assessment)) ||
    typeof e.historical !== 'boolean' ||
    e.historical !== v.history_terminal
  )
    return false;
  const source = e.source_projection,
    assessment = e.assessment as ConfirmationAssessment;
  if (
    scope !== 'fixture' ||
    b.source_scope !== scope ||
    b.source_type !== 'task' ||
    b.source_key !== 'order_confirmation' ||
    b.instrument_id !== source.identity.instrument_id ||
    v.state !== confirmationTransitionState(e as ConfirmationEvidence) ||
    !utc(v.source_occurred_at) ||
    !sameConfirmationClock(v.source_occurred_at, confirmationOccurredAt(source)) ||
    micros(e.capture_started_at) > micros(source.captured_at) ||
    micros(source.captured_at) > micros(v.detected_at as string) ||
    !validFault(e.fault, source, v) ||
    (v.version === 1 &&
      (e.basis_event_id !== null ||
        !['waiting', 'fault', 'source_unverified'].includes(assessment) ||
        (e.fault !== null &&
          ((e.fault as ConfirmationFault).origin !== 'source' ||
            (e.fault as ConfirmationFault).source_event_id !== source.id))))
  )
    return false;
  const success = assessment.startsWith('success_');
  if (
    (e.result !== null) !== success ||
    (assessment === 'fault' &&
      (e.fault === null ||
        !['failed', 'expired', 'retry_wait'].includes(source.after.status) ||
        source.after.reason_code === 'TASK_REASON_UNRECOGNIZED' ||
        (source.after.status === 'retry_wait' && source.after.reason_code === null))) ||
    (['waiting', 'continuing'].includes(assessment) &&
      (!['waiting', 'queued', 'running', 'waiting_evidence', 'retry_wait'].includes(
        source.after.status,
      ) ||
        (assessment === 'waiting') !== (e.fault === null))) ||
    (success && source.after.status !== 'succeeded')
  )
    return false;
  return !success || validResult(e.result, source, assessment);
}
