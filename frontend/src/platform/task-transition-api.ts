import type { AlertScope } from './alerts-api';

export const TASK_SOURCE_REASONS = [
  'WINDOW_EXPIRED',
  'ATTEMPTS_EXHAUSTED',
  'LEASE_EXPIRED',
  'SOURCE_TEMPORARILY_UNAVAILABLE',
  'SOURCE_NOT_VERIFIED',
  'INPUT_NOT_READY',
  'INVALID_FROZEN_INPUT',
  'RESEARCH_DISABLED',
  'INSTANCE_REVISION_CHANGED',
  'FROZEN_ENVIRONMENT_UNAVAILABLE',
  'COMPUTE_TIME_LIMIT',
  'PROCESSING_FAILED',
  'TASK_FAILURE_UNKNOWN',
  'INSUFFICIENT_SAMPLES',
  'OBSERVATION_ALREADY_EFFECTIVE',
  'USER_CANCELLED',
  'TASK_REASON_UNRECOGNIZED',
] as const;
export type TaskSourceReason = (typeof TASK_SOURCE_REASONS)[number];
export type TaskSourceStatus =
  | 'queued'
  | 'running'
  | 'retry_wait'
  | 'succeeded'
  | 'failed'
  | 'missed'
  | 'blocked'
  | 'cancelled'
  | 'expired'
  | 'unknown';
export type ResearchSourceIdentity = {
  job_type: 'market_research' | 'registered_strategy_observation/v1';
  instrument_id: string;
  data_mode: 'real' | 'fixture' | 'unknown';
  kind: 'formal' | 'initialization' | 'backfill' | 'revision' | 'unknown';
  decision_date: string;
  window_start: string;
  window_end: string;
  release_id: string | null;
  instance_revision: number | null;
};
export type BacktestSourceIdentity = {
  release_id: string;
  dataset_id: string;
  instrument_id: string;
  data_mode: 'real' | 'fixture' | 'unknown';
};
type RunSourceState = {
  id: string;
  status: TaskSourceStatus;
  reason_code: TaskSourceReason | null;
  attempt: number;
  created_at: string;
  updated_at: string;
  next_attempt_at: string | null;
  lease_until: string | null;
};
export type ResearchSourceState = RunSourceState &
  ResearchSourceIdentity & {
    observation_id: string | null;
    snapshot_id: string | null;
  };
export type BacktestSourceState = RunSourceState &
  BacktestSourceIdentity & { report_id: string | null };
export type AttemptSourceState = {
  run_id: string;
  number: number;
  status: TaskSourceStatus;
  reason_code: TaskSourceReason | null;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
};
export type TaskSourceEvent = {
  id: number;
  contract: 'platform-task-source/v1';
  run_id: string;
  captured_at: string;
  operation: 'insert' | 'update';
} & (
  | {
      source_relation: 'research_runs';
      before: ResearchSourceState | null;
      after: ResearchSourceState;
      context: null;
    }
  | {
      source_relation: 'backtest_runs';
      before: BacktestSourceState | null;
      after: BacktestSourceState;
      context: null;
    }
  | {
      source_relation: 'research_attempts';
      before: AttemptSourceState | null;
      after: AttemptSourceState;
      context: ResearchSourceIdentity;
    }
  | {
      source_relation: 'backtest_attempts';
      before: AttemptSourceState | null;
      after: AttemptSourceState;
      context: BacktestSourceIdentity;
    }
);
export type TaskTransitionAssessment =
  | 'fault'
  | 'continuing'
  | 'cancelled'
  | 'success_verified'
  | 'success_unverified'
  | 'source_unverified';
export type TaskFaultReference = {
  origin: 'source' | 'sample';
  source_event_id: number | null;
  platform_event_id: string | null;
  status: 'failed' | 'missed' | 'blocked' | 'expired' | 'retry_wait';
  reason_code: TaskSourceReason | null;
  attempt: number;
  occurred_at: string;
};
export type TaskResultProof = {
  status: 'verified' | 'unverified';
  reason:
    | 'VERIFIED'
    | 'MISSING_REFERENCE'
    | 'IDENTITY_MISMATCH'
    | 'HASH_MISMATCH'
    | 'INCOMPLETE_RESULT'
    | 'REUSED_RESULT'
    | 'ATTEMPT_UNCONFIRMED'
    | 'SOURCE_UNRECOGNIZED';
  artifact_kind: 'observation' | 'strategy_observation' | 'backtest_report';
  artifact_id: string | null;
  run_source_event_id: number | null;
  attempt_source_event_id: number | null;
  verification: 'hash_and_captured_identity';
};
export type TaskTransitionEvidence = {
  source: TaskSourceEvent;
  capture_started_at: string;
  source_fingerprint: string;
  basis_event_id: string | null;
  assessment: TaskTransitionAssessment;
  fault: TaskFaultReference;
  historical: boolean;
  result: TaskResultProof | null;
};
export type TaskTransitionSnapshot = {
  contract: 'platform-task-transition/v1';
  task_transition: TaskTransitionEvidence;
  task?: never;
  scan?: never;
  monitor?: never;
  valuation?: never;
  corporate?: never;
  comparison?: never;
};
export const transitionAssessmentText = (e: TaskTransitionEvidence) =>
  ({
    fault: '当时需处理',
    continuing: '后续任务仍待核对，未证明恢复',
    cancelled: '当时已取消；此前失败仍保留',
    success_verified: '该次成果已核对，不代表当前健康',
    success_unverified: '执行已返回，成果未通过核验',
    source_unverified: '尚未证明原故障后的状态',
  })[e.assessment];

const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: Record<string, unknown>, keys: readonly string[]) =>
  Object.keys(v).length === keys.length && keys.every((key) => Object.hasOwn(v, key));
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const positive = (v: unknown): v is number => count(v) && v > 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(v);
const instrument = (v: unknown): v is string =>
  typeof v === 'string' && v.length <= 64 && /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(v);
const reason = (v: unknown) => v === null || TASK_SOURCE_REASONS.includes(v as TaskSourceReason);
const statuses = [
  'queued',
  'running',
  'retry_wait',
  'succeeded',
  'failed',
  'missed',
  'blocked',
  'cancelled',
  'expired',
  'unknown',
];
const faultStatuses = ['failed', 'missed', 'blocked', 'expired', 'retry_wait'];
const nullable = (v: unknown, check: (value: unknown) => boolean) => v === null || check(v);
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
export const sameTaskSourceClock = (a: string, b: string) => micros(a) === micros(b);
const researchKeys = [
  'job_type',
  'instrument_id',
  'data_mode',
  'kind',
  'decision_date',
  'window_start',
  'window_end',
  'release_id',
  'instance_revision',
];
const backtestKeys = ['release_id', 'dataset_id', 'instrument_id', 'data_mode'];
const runKeys = [
  'id',
  'status',
  'reason_code',
  'attempt',
  'created_at',
  'updated_at',
  'next_attempt_at',
  'lease_until',
];
function identity(v: Record<string, unknown>, research: boolean) {
  if (!instrument(v.instrument_id) || !['real', 'fixture', 'unknown'].includes(String(v.data_mode)))
    return false;
  if (!research) return uuid(v.release_id) && hash(v.dataset_id);
  return (
    ['market_research', 'registered_strategy_observation/v1'].includes(String(v.job_type)) &&
    ['formal', 'initialization', 'backfill', 'revision', 'unknown'].includes(String(v.kind)) &&
    typeof v.decision_date === 'string' &&
    /^\d{4}-\d\d-\d\d$/.test(v.decision_date) &&
    utc(`${v.decision_date}T00:00:00Z`) &&
    utc(v.window_start) &&
    utc(v.window_end) &&
    micros(v.window_start) <= micros(v.window_end) &&
    nullable(v.release_id, uuid) &&
    nullable(v.instance_revision, positive) &&
    (v.job_type !== 'market_research' || (v.release_id === null && v.instance_revision === null))
  );
}
function ownRow(v: unknown, relation: TaskSourceEvent['source_relation']): boolean {
  if (!object(v) || !statuses.includes(String(v.status)) || !reason(v.reason_code)) return false;
  if (relation.endsWith('attempts'))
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
      utc(v.queued_at) &&
      nullable(v.started_at, utc) &&
      nullable(v.finished_at, utc) &&
      (v.started_at === null || micros(v.started_at as string) >= micros(v.queued_at)) &&
      (v.finished_at === null ||
        micros(v.finished_at as string) >= micros((v.started_at ?? v.queued_at) as string))
    );
  const research = relation === 'research_runs';
  return (
    exact(v, [
      ...runKeys,
      ...(research
        ? [...researchKeys, 'observation_id', 'snapshot_id']
        : [...backtestKeys, 'report_id']),
    ]) &&
    uuid(v.id) &&
    count(v.attempt) &&
    utc(v.created_at) &&
    utc(v.updated_at) &&
    micros(v.created_at) <= micros(v.updated_at) &&
    nullable(v.next_attempt_at, utc) &&
    nullable(v.lease_until, utc) &&
    identity(v, research) &&
    (research
      ? nullable(v.observation_id, hash) && nullable(v.snapshot_id, hash)
      : nullable(v.report_id, hash))
  );
}
export function taskSourceIdentity(source: TaskSourceEvent) {
  return source.context ?? (source.after as ResearchSourceState | BacktestSourceState);
}
export function sameCapturedTaskIdentity(a: TaskSourceEvent, b: TaskSourceEvent) {
  const first = taskSourceIdentity(a),
    second = taskSourceIdentity(b);
  if ('job_type' in first !== 'job_type' in second) return false;
  return ('job_type' in first ? researchKeys : backtestKeys).every((key) => {
    const x = (first as unknown as Record<string, unknown>)[key];
    const y = (second as unknown as Record<string, unknown>)[key];
    return ['window_start', 'window_end'].includes(key)
      ? utc(x) && utc(y) && sameTaskSourceClock(x, y)
      : x === y;
  });
}
export function taskSourceOccurredAt(source: TaskSourceEvent) {
  const row = source.after;
  return 'updated_at' in row
    ? row.updated_at
    : (row.finished_at ?? row.started_at ?? row.queued_at);
}
export function validTaskSourceEvent(v: unknown): v is TaskSourceEvent {
  if (
    !object(v) ||
    !exact(v, [
      'id',
      'contract',
      'source_relation',
      'run_id',
      'captured_at',
      'operation',
      'before',
      'after',
      'context',
    ]) ||
    !positive(v.id) ||
    v.contract !== 'platform-task-source/v1' ||
    !uuid(v.run_id) ||
    !utc(v.captured_at) ||
    !['insert', 'update'].includes(String(v.operation)) ||
    (v.before === null) !== (v.operation === 'insert') ||
    !['research_runs', 'research_attempts', 'backtest_runs', 'backtest_attempts'].includes(
      String(v.source_relation),
    )
  )
    return false;
  const relation = v.source_relation as TaskSourceEvent['source_relation'];
  if (!ownRow(v.after, relation) || (v.before !== null && !ownRow(v.before, relation)))
    return false;
  const after = v.after as Record<string, unknown>,
    before = v.before as Record<string, unknown> | null;
  if ([after, before].some((row) => row && (row.run_id ?? row.id) !== v.run_id)) return false;
  if (before && Object.keys(after).every((key) => after[key] === before[key])) return false;
  if (relation.endsWith('runs')) return v.context === null;
  return (
    (!before || before.number === after.number) &&
    object(v.context) &&
    exact(v.context, relation === 'research_attempts' ? researchKeys : backtestKeys) &&
    identity(v.context, relation === 'research_attempts')
  );
}
export const taskTransitionState = (assessment: TaskTransitionAssessment) =>
  (
    ({
      fault: 'open',
      continuing: 'waiting',
      cancelled: 'closed',
      success_verified: 'recovered',
      success_unverified: 'unverified',
      source_unverified: 'unverified',
    }) as const
  )[assessment];

export function validTaskTransitionRow(v: Record<string, unknown>, scope: AlertScope): boolean {
  const s = v.snapshot,
    b = v.binding;
  if (
    !object(s) ||
    !object(b) ||
    !exact(s, ['contract', 'task_transition']) ||
    s.contract !== 'platform-task-transition/v1' ||
    !object(s.task_transition)
  )
    return false;
  const e = s.task_transition;
  if (
    !exact(e, [
      'source',
      'capture_started_at',
      'source_fingerprint',
      'basis_event_id',
      'assessment',
      'fault',
      'historical',
      'result',
    ]) ||
    !validTaskSourceEvent(e.source) ||
    !utc(e.capture_started_at) ||
    !hash(e.source_fingerprint) ||
    !nullable(e.basis_event_id, hash) ||
    e.basis_event_id === v.event_id ||
    ![
      'fault',
      'continuing',
      'cancelled',
      'success_verified',
      'success_unverified',
      'source_unverified',
    ].includes(String(e.assessment)) ||
    typeof e.historical !== 'boolean' ||
    e.historical !== v.history_terminal ||
    !object(e.fault)
  )
    return false;
  const source = e.source,
    f = e.fault,
    subject = taskSourceIdentity(source);
  if (
    source.before &&
    source.context === null &&
    !sameCapturedTaskIdentity(source, {
      ...source,
      after: source.before,
    } as TaskSourceEvent)
  )
    return false;
  const kind =
    'job_type' in subject
      ? subject.job_type === 'market_research'
        ? 'market_research'
        : 'registered_observation'
      : 'backtest';
  if (
    subject.data_mode !== scope ||
    ('kind' in subject && subject.kind === 'unknown') ||
    subject.instrument_id.startsWith('TEST:') !== (scope === 'fixture') ||
    b.source_type !== 'task' ||
    b.source_scope !== scope ||
    b.source_key !== kind ||
    b.instrument_id !== subject.instrument_id ||
    v.state !== taskTransitionState(e.assessment as TaskTransitionAssessment) ||
    !utc(v.source_occurred_at) ||
    !sameTaskSourceClock(v.source_occurred_at, taskSourceOccurredAt(source)) ||
    micros(e.capture_started_at) > micros(source.captured_at) ||
    micros(source.captured_at) > micros(v.detected_at as string) ||
    (v.version === 1 && e.basis_event_id !== null)
  )
    return false;
  if (
    !exact(f, [
      'origin',
      'source_event_id',
      'platform_event_id',
      'status',
      'reason_code',
      'attempt',
      'occurred_at',
    ]) ||
    !['source', 'sample'].includes(String(f.origin)) ||
    !nullable(f.source_event_id, positive) ||
    !nullable(f.platform_event_id, hash) ||
    (f.origin === 'source') !== (f.source_event_id !== null) ||
    (f.origin === 'sample') !== (f.platform_event_id !== null) ||
    (f.source_event_id !== null && (f.source_event_id as number) > source.id) ||
    f.platform_event_id === v.event_id ||
    !faultStatuses.includes(String(f.status)) ||
    !reason(f.reason_code) ||
    !count(f.attempt) ||
    !utc(f.occurred_at) ||
    micros(f.occurred_at) > micros(v.detected_at as string) ||
    (f.status === 'missed' && !e.historical)
  )
    return false;
  if (
    f.source_event_id === source.id &&
    (f.status !== source.after.status ||
      f.reason_code !== source.after.reason_code ||
      !sameTaskSourceClock(f.occurred_at as string, taskSourceOccurredAt(source)) ||
      f.attempt !== ('number' in source.after ? source.after.number : source.after.attempt))
  )
    return false;
  if (
    v.version === 1 &&
    (!['fault', 'source_unverified'].includes(String(e.assessment)) ||
      f.origin !== 'source' ||
      f.source_event_id !== source.id)
  )
    return false;
  const success = ['success_verified', 'success_unverified'].includes(String(e.assessment));
  if (
    (e.assessment === 'fault' &&
      (source.after.reason_code === 'TASK_REASON_UNRECOGNIZED' ||
        (source.after.status === 'retry_wait' && source.after.reason_code === null))) ||
    (e.assessment === 'success_verified' &&
      [
        'INSUFFICIENT_SAMPLES',
        'OBSERVATION_ALREADY_EFFECTIVE',
        'TASK_REASON_UNRECOGNIZED',
      ].includes(source.after.reason_code ?? ''))
  )
    return false;
  if (
    (e.result !== null) !== success ||
    (e.assessment === 'fault' && !faultStatuses.includes(source.after.status)) ||
    (e.assessment === 'continuing' &&
      !['queued', 'running', 'retry_wait'].includes(source.after.status)) ||
    (e.assessment === 'cancelled' && source.after.status !== 'cancelled') ||
    (success && source.after.status !== 'succeeded')
  )
    return false;
  if (!success) return true;
  const r = e.result;
  return (
    object(r) &&
    exact(r, [
      'status',
      'reason',
      'artifact_kind',
      'artifact_id',
      'run_source_event_id',
      'attempt_source_event_id',
      'verification',
    ]) &&
    ['verified', 'unverified'].includes(String(r.status)) &&
    [
      'VERIFIED',
      'MISSING_REFERENCE',
      'IDENTITY_MISMATCH',
      'HASH_MISMATCH',
      'INCOMPLETE_RESULT',
      'REUSED_RESULT',
      'ATTEMPT_UNCONFIRMED',
      'SOURCE_UNRECOGNIZED',
    ].includes(String(r.reason)) &&
    (r.status === 'verified') === (r.reason === 'VERIFIED') &&
    (r.status === 'verified') === (e.assessment === 'success_verified') &&
    r.artifact_kind ===
      (
        {
          market_research: 'observation',
          registered_observation: 'strategy_observation',
          backtest: 'backtest_report',
        } as const
      )[kind] &&
    nullable(r.artifact_id, hash) &&
    nullable(r.run_source_event_id, positive) &&
    nullable(r.attempt_source_event_id, positive) &&
    r.verification === 'hash_and_captured_identity' &&
    ['run_source_event_id', 'attempt_source_event_id'].every(
      (key) => r[key] === null || (r[key] as number) <= source.id,
    ) &&
    (r.status !== 'verified' ||
      [r.artifact_id, r.run_source_event_id, r.attempt_source_event_id].every(
        (value) => value !== null,
      ))
  );
}
