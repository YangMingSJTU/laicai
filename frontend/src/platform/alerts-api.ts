import { apiFetch } from './api-fetch';
export type AlertScope = 'real' | 'fixture';
export type AlertFilter = 'active' | 'all';
export const ALERT_COVERAGE = [
  'market_research',
  'registered_observation',
  'backtest',
  'order_confirmation',
  'corporate_action',
  'account_valuation',
  'account_comparison',
  'prediction_maturity',
  'decision_window',
] as const;
export type AlertKind = (typeof ALERT_COVERAGE)[number];
export const ALERT_REASONS = [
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
  'CONFIRMATION_WAITING_EVIDENCE',
  'ACCOUNT_JOB_BLOCKED',
  'ACCOUNT_JOB_WAITING_INPUT',
  'COMPARISON_CHECK_BLOCKED',
  'COMPARISON_WAITING_INPUT',
  'PREDICTION_EVALUATION_PENDING',
  'PREDICTION_EVIDENCE_MISSING',
  'PREDICTION_EVALUATION_ANOMALOUS',
  'DECISION_WAITING_INPUT',
  'DECISION_CHECK_BLOCKED',
  'DECISION_WINDOW_MISSED',
  'DECISION_WINDOW_OVERDUE',
  'DECISION_NEXT_COVERAGE_MISSING',
] as const;
export type ComparisonHead = {
  current_revision: number;
  last_seen_revision: number;
  current_valuation_sequence: number;
  last_seen_valuation_sequence: number;
  valuation_checked_at: string | null;
};
type EvaluationReference = { evaluation_id: string; version: number; recorded_at: string };
export type SystemAlert = {
  id: string;
  kind: AlertKind;
  object_id: string;
  instrument_id: string | null;
  occurred_at: string;
  severity: 'info' | 'warning' | 'error';
  state: 'active' | 'recovered' | 'closed' | 'waiting';
  reason_code: (typeof ALERT_REASONS)[number];
  message: string;
  suggested_action: string;
  attempt: number | null;
  source_status: string;
  recovery: { occurred_at: string; attempt: number; message: string } | null;
  confirmation: null | {
    account_id: string;
    account_role: 'strategy' | 'benchmark';
    order_id: string;
    due_at: string;
    next_attempt_at: string | null;
  };
  account_job: null | {
    account_id: string;
    account_role: 'strategy' | 'benchmark';
    currency: string;
    current_revision: number;
    last_seen_revision: number;
    next_check_at: string;
  };
  comparison_job: null | {
    account_id: string;
    currency: string;
    next_check_at: string;
    strategy: ComparisonHead;
    benchmark: ComparisonHead;
  };
  prediction: null | {
    prediction_id: string;
    release_id: string;
    prediction_kind: 'formal' | 'backfill';
    matures_at: string;
    evaluation:
      | null
      | (EvaluationReference & {
          status: 'pending' | 'missing' | 'anomalous' | 'evaluated';
          evaluated_at: string;
        });
    issue: null | (EvaluationReference & { status: 'missing' | 'anomalous' });
    revision_recovery: EvaluationReference | null;
  };
  decision_window: null | {
    account_id: string;
    window_id: string;
    resume_fact_id: string;
    release_id: string;
    decision_close: string;
    window_start: string;
    window_end: string;
    opens_at: string;
    execution_closes_at: string;
    last_checked_at: string | null;
    next_check_at: string | null;
    successor_missing: boolean;
  };
};
export type AlertsPage = {
  scope: AlertScope;
  checked_at: string;
  coverage: AlertKind[];
  counts: { active: number; recovered: number; closed: number; waiting: number };
  attention: AlertAttention;
  filtered_count: number;
  items: SystemAlert[];
  next_cursor: string | null;
};
export const ATTENTION_REASONS = [
  'SOURCE_ACTIVE',
  'SOURCE_WAITING',
  'SOURCE_TERMINAL',
  'HISTORICAL_MISSED',
  'CURRENT_WINDOW_ACTIVE',
  'CURRENT_WINDOW_WAITING',
  'CURRENT_WINDOW_OVERDUE',
  'CURRENT_SUCCESSOR_GAP',
  'ACCOUNT_INACTIVE',
  'OLD_RESUME_EPOCH',
  'SUCCESSOR_REGISTERED',
  'HISTORICAL_WINDOW',
] as const;
export type AttentionWindow = {
  window_id: string;
  resume_fact_id: string;
  created_at: string;
  decision_close: string;
  window_start: string;
  window_end: string;
  status:
    | 'waiting'
    | 'waiting_input'
    | 'blocked'
    | 'submitted'
    | 'no_trade'
    | 'missed'
    | 'superseded';
  next_check_at: string | null;
};
export type DecisionAttentionEvidence = {
  account_id: string;
  account_revision: number;
  head_fact_id: string | null;
  head_state_hash: string;
  control_fact_id: string | null;
  control_processed_at: string | null;
  desired_state: 'running' | 'paused' | 'stopped';
  archived: boolean;
  current_resume_fact_id: string | null;
  original_window_id: string;
  original_resume_fact_id: string;
  frontier: AttentionWindow | null;
  successor: AttentionWindow | null;
  context_fingerprint: string;
};
export type AlertAttentionItem = {
  alert_id: string;
  state: 'active' | 'waiting' | null;
  historical_missed: boolean;
  reason_code: (typeof ATTENTION_REASONS)[number];
  evidence: DecisionAttentionEvidence | null;
};
export type AlertAttention = {
  contract: 'platform-alert-attention/v1';
  counts: { active: number; waiting: number; historical_missed: number };
  items: AlertAttentionItem[];
};
export type AlertsContinuation = {
  cursor: string;
  first: AlertsPage;
  previous: SystemAlert;
  seenIds: string[];
};
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: Record<string, unknown>, fields: string[]) =>
  Object.keys(v).length === fields.length && fields.every((field) => field in v);
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const text = (v: unknown, maximum: number): v is string =>
  typeof v === 'string' &&
  v.trim() === v &&
  v.length > 0 &&
  v.length <= maximum &&
  [...v].every((character) => character.charCodeAt(0) > 31 && character.charCodeAt(0) !== 127);
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(v);
const cursor = (v: unknown): v is string => {
  if (typeof v !== 'string' || !/^[A-Za-z0-9_-]{1,2048}$/.test(v)) return false;
  const remainder = v.length % 4;
  const tail = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'.indexOf(
    v.at(-1)!,
  );
  return (
    remainder !== 1 && (remainder !== 2 || tail % 16 === 0) && (remainder !== 3 || tail % 4 === 0)
  );
};
const instant = (v: unknown): v is string =>
  typeof v === 'string' &&
  /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(v) &&
  !v.startsWith('0000') &&
  Number.isFinite(Date.parse(v)) &&
  new Date(`${v.slice(0, 19)}Z`).toISOString().slice(0, 19) === v.slice(0, 19) &&
  (v.endsWith('Z') || /[+-](?:[01]\d|2[0-3]):[0-5]\d$/.test(v));
const micros = (v: string) =>
  BigInt(Date.parse(v)) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
const utc = (v: unknown): v is string => instant(v) && /(?:Z|[+-]00:00)$/.test(v);
const infoReasons = new Set<string>([
  'CONFIRMATION_WAITING_EVIDENCE',
  'ACCOUNT_JOB_WAITING_INPUT',
  'COMPARISON_WAITING_INPUT',
  'PREDICTION_EVALUATION_PENDING',
  'PREDICTION_EVIDENCE_MISSING',
  'DECISION_WAITING_INPUT',
]);
const warnings = new Set<string>([
  'LEASE_EXPIRED',
  'SOURCE_TEMPORARILY_UNAVAILABLE',
  'INPUT_NOT_READY',
  'RESEARCH_DISABLED',
  'INSTANCE_REVISION_CHANGED',
  'DECISION_WINDOW_OVERDUE',
  'DECISION_NEXT_COVERAGE_MISSING',
]);
const sourceStatuses = [
  'queued',
  'running',
  'retry_wait',
  'succeeded',
  'failed',
  'missed',
  'blocked',
  'cancelled',
  'unknown',
];
const instrument = (v: unknown, scope: AlertScope) =>
  typeof v === 'string' &&
  /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(v) &&
  v.length <= 64 &&
  (scope === 'fixture' ? v.startsWith('TEST:') : !v.startsWith('TEST:'));

function comparisonHead(v: unknown, checked: string): v is ComparisonHead {
  return (
    object(v) &&
    exact(v, [
      'current_revision',
      'last_seen_revision',
      'current_valuation_sequence',
      'last_seen_valuation_sequence',
      'valuation_checked_at',
    ]) &&
    count(v.current_revision) &&
    count(v.last_seen_revision) &&
    v.last_seen_revision <= v.current_revision &&
    count(v.current_valuation_sequence) &&
    count(v.last_seen_valuation_sequence) &&
    v.last_seen_valuation_sequence <= v.current_valuation_sequence &&
    (v.valuation_checked_at === null ||
      (utc(v.valuation_checked_at) && micros(v.valuation_checked_at) <= micros(checked)))
  );
}
function evaluationReference(v: Record<string, unknown>, checked: string) {
  return (
    hash(v.evaluation_id) &&
    count(v.version) &&
    v.version > 0 &&
    utc(v.recorded_at) &&
    micros(v.recorded_at) <= micros(checked)
  );
}
function predictionAlert(v: Record<string, unknown>, checked: string) {
  const p = v.prediction;
  if (
    !object(p) ||
    !exact(p, [
      'prediction_id',
      'release_id',
      'prediction_kind',
      'matures_at',
      'evaluation',
      'issue',
      'revision_recovery',
    ]) ||
    !hash(p.prediction_id) ||
    !uuid(p.release_id) ||
    p.release_id !== v.object_id ||
    !['formal', 'backfill'].includes(String(p.prediction_kind)) ||
    !utc(p.matures_at) ||
    micros(p.matures_at) > micros(v.occurred_at as string) ||
    v.attempt !== null ||
    v.recovery !== null ||
    v.confirmation !== null ||
    v.account_job !== null ||
    v.comparison_job !== null
  )
    return false;
  const e = p.evaluation;
  if (
    e !== null &&
    (!object(e) ||
      !exact(e, ['evaluation_id', 'version', 'status', 'evaluated_at', 'recorded_at']) ||
      !evaluationReference(e, checked) ||
      !['pending', 'missing', 'anomalous', 'evaluated'].includes(String(e.status)) ||
      !utc(e.evaluated_at) ||
      micros(e.evaluated_at) > micros(e.recorded_at as string) ||
      (e.status === 'pending'
        ? micros(e.evaluated_at) >= micros(p.matures_at)
        : micros(e.evaluated_at) < micros(p.matures_at)))
  )
    return false;
  const issue = p.issue;
  if (
    issue !== null &&
    (!object(issue) ||
      !exact(issue, ['evaluation_id', 'version', 'status', 'recorded_at']) ||
      !evaluationReference(issue, checked) ||
      !['missing', 'anomalous'].includes(String(issue.status)) ||
      micros(issue.recorded_at as string) !== micros(v.occurred_at as string))
  )
    return false;
  if (v.source_status === 'awaiting_evaluation')
    return (
      v.state === 'waiting' &&
      v.severity === 'info' &&
      v.reason_code === 'PREDICTION_EVALUATION_PENDING' &&
      issue === null &&
      p.revision_recovery === null &&
      (e === null ||
        (object(e) &&
          e.status === 'pending' &&
          micros(e.recorded_at as string) <= micros(v.occurred_at as string)))
    );
  if (!object(e) || !object(issue)) return false;
  const reason =
    issue.status === 'missing' ? 'PREDICTION_EVIDENCE_MISSING' : 'PREDICTION_EVALUATION_ANOMALOUS';
  if (v.reason_code !== reason) return false;
  if (v.source_status === 'missing' || v.source_status === 'anomalous')
    return (
      v.source_status === e.status &&
      e.status === issue.status &&
      e.evaluation_id === issue.evaluation_id &&
      e.version === issue.version &&
      micros(e.recorded_at as string) === micros(issue.recorded_at as string) &&
      v.state === (e.status === 'missing' ? 'waiting' : 'active') &&
      p.revision_recovery === null
    );
  const revision = p.revision_recovery;
  return (
    v.source_status === 'evaluated' &&
    v.state === 'recovered' &&
    e.status === 'evaluated' &&
    object(revision) &&
    exact(revision, ['evaluation_id', 'version', 'recorded_at']) &&
    evaluationReference(revision, checked) &&
    revision.evaluation_id === e.evaluation_id &&
    revision.evaluation_id !== issue.evaluation_id &&
    revision.version === e.version &&
    Number(revision.version) > Number(issue.version) &&
    micros(revision.recorded_at as string) === micros(e.recorded_at as string) &&
    micros(revision.recorded_at as string) >= micros(issue.recorded_at as string)
  );
}
function decisionWindowAlert(v: Record<string, unknown>) {
  const w = v.decision_window;
  if (
    !object(w) ||
    !exact(w, [
      'account_id',
      'window_id',
      'resume_fact_id',
      'release_id',
      'decision_close',
      'window_start',
      'window_end',
      'opens_at',
      'execution_closes_at',
      'last_checked_at',
      'next_check_at',
      'successor_missing',
    ]) ||
    !uuid(w.account_id) ||
    w.account_id !== v.object_id ||
    !hash(w.window_id) ||
    !hash(w.resume_fact_id) ||
    !uuid(w.release_id) ||
    !['decision_close', 'window_start', 'window_end', 'opens_at', 'execution_closes_at'].every(
      (key) => utc(w[key]),
    ) ||
    !(w.last_checked_at === null || utc(w.last_checked_at)) ||
    !(w.next_check_at === null || utc(w.next_check_at)) ||
    typeof w.successor_missing !== 'boolean' ||
    micros(w.decision_close as string) > micros(w.window_start as string) ||
    micros(w.window_start as string) >= micros(w.window_end as string) ||
    micros(w.window_end as string) > micros(w.opens_at as string) ||
    micros(w.opens_at as string) >= micros(w.execution_closes_at as string) ||
    (w.last_checked_at !== null &&
      micros(w.last_checked_at as string) > micros(v.occurred_at as string)) ||
    v.attempt !== null ||
    v.recovery !== null ||
    v.confirmation !== null ||
    v.account_job !== null ||
    v.comparison_job !== null ||
    v.prediction !== null ||
    !['waiting', 'active'].includes(String(v.state))
  )
    return false;
  const overdue = v.reason_code === 'DECISION_WINDOW_OVERDUE';
  if (overdue) {
    if (
      v.state !== 'active' ||
      micros(v.occurred_at as string) !== micros(w.window_end as string) ||
      (w.last_checked_at !== null &&
        micros(w.last_checked_at as string) >= micros(w.window_end as string))
    )
      return false;
  } else if (
    w.last_checked_at === null ||
    micros(w.last_checked_at as string) !== micros(v.occurred_at as string)
  )
    return false;
  if (['waiting', 'waiting_input', 'blocked'].includes(String(v.source_status))) {
    if (
      !utc(w.next_check_at) ||
      micros(w.next_check_at) > micros(w.window_end as string) ||
      w.successor_missing
    )
      return false;
    if (v.source_status === 'waiting') {
      if (
        !overdue ||
        w.last_checked_at !== null ||
        micros(w.next_check_at) !== micros(w.window_start as string)
      )
        return false;
    } else if (
      w.last_checked_at === null ||
      micros(w.next_check_at) <= micros(w.last_checked_at as string)
    )
      return false;
  } else if (w.next_check_at !== null || w.last_checked_at === null) return false;
  if (overdue) return ['waiting', 'waiting_input', 'blocked'].includes(String(v.source_status));
  if (v.reason_code === 'DECISION_WAITING_INPUT')
    return v.state === 'waiting' && ['waiting_input', 'blocked'].includes(String(v.source_status));
  if (v.reason_code === 'DECISION_CHECK_BLOCKED')
    return v.state === 'active' && ['waiting_input', 'blocked'].includes(String(v.source_status));
  if (v.reason_code === 'DECISION_WINDOW_MISSED')
    return (
      v.state === 'active' &&
      v.source_status === 'missed' &&
      micros(w.last_checked_at as string) >= micros(w.window_start as string)
    );
  return (
    v.reason_code === 'DECISION_NEXT_COVERAGE_MISSING' &&
    v.state === 'active' &&
    ['submitted', 'no_trade'].includes(String(v.source_status)) &&
    w.successor_missing
  );
}

function alert(v: unknown, scope: AlertScope, checked: string): v is SystemAlert {
  if (
    !object(v) ||
    !exact(v, [
      'id',
      'kind',
      'object_id',
      'instrument_id',
      'occurred_at',
      'severity',
      'state',
      'reason_code',
      'message',
      'suggested_action',
      'attempt',
      'source_status',
      'recovery',
      'confirmation',
      'account_job',
      'comparison_job',
      'prediction',
      'decision_window',
    ]) ||
    !hash(v.id) ||
    !ALERT_COVERAGE.includes(v.kind as AlertKind) ||
    !uuid(v.object_id) ||
    !((v.instrument_id === null && v.kind === 'backtest') || instrument(v.instrument_id, scope)) ||
    !instant(v.occurred_at) ||
    micros(v.occurred_at) > micros(checked) ||
    !['active', 'recovered', 'closed', 'waiting'].includes(String(v.state)) ||
    !ALERT_REASONS.includes(v.reason_code as SystemAlert['reason_code']) ||
    v.severity !==
      (infoReasons.has(String(v.reason_code))
        ? 'info'
        : warnings.has(String(v.reason_code))
          ? 'warning'
          : 'error') ||
    !text(v.message, 300) ||
    !text(v.suggested_action, 500) ||
    !(v.attempt === null || (count(v.attempt) && v.attempt > 0)) ||
    !(
      v.kind === 'order_confirmation'
        ? ['waiting', 'queued', 'running', 'retry_wait', 'waiting_evidence', 'succeeded', 'failed']
        : v.kind === 'corporate_action'
          ? ['blocked']
          : v.kind === 'account_valuation'
            ? ['blocked', 'incomplete']
            : v.kind === 'account_comparison'
              ? ['blocked', 'incomplete']
              : v.kind === 'prediction_maturity'
                ? ['awaiting_evaluation', 'missing', 'anomalous', 'evaluated']
                : v.kind === 'decision_window'
                  ? ['waiting', 'waiting_input', 'blocked', 'missed', 'submitted', 'no_trade']
                  : sourceStatuses
    ).includes(String(v.source_status))
  )
    return false;
  if (v.kind === 'decision_window') return decisionWindowAlert(v);
  if (v.decision_window !== null || String(v.reason_code).startsWith('DECISION_')) return false;
  if (v.kind === 'prediction_maturity') return predictionAlert(v, checked);
  if (v.prediction !== null || String(v.reason_code).startsWith('PREDICTION_')) return false;
  if (v.kind === 'account_comparison') {
    const job = v.comparison_job;
    return (
      object(job) &&
      exact(job, ['account_id', 'currency', 'next_check_at', 'strategy', 'benchmark']) &&
      uuid(job.account_id) &&
      job.account_id === v.object_id &&
      typeof job.currency === 'string' &&
      /^[A-Z]{3,8}$/.test(job.currency) &&
      utc(job.next_check_at) &&
      micros(job.next_check_at) > micros(v.occurred_at) &&
      comparisonHead(job.strategy, checked) &&
      comparisonHead(job.benchmark, checked) &&
      v.account_job === null &&
      v.confirmation === null &&
      v.attempt === null &&
      v.recovery === null &&
      ((v.state === 'waiting' &&
        v.reason_code === 'COMPARISON_WAITING_INPUT' &&
        v.source_status === 'blocked') ||
        (v.state === 'active' && v.reason_code === 'COMPARISON_CHECK_BLOCKED'))
    );
  }
  if (v.comparison_job !== null || String(v.reason_code).startsWith('COMPARISON_')) return false;
  if (v.kind === 'corporate_action' || v.kind === 'account_valuation') {
    const job = v.account_job;
    return (
      object(job) &&
      exact(job, [
        'account_id',
        'account_role',
        'currency',
        'current_revision',
        'last_seen_revision',
        'next_check_at',
      ]) &&
      uuid(job.account_id) &&
      v.object_id === job.account_id &&
      ['strategy', 'benchmark'].includes(String(job.account_role)) &&
      typeof job.currency === 'string' &&
      /^[A-Z]{3,8}$/.test(job.currency) &&
      count(job.current_revision) &&
      count(job.last_seen_revision) &&
      job.last_seen_revision <= job.current_revision &&
      instant(job.next_check_at) &&
      /(?:Z|[+-]00:00)$/.test(job.next_check_at) &&
      micros(job.next_check_at) > micros(v.occurred_at) &&
      v.confirmation === null &&
      v.attempt === null &&
      v.recovery === null &&
      ((v.state === 'active' &&
        v.reason_code === 'ACCOUNT_JOB_BLOCKED' &&
        v.severity === 'error') ||
        (v.state === 'waiting' &&
          v.reason_code === 'ACCOUNT_JOB_WAITING_INPUT' &&
          v.severity === 'info'))
    );
  }
  if (
    v.account_job !== null ||
    v.reason_code === 'ACCOUNT_JOB_BLOCKED' ||
    v.reason_code === 'ACCOUNT_JOB_WAITING_INPUT'
  )
    return false;
  if (v.kind === 'order_confirmation') {
    const c = v.confirmation;
    if (
      !object(c) ||
      !exact(c, ['account_id', 'account_role', 'order_id', 'due_at', 'next_attempt_at']) ||
      !uuid(c.account_id) ||
      !['strategy', 'benchmark'].includes(String(c.account_role)) ||
      !hash(c.order_id) ||
      !instant(c.due_at) ||
      micros(c.due_at) > micros(v.occurred_at) ||
      v.state === 'closed'
    )
      return false;
    if (['waiting', 'retry_wait', 'waiting_evidence'].includes(String(v.source_status))) {
      if (
        !instant(c.next_attempt_at) ||
        micros(c.next_attempt_at) < micros(v.occurred_at) ||
        (object(v.recovery) &&
          instant(v.recovery.occurred_at) &&
          micros(c.next_attempt_at) < micros(v.recovery.occurred_at))
      )
        return false;
    } else if (c.next_attempt_at !== null) return false;
    if (v.state === 'waiting' || v.reason_code === 'CONFIRMATION_WAITING_EVIDENCE')
      return (
        v.state === 'waiting' &&
        v.severity === 'info' &&
        v.reason_code === 'CONFIRMATION_WAITING_EVIDENCE' &&
        v.source_status === 'waiting_evidence' &&
        v.attempt !== null &&
        v.recovery === null
      );
  } else if (
    v.confirmation !== null ||
    v.state === 'waiting' ||
    v.reason_code === 'CONFIRMATION_WAITING_EVIDENCE'
  )
    return false;
  if (v.state === 'closed') return v.source_status === 'cancelled' && v.recovery === null;
  if (v.state === 'active') return v.source_status !== 'cancelled' && v.recovery === null;
  return (
    v.source_status === 'succeeded' &&
    v.attempt !== null &&
    object(v.recovery) &&
    exact(v.recovery, ['occurred_at', 'attempt', 'message']) &&
    instant(v.recovery.occurred_at) &&
    micros(v.recovery.occurred_at) > micros(v.occurred_at) &&
    micros(v.recovery.occurred_at) <= micros(checked) &&
    count(v.recovery.attempt) &&
    v.recovery.attempt > Number(v.attempt) &&
    text(v.recovery.message, 300)
  );
}

export class AlertsApiError extends Error {
  constructor(
    public readonly code: string,
    public readonly status: number,
  ) {
    super(code);
    this.name = 'AlertsApiError';
  }
}
const invalid = () => new AlertsApiError('INVALID_RESPONSE', 502);
function ordered(previous: SystemAlert, current: SystemAlert) {
  return (
    micros(previous.occurred_at) > micros(current.occurred_at) ||
    (micros(previous.occurred_at) === micros(current.occurred_at) && previous.id > current.id)
  );
}

// Historical incident tasks keep their original single-item contract. They are
// never wrapped in invented current account control or attention evidence.
export function parseAlertItem(value: unknown, scope: AlertScope, checked: string): SystemAlert {
  if (!['real', 'fixture'].includes(scope) || !instant(checked) || !alert(value, scope, checked))
    throw invalid();
  return value;
}

function attentionWindow(value: unknown, checked: string): value is AttentionWindow {
  if (
    !object(value) ||
    !exact(value, [
      'window_id',
      'resume_fact_id',
      'created_at',
      'decision_close',
      'window_start',
      'window_end',
      'status',
      'next_check_at',
    ]) ||
    !hash(value.window_id) ||
    !hash(value.resume_fact_id) ||
    !utc(value.created_at) ||
    micros(value.created_at) > micros(checked) ||
    !utc(value.decision_close) ||
    !utc(value.window_start) ||
    !utc(value.window_end) ||
    !(
      micros(value.created_at) < micros(value.decision_close) &&
      micros(value.decision_close) <= micros(value.window_start) &&
      micros(value.window_start) < micros(value.window_end)
    ) ||
    ![
      'waiting',
      'waiting_input',
      'blocked',
      'submitted',
      'no_trade',
      'missed',
      'superseded',
    ].includes(String(value.status))
  )
    return false;
  const active = ['waiting', 'waiting_input', 'blocked'].includes(String(value.status));
  return active
    ? utc(value.next_check_at) && micros(value.next_check_at) <= micros(value.window_end)
    : value.next_check_at === null;
}

function attentionItem(
  value: unknown,
  item: SystemAlert,
  checked: string,
): value is AlertAttentionItem {
  if (
    !object(value) ||
    !exact(value, ['alert_id', 'state', 'historical_missed', 'reason_code', 'evidence']) ||
    value.alert_id !== item.id ||
    ![null, 'active', 'waiting'].includes(value.state as null | string) ||
    typeof value.historical_missed !== 'boolean' ||
    !ATTENTION_REASONS.includes(value.reason_code as AlertAttentionItem['reason_code']) ||
    value.historical_missed !== (item.source_status === 'missed')
  )
    return false;
  const activeCodes = [
    'SOURCE_ACTIVE',
    'CURRENT_WINDOW_ACTIVE',
    'CURRENT_WINDOW_OVERDUE',
    'CURRENT_SUCCESSOR_GAP',
  ];
  const waitingCodes = ['SOURCE_WAITING', 'CURRENT_WINDOW_WAITING'];
  if (
    value.state !==
    (activeCodes.includes(String(value.reason_code))
      ? 'active'
      : waitingCodes.includes(String(value.reason_code))
        ? 'waiting'
        : null)
  )
    return false;
  if (item.kind !== 'decision_window') {
    const reason =
      item.source_status === 'missed'
        ? 'HISTORICAL_MISSED'
        : item.state === 'active'
          ? 'SOURCE_ACTIVE'
          : item.state === 'waiting'
            ? 'SOURCE_WAITING'
            : 'SOURCE_TERMINAL';
    return value.evidence === null && value.reason_code === reason;
  }
  const e = value.evidence,
    w = item.decision_window!;
  if (
    !object(e) ||
    !exact(e, [
      'account_id',
      'account_revision',
      'head_fact_id',
      'head_state_hash',
      'control_fact_id',
      'control_processed_at',
      'desired_state',
      'archived',
      'current_resume_fact_id',
      'original_window_id',
      'original_resume_fact_id',
      'frontier',
      'successor',
      'context_fingerprint',
    ]) ||
    e.account_id !== item.object_id ||
    !uuid(e.account_id) ||
    !count(e.account_revision) ||
    e.account_revision === 0 ||
    !hash(e.head_fact_id) ||
    !hash(e.head_state_hash) ||
    !hash(e.context_fingerprint) ||
    !['running', 'paused', 'stopped'].includes(String(e.desired_state)) ||
    typeof e.archived !== 'boolean' ||
    !hash(e.current_resume_fact_id) ||
    e.original_window_id !== w.window_id ||
    e.original_resume_fact_id !== w.resume_fact_id ||
    !(
      hash(e.control_fact_id) &&
      utc(e.control_processed_at) &&
      micros(e.control_processed_at) <= micros(checked)
    ) ||
    !attentionWindow(e.frontier, checked) ||
    e.frontier.resume_fact_id !== e.current_resume_fact_id ||
    !(
      e.successor === null ||
      (attentionWindow(e.successor, checked) &&
        e.successor.resume_fact_id === e.original_resume_fact_id &&
        e.successor.window_id !== e.original_window_id &&
        e.successor.status !== 'superseded' &&
        micros(e.successor.decision_close) > micros(w.decision_close))
    )
  )
    return false;
  const expected =
    e.desired_state !== 'running' || e.archived
      ? 'ACCOUNT_INACTIVE'
      : e.current_resume_fact_id !== e.original_resume_fact_id
        ? 'OLD_RESUME_EPOCH'
        : ['waiting', 'waiting_input', 'blocked'].includes(item.source_status)
          ? item.reason_code === 'DECISION_WINDOW_OVERDUE'
            ? 'CURRENT_WINDOW_OVERDUE'
            : item.state === 'waiting'
              ? 'CURRENT_WINDOW_WAITING'
              : 'CURRENT_WINDOW_ACTIVE'
          : w.successor_missing
            ? e.successor === null
              ? 'CURRENT_SUCCESSOR_GAP'
              : 'SUCCESSOR_REGISTERED'
            : 'HISTORICAL_WINDOW';
  return value.reason_code === expected;
}

function attention(value: unknown, items: SystemAlert[], checked: string): value is AlertAttention {
  return (
    object(value) &&
    exact(value, ['contract', 'counts', 'items']) &&
    value.contract === 'platform-alert-attention/v1' &&
    object(value.counts) &&
    exact(value.counts, ['active', 'waiting', 'historical_missed']) &&
    count(value.counts.active) &&
    count(value.counts.waiting) &&
    count(value.counts.historical_missed) &&
    count(value.counts.active + value.counts.waiting) &&
    Array.isArray(value.items) &&
    value.items.length === items.length &&
    value.items.every((entry, index) => attentionItem(entry, items[index], checked))
  );
}

export function parseAlertsPage(
  value: unknown,
  scope: AlertScope,
  status: AlertFilter,
  limit = 20,
  continuation?: AlertsContinuation,
): AlertsPage {
  if (
    !['real', 'fixture'].includes(scope) ||
    !['active', 'all'].includes(status) ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 20 ||
    !object(value) ||
    !exact(value, [
      'scope',
      'checked_at',
      'coverage',
      'counts',
      'attention',
      'filtered_count',
      'items',
      'next_cursor',
    ]) ||
    value.scope !== scope ||
    !utc(value.checked_at) ||
    !Array.isArray(value.coverage) ||
    value.coverage.length !== ALERT_COVERAGE.length ||
    !ALERT_COVERAGE.every((kind, index) => (value.coverage as unknown[])[index] === kind) ||
    !object(value.counts) ||
    !exact(value.counts, ['active', 'recovered', 'closed', 'waiting']) ||
    !count(value.counts.active) ||
    !count(value.counts.recovered) ||
    !count(value.counts.closed) ||
    !count(value.counts.waiting) ||
    !count(
      value.counts.active + value.counts.recovered + value.counts.closed + value.counts.waiting,
    ) ||
    !count(value.filtered_count) ||
    !Array.isArray(value.items) ||
    value.items.length > limit ||
    !value.items.every((item) => alert(item, scope, value.checked_at as string)) ||
    !attention(value.attention, value.items as SystemAlert[], value.checked_at) ||
    !(value.next_cursor === null || cursor(value.next_cursor))
  )
    throw invalid();
  const page = value as AlertsPage;
  if (
    page.filtered_count !==
      (status === 'active'
        ? page.attention.counts.active + page.attention.counts.waiting
        : page.counts.active + page.counts.recovered + page.counts.closed + page.counts.waiting) ||
    page.attention.counts.active > page.counts.active ||
    page.attention.counts.waiting > page.counts.waiting ||
    page.attention.counts.historical_missed > page.counts.active ||
    (status === 'active' && page.attention.items.some((item) => item.state === null)) ||
    (['active', 'waiting', 'historical_missed'] as const).some(
      (state) =>
        page.attention.items.filter((item) =>
          state === 'historical_missed' ? item.historical_missed : item.state === state,
        ).length > page.attention.counts[state],
    ) ||
    (['active', 'recovered', 'closed', 'waiting'] as const).some(
      (state) => page.items.filter((item) => item.state === state).length > page.counts[state],
    ) ||
    new Set(page.items.map((item) => item.id)).size !== page.items.length ||
    page.items.some((item, index) => index > 0 && !ordered(page.items[index - 1], item))
  )
    throw invalid();
  const seen = continuation?.seenIds.length ?? 0;
  if (
    (status === 'all' &&
      seen === 0 &&
      page.next_cursor === null &&
      (['active', 'waiting', 'historical_missed'] as const).some(
        (state) =>
          page.attention.items.filter((item) =>
            state === 'historical_missed' ? item.historical_missed : item.state === state,
          ).length !== page.attention.counts[state],
      )) ||
    page.items.length !== Math.min(limit, page.filtered_count - seen) ||
    (page.next_cursor === null) !== (seen + page.items.length === page.filtered_count)
  )
    throw invalid();
  if (continuation) {
    const first = continuation.first;
    if (
      first.scope !== scope ||
      page.checked_at !== first.checked_at ||
      page.counts.active !== first.counts.active ||
      page.counts.recovered !== first.counts.recovered ||
      page.counts.closed !== first.counts.closed ||
      page.counts.waiting !== first.counts.waiting ||
      page.attention.counts.active !== first.attention.counts.active ||
      page.attention.counts.waiting !== first.attention.counts.waiting ||
      page.attention.counts.historical_missed !== first.attention.counts.historical_missed ||
      page.filtered_count !== first.filtered_count ||
      continuation.seenIds.some((id) => page.items.some((item) => item.id === id)) ||
      !page.items.length ||
      !ordered(continuation.previous, page.items[0]) ||
      page.next_cursor === continuation.cursor
    )
      throw invalid();
  }
  return page;
}

export async function getAlerts(
  scope: AlertScope,
  status: AlertFilter = 'active',
  signal?: AbortSignal,
  continuation?: AlertsContinuation,
  limit = 20,
): Promise<AlertsPage> {
  if (
    !['real', 'fixture'].includes(scope) ||
    !['active', 'all'].includes(status) ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 20 ||
    (continuation &&
      (!cursor(continuation.cursor) ||
        continuation.first.scope !== scope ||
        !continuation.seenIds.length ||
        !continuation.seenIds.every(hash) ||
        new Set(continuation.seenIds).size !== continuation.seenIds.length ||
        continuation.seenIds.at(-1) !== continuation.previous.id))
  )
    throw new AlertsApiError('INVALID_QUERY', 422);
  const params = new URLSearchParams({ scope, status, limit: String(limit) });
  if (continuation) params.set('cursor', continuation.cursor);
  const response = await apiFetch(`/api/v1/system/alerts?${params}`, {
    method: 'GET',
    signal,
    headers: { Accept: 'application/json' },
    cache: 'no-store',
  });
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    if (!response.ok) throw new AlertsApiError('ALERTS_UNAVAILABLE', response.status);
    throw invalid();
  }
  if (!response.ok) {
    const code =
      object(body) &&
      object(body.detail) &&
      typeof body.detail.code === 'string' &&
      /^[A-Z_]{1,64}$/.test(body.detail.code)
        ? body.detail.code
        : 'ALERTS_UNAVAILABLE';
    throw new AlertsApiError(code, response.status);
  }
  return parseAlertsPage(body, scope, status, limit, continuation);
}

export function alertsError(error: unknown): string {
  if (error instanceof AlertsApiError) {
    if (error.code === 'ALERTS_FIXTURE_ISOLATION_REQUIRED')
      return '金融 TEST 提醒仅允许在独立测试数据库读取；当前服务不满足隔离要求，未显示该范围记录。';
    if (error.code === 'ALERTS_CONTEXT_CHANGED' || error.status === 409)
      return '后台任务状态已变化，请刷新列表；未混入新的分页记录。';
    if (error.code === 'INVALID_RESPONSE') return '提醒响应未通过核验，未显示不可信记录。';
    if (error.status === 403 || error.status === 404)
      return '当前服务不允许读取此范围的后台任务提醒。';
  }
  return '暂时无法更新后台任务提醒，请稍后重试；这不代表后台没有异常。';
}
