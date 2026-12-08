import type { AlertScope } from './alerts-api';

export const VALUATION_WAIT_REASONS = [
  'VALUATION_EVIDENCE_MISSING',
  'VALUATION_CALENDAR_UNAPPROVED',
  'VALUATION_MARKET_UNAPPROVED',
  'VALUATION_ACTIONS_UNAPPROVED',
  'EXECUTION_UNRESOLVED',
  'PRICE_MISSING',
  'PRICE_STALE',
  'ACTION_COVERAGE_MISSING',
  'ACTION_COVERAGE_INCOMPLETE',
  'CORPORATE_ACTION_UNACCOUNTED',
] as const;
export const VALUATION_REASONS = [
  ...VALUATION_WAIT_REASONS,
  'ACCOUNT_INTEGRITY_ISSUE',
  'VALUATION_HISTORY_INVALID',
  'VALUATION_SNAPSHOT_PRICE_MISMATCH',
  'VALUATION_ARTIFACT_MISMATCH',
  'VALUATION_PROVIDER_UNAVAILABLE',
  'VALUATION_PROVIDER_STORAGE_UNAVAILABLE',
  'VALUATION_PRICE_FROM_FUTURE',
  'VALUATION_CLOSE_MISMATCH',
  'VALUATION_PRICE_IDENTITY_MISMATCH',
  'VALUATION_DUPLICATE_PRICE',
  'VALUATION_CLOCK_INVALID',
  'VALUATION_DATABASE_MISMATCH',
  'VALUATION_FAILED',
  'VALUATION_HEAD_REGRESSED',
  'VALUATION_JOB_NOT_FOUND',
  'VALUATION_JOB_STATE_INVALID',
  'VALUATION_RECHECK_NOT_FUTURE',
  'VALUATION_REFERENCE_INVALID',
  'VALUATION_CLOCK_REGRESSED',
  'VALUATION_REPORT_INVALID',
  'VALUATION_ACTION_INPUT_INVALID',
  'VALUATION_CALENDAR_INPUT_INVALID',
  'VALUATION_INPUT_INVALID',
  'VALUATION_INPUT_TIME_INVALID',
  'VALUATION_PRICE_INPUT_INVALID',
  'VALUATION_ACCOUNT_IDENTITY_MISMATCH',
  'VALUATION_ACTION_FROM_FUTURE',
  'VALUATION_ACTION_IDENTITY_MISMATCH',
  'VALUATION_DUPLICATE_ACTION',
  'VALUATION_HASH_INVALID',
  'VALUATION_STATE_HASH_MISMATCH',
  'VALUATION_TIME_INVALID',
  'VALUATION_REASON_UNRECOGNIZED',
] as const;
export type ValuationReason = (typeof VALUATION_REASONS)[number];
export type ValuationAssessment =
  | 'waiting'
  | 'fault'
  | 'continuing'
  | 'ready_verified'
  | 'ready_unverified'
  | 'source_unverified';
export type ValuationPublicIdentity = {
  account_id: string;
  account_role: 'strategy' | 'benchmark';
  instrument_id: string;
  currency: string;
  data_mode: 'fixture';
  binding_fingerprint: string;
};
export type ValuationPublicJob = {
  status: 'waiting' | 'ready' | 'incomplete' | 'blocked' | 'unknown';
  reason_code: ValuationReason | null;
  last_seen_revision: number | null;
  last_input_hash: string | null;
  last_report_id: string | null;
  last_checked_at: string | null;
  next_check_at: string;
};
export type ValuationProjection = {
  contract: 'platform-valuation-projection/v1';
  id: number;
  source_relation: 'valuation_jobs';
  // This is the original alerts subject, not a hash of the visible owner.
  subject_reference: string;
  captured_at: string;
  operation: 'insert' | 'update';
  identity: ValuationPublicIdentity;
  head_revision: number;
  head_fingerprint: string;
  before: ValuationPublicJob | null;
  after: ValuationPublicJob;
};
export type ValuationFault = {
  origin: 'source' | 'sample';
  source_event_id: number | null;
  platform_event_id: string | null;
  status: 'blocked' | 'incomplete' | 'sampled_notice';
  reason_code: ValuationReason | 'ACCOUNT_JOB_BLOCKED';
  occurred_at: string;
  head_revision: number | null;
  checked_revision: number | null;
};
export type ValuationLegacyCheck = {
  platform_event_id: string;
  verification: 'verified' | 'unverified';
  reason_code: 'VALUATION_REPORT_VERIFIED' | 'VALUATION_RECOVERY_UNVERIFIED';
  reference_kind: 'source_check' | 'platform_observation';
  reference_at: string;
  record_fingerprint: string;
  source_checked_at: string | null;
  next_check_at: string | null;
  checked_revision: number | null;
  report_id: string | null;
};
export type ValuationPublicReport = {
  report_id: string;
  sequence: number;
  account_revision: number;
  state_hash: string;
  input_hash: string;
  manifest_hash: string;
  payload_hash: string;
  as_of: string;
  known_at: string;
  recorded_at: string;
};
export type ValuationResult = {
  status: 'verified' | 'unverified';
  reason:
    | 'VERIFIED'
    | 'MISSING_REFERENCE'
    | 'IDENTITY_MISMATCH'
    | 'HASH_MISMATCH'
    | 'INCOMPLETE_RESULT'
    | 'SOURCE_UNRECOGNIZED'
    | 'PREFIX_UNAVAILABLE'
    | 'INPUT_UNVERIFIED'
    | 'RUNTIME_UNAVAILABLE'
    | 'CHECK_NOT_AFTER_REFERENCE';
  source_event_id: number | null;
  outcome: 'ready_report' | null;
  source_checked_at: string | null;
  checked_revision: number | null;
  reference_change: 'first' | 'changed' | 'unchanged' | null;
  report: ValuationPublicReport | null;
  head_fingerprint: string | null;
  prefix_fingerprint: string | null;
  verification: 'captured_check_and_reproduced_report';
};
export type ValuationTransitionEvidence = {
  source_projection: ValuationProjection;
  capture_started_at: string;
  source_fingerprint: string;
  basis_event_id: string | null;
  assessment: ValuationAssessment;
  fault: ValuationFault | null;
  legacy_check: ValuationLegacyCheck | null;
  historical: boolean;
  result: ValuationResult | null;
};
export type ValuationTransitionSnapshot = {
  contract: 'platform-valuation-transition/v1';
  valuation_transition: ValuationTransitionEvidence;
  task?: never;
  scan?: never;
  monitor?: never;
  valuation?: never;
  corporate?: never;
  comparison?: never;
  task_transition?: never;
  confirmation_transition?: never;
};

const object = (v: unknown): v is Record<string, unknown> =>
  v !== null && typeof v === 'object' && !Array.isArray(v);
const exact = (v: Record<string, unknown>, keys: readonly string[]) =>
  Object.keys(v).length === keys.length && keys.every((k) => Object.hasOwn(v, k));
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const positive = (v: unknown): v is number => count(v) && v > 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(v);
const nullable = (v: unknown, check: (value: unknown) => boolean) => v === null || check(v);
const reason = (v: unknown) => v === null || VALUATION_REASONS.includes(v as ValuationReason);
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
export const sameValuationClock = (a: string, b: string) => micros(a) === micros(b);
export function sameValuationJob(a: ValuationPublicJob, b: ValuationPublicJob) {
  return Object.keys(a).every((k) => {
    const first = a[k as keyof ValuationPublicJob],
      second = b[k as keyof ValuationPublicJob];
    return ['last_checked_at', 'next_check_at'].includes(k) &&
      typeof first === 'string' &&
      typeof second === 'string'
      ? sameValuationClock(first, second)
      : first === second;
  });
}
const identityKeys = [
  'account_id',
  'account_role',
  'instrument_id',
  'currency',
  'data_mode',
  'binding_fingerprint',
];
export const sameValuationIdentity = (a: ValuationPublicIdentity, b: ValuationPublicIdentity) =>
  identityKeys.every(
    (k) => a[k as keyof ValuationPublicIdentity] === b[k as keyof ValuationPublicIdentity],
  );
function identity(v: unknown): v is ValuationPublicIdentity {
  return (
    object(v) &&
    exact(v, identityKeys) &&
    uuid(v.account_id) &&
    ['strategy', 'benchmark'].includes(String(v.account_role)) &&
    typeof v.instrument_id === 'string' &&
    /^TEST:[A-Za-z0-9._-]{1,47}$/.test(v.instrument_id) &&
    typeof v.currency === 'string' &&
    /^[A-Z]{3,8}$/.test(v.currency) &&
    v.data_mode === 'fixture' &&
    hash(v.binding_fingerprint)
  );
}
function publicJob(v: unknown): v is ValuationPublicJob {
  if (
    !object(v) ||
    !exact(v, [
      'status',
      'reason_code',
      'last_seen_revision',
      'last_input_hash',
      'last_report_id',
      'last_checked_at',
      'next_check_at',
    ]) ||
    !['waiting', 'ready', 'incomplete', 'blocked', 'unknown'].includes(String(v.status)) ||
    !reason(v.reason_code) ||
    !nullable(v.last_seen_revision, count) ||
    !nullable(v.last_input_hash, hash) ||
    !nullable(v.last_report_id, hash) ||
    !nullable(v.last_checked_at, utc) ||
    !utc(v.next_check_at)
  )
    return false;
  if (v.last_checked_at === null) {
    if (
      v.status !== 'waiting' ||
      [v.reason_code, v.last_seen_revision, v.last_input_hash, v.last_report_id].some(
        (x) => x !== null,
      )
    )
      return false;
  } else if (
    v.last_seen_revision === null ||
    micros(v.last_checked_at as string) >= micros(v.next_check_at)
  )
    return false;
  return (
    !['ready', 'incomplete'].includes(String(v.status)) ||
    (v.last_input_hash !== null &&
      v.last_report_id !== null &&
      (v.status !== 'ready' || v.reason_code === null))
  );
}
export function validValuationProjection(v: unknown): v is ValuationProjection {
  if (
    !object(v) ||
    !exact(v, [
      'contract',
      'id',
      'source_relation',
      'subject_reference',
      'captured_at',
      'operation',
      'identity',
      'head_revision',
      'head_fingerprint',
      'before',
      'after',
    ]) ||
    v.contract !== 'platform-valuation-projection/v1' ||
    !positive(v.id) ||
    v.source_relation !== 'valuation_jobs' ||
    !hash(v.subject_reference) ||
    !utc(v.captured_at) ||
    !['insert', 'update'].includes(String(v.operation)) ||
    (v.before === null) !== (v.operation === 'insert') ||
    !identity(v.identity) ||
    !count(v.head_revision) ||
    !hash(v.head_fingerprint) ||
    !publicJob(v.after) ||
    (v.before !== null && !publicJob(v.before))
  )
    return false;
  const after = v.after,
    before = v.before as ValuationPublicJob | null,
    head = v.head_revision,
    captured = v.captured_at;
  if (before && sameValuationJob(before, after)) return false;
  if (
    [before, after].some(
      (row) =>
        row &&
        ((row.last_seen_revision !== null && row.last_seen_revision > head) ||
          (row.last_checked_at !== null && micros(row.last_checked_at) > micros(captured))),
    )
  )
    return false;
  if (after.last_checked_at !== null && after.last_seen_revision !== head) return false;
  return (
    before?.last_checked_at == null ||
    (after.last_checked_at !== null &&
      micros(after.last_checked_at) >= micros(before.last_checked_at) &&
      after.last_seen_revision! >= before.last_seen_revision!)
  );
}
export const valuationNormalWait = (row: ValuationPublicJob) =>
  (row.status === 'waiting' && row.reason_code === null) ||
  (['blocked', 'incomplete'].includes(row.status) &&
    VALUATION_WAIT_REASONS.includes(row.reason_code as (typeof VALUATION_WAIT_REASONS)[number]));
const actualFault = (row: ValuationPublicJob) =>
  ['blocked', 'incomplete'].includes(row.status) &&
  row.reason_code !== null &&
  !VALUATION_WAIT_REASONS.includes(row.reason_code as (typeof VALUATION_WAIT_REASONS)[number]) &&
  row.reason_code !== 'VALUATION_REASON_UNRECOGNIZED';
export const valuationReferenceChange = (source: ValuationProjection) =>
  source.before?.last_report_id == null
    ? 'first'
    : source.before.last_report_id === source.after.last_report_id
      ? 'unchanged'
      : 'changed';
export const valuationTransitionState = (
  e: Pick<ValuationTransitionEvidence, 'assessment' | 'fault'>,
) =>
  (
    ({
      waiting: 'waiting',
      fault: 'open',
      continuing: 'waiting',
      ready_verified: e.fault === null ? 'closed' : 'recovered',
      ready_unverified: 'unverified',
      source_unverified: 'unverified',
    }) as const
  )[e.assessment];
export const valuationAssessmentText = (e: ValuationTransitionEvidence) =>
  ({
    waiting: '估值依据待齐，未记为故障',
    fault: '当时估值检查需处理',
    continuing: '后续仍待依据，原故障保留',
    ready_verified:
      e.fault === null ? '该次检查与报告引用已核对' : '原故障后的检查与报告引用已核对',
    ready_unverified: '检查已就绪，报告依据未通过核验',
    source_unverified: '来源状态尚未核验',
  })[e.assessment];
function fault(
  v: unknown,
  source: ValuationProjection,
  detected: string,
): v is ValuationFault | null {
  if (v === null) return true;
  if (
    !object(v) ||
    !exact(v, [
      'origin',
      'source_event_id',
      'platform_event_id',
      'status',
      'reason_code',
      'occurred_at',
      'head_revision',
      'checked_revision',
    ]) ||
    !['source', 'sample'].includes(String(v.origin)) ||
    !nullable(v.source_event_id, positive) ||
    !nullable(v.platform_event_id, hash) ||
    (v.origin === 'source') !== (v.source_event_id !== null) ||
    (v.origin === 'sample') !== (v.platform_event_id !== null) ||
    (v.origin === 'sample') !== (v.status === 'sampled_notice') ||
    (v.origin === 'sample') !== (v.reason_code === 'ACCOUNT_JOB_BLOCKED') ||
    !['blocked', 'incomplete', 'sampled_notice'].includes(String(v.status)) ||
    !(
      v.reason_code === 'ACCOUNT_JOB_BLOCKED' ||
      (v.reason_code !== null && reason(v.reason_code))
    ) ||
    !utc(v.occurred_at) ||
    micros(v.occurred_at) > micros(detected) ||
    !nullable(v.head_revision, count) ||
    !nullable(v.checked_revision, count) ||
    (v.source_event_id !== null && (v.source_event_id as number) > source.id)
  )
    return false;
  if (
    v.origin === 'source' &&
    (v.head_revision === null ||
      v.checked_revision === null ||
      v.head_revision !== v.checked_revision ||
      VALUATION_WAIT_REASONS.includes(v.reason_code as (typeof VALUATION_WAIT_REASONS)[number]) ||
      v.reason_code === 'VALUATION_REASON_UNRECOGNIZED')
  )
    return false;
  return (
    v.source_event_id !== source.id ||
    (v.status === source.after.status &&
      v.reason_code === source.after.reason_code &&
      source.after.last_checked_at !== null &&
      sameValuationClock(v.occurred_at, source.after.last_checked_at) &&
      v.head_revision === source.head_revision &&
      v.checked_revision === source.after.last_seen_revision)
  );
}
function legacyCheck(v: unknown, detected: string): v is ValuationLegacyCheck | null {
  if (v === null) return true;
  if (
    !object(v) ||
    !exact(v, [
      'platform_event_id',
      'verification',
      'reason_code',
      'reference_kind',
      'reference_at',
      'record_fingerprint',
      'source_checked_at',
      'next_check_at',
      'checked_revision',
      'report_id',
    ]) ||
    !hash(v.platform_event_id) ||
    !['verified', 'unverified'].includes(String(v.verification)) ||
    !['VALUATION_REPORT_VERIFIED', 'VALUATION_RECOVERY_UNVERIFIED'].includes(
      String(v.reason_code),
    ) ||
    !['source_check', 'platform_observation'].includes(String(v.reference_kind)) ||
    !utc(v.reference_at) ||
    micros(v.reference_at) > micros(detected) ||
    !hash(v.record_fingerprint) ||
    !nullable(v.source_checked_at, utc) ||
    !nullable(v.next_check_at, utc) ||
    !nullable(v.checked_revision, count) ||
    !nullable(v.report_id, hash)
  )
    return false;
  const anchors = [v.source_checked_at, v.next_check_at, v.checked_revision, v.report_id];
  return v.verification === 'verified'
    ? v.reason_code === 'VALUATION_REPORT_VERIFIED' &&
        anchors.every((x) => x !== null) &&
        micros(v.reference_at) < micros(v.source_checked_at as string) &&
        micros(v.source_checked_at as string) < micros(v.next_check_at as string) &&
        micros(v.source_checked_at as string) <= micros(detected)
    : v.reason_code === 'VALUATION_RECOVERY_UNVERIFIED' &&
        v.reference_kind === 'platform_observation' &&
        anchors.every((x) => x === null);
}
function report(v: unknown): v is ValuationPublicReport {
  return (
    object(v) &&
    exact(v, [
      'report_id',
      'sequence',
      'account_revision',
      'state_hash',
      'input_hash',
      'manifest_hash',
      'payload_hash',
      'as_of',
      'known_at',
      'recorded_at',
    ]) &&
    ['report_id', 'state_hash', 'input_hash', 'manifest_hash', 'payload_hash'].every((k) =>
      hash(v[k]),
    ) &&
    positive(v.sequence) &&
    count(v.account_revision) &&
    utc(v.as_of) &&
    utc(v.known_at) &&
    utc(v.recorded_at) &&
    micros(v.as_of) <= micros(v.known_at) &&
    micros(v.known_at) <= micros(v.recorded_at)
  );
}
function result(v: unknown, e: ValuationTransitionEvidence): v is ValuationResult {
  const source = e.source_projection;
  if (
    !object(v) ||
    !exact(v, [
      'status',
      'reason',
      'source_event_id',
      'outcome',
      'source_checked_at',
      'checked_revision',
      'reference_change',
      'report',
      'head_fingerprint',
      'prefix_fingerprint',
      'verification',
    ]) ||
    !['verified', 'unverified'].includes(String(v.status)) ||
    ![
      'VERIFIED',
      'MISSING_REFERENCE',
      'IDENTITY_MISMATCH',
      'HASH_MISMATCH',
      'INCOMPLETE_RESULT',
      'SOURCE_UNRECOGNIZED',
      'PREFIX_UNAVAILABLE',
      'INPUT_UNVERIFIED',
      'RUNTIME_UNAVAILABLE',
      'CHECK_NOT_AFTER_REFERENCE',
    ].includes(String(v.reason)) ||
    (v.status === 'verified') !== (v.reason === 'VERIFIED') ||
    (v.status === 'verified') !== (e.assessment === 'ready_verified') ||
    !nullable(v.source_event_id, positive) ||
    (v.source_event_id !== null && v.source_event_id !== source.id) ||
    !nullable(v.outcome, (x) => x === 'ready_report') ||
    !nullable(v.source_checked_at, utc) ||
    !nullable(v.checked_revision, count) ||
    !nullable(v.reference_change, (x) => ['first', 'changed', 'unchanged'].includes(String(x))) ||
    !nullable(v.report, report) ||
    !nullable(v.head_fingerprint, hash) ||
    !nullable(v.prefix_fingerprint, hash) ||
    v.verification !== 'captured_check_and_reproduced_report'
  )
    return false;
  const anchors = [
    v.outcome,
    v.source_checked_at,
    v.checked_revision,
    v.reference_change,
    v.report,
    v.head_fingerprint,
    v.prefix_fingerprint,
  ];
  if (v.status === 'unverified') return anchors.every((x) => x === null);
  if (v.source_event_id === null || anchors.some((x) => x === null)) return false;
  const r = v.report as ValuationPublicReport,
    checked = v.source_checked_at as string,
    legacy = e.legacy_check;
  return (
    r.account_revision <= (v.checked_revision as number) &&
    micros(r.recorded_at) <= micros(checked) &&
    v.checked_revision === source.head_revision &&
    v.checked_revision === source.after.last_seen_revision &&
    source.after.last_checked_at !== null &&
    sameValuationClock(checked, source.after.last_checked_at) &&
    v.head_fingerprint === source.head_fingerprint &&
    r.report_id === source.after.last_report_id &&
    r.input_hash === source.after.last_input_hash &&
    v.reference_change === valuationReferenceChange(source) &&
    source.after.reason_code === null &&
    (e.fault === null ||
      (micros(checked) > micros(e.fault.occurred_at) &&
        [e.fault.head_revision, e.fault.checked_revision].every(
          (revision) => revision === null || (v.checked_revision as number) >= revision,
        ))) &&
    (legacy === null ||
      (micros(checked) > micros(legacy.source_checked_at ?? legacy.reference_at) &&
        (legacy.checked_revision === null ||
          (v.checked_revision as number) >= legacy.checked_revision)))
  );
}
export function validValuationTransitionRow(
  v: Record<string, unknown>,
  scope: AlertScope,
): boolean {
  const s = v.snapshot,
    b = v.binding;
  if (
    !object(s) ||
    !object(b) ||
    !exact(s, ['contract', 'valuation_transition']) ||
    s.contract !== 'platform-valuation-transition/v1' ||
    !object(s.valuation_transition)
  )
    return false;
  const e = s.valuation_transition;
  if (
    !exact(e, [
      'source_projection',
      'capture_started_at',
      'source_fingerprint',
      'basis_event_id',
      'assessment',
      'fault',
      'legacy_check',
      'historical',
      'result',
    ]) ||
    !validValuationProjection(e.source_projection) ||
    !utc(e.capture_started_at) ||
    !hash(e.source_fingerprint) ||
    !nullable(e.basis_event_id, hash) ||
    e.basis_event_id === v.event_id ||
    ![
      'waiting',
      'fault',
      'continuing',
      'ready_verified',
      'ready_unverified',
      'source_unverified',
    ].includes(String(e.assessment)) ||
    typeof e.historical !== 'boolean' ||
    e.historical !== v.history_terminal
  )
    return false;
  const source = e.source_projection,
    row = source.after,
    assessment = e.assessment as ValuationAssessment,
    ready = ['ready_verified', 'ready_unverified'].includes(assessment);
  if (
    scope !== 'fixture' ||
    b.source_scope !== scope ||
    b.source_type !== 'task' ||
    b.source_key !== 'account_valuation' ||
    b.source_id !== source.subject_reference ||
    b.instrument_id !== source.identity.instrument_id ||
    v.state !== valuationTransitionState(e as ValuationTransitionEvidence) ||
    micros(e.capture_started_at) > micros(source.captured_at) ||
    micros(source.captured_at) > micros(v.detected_at as string) ||
    (row.last_checked_at === null
      ? v.source_occurred_at !== null
      : !utc(v.source_occurred_at) ||
        !sameValuationClock(v.source_occurred_at, row.last_checked_at)) ||
    !fault(e.fault, source, v.detected_at as string) ||
    !legacyCheck(e.legacy_check, v.detected_at as string) ||
    (e.fault !== null && e.fault.platform_event_id === v.event_id) ||
    (e.legacy_check !== null && e.legacy_check.platform_event_id === v.event_id) ||
    (v.version === 1 &&
      (e.basis_event_id !== null ||
        e.legacy_check !== null ||
        !['waiting', 'fault', 'source_unverified'].includes(assessment) ||
        (e.fault !== null &&
          (e.fault.origin !== 'source' || e.fault.source_event_id !== source.id))))
  )
    return false;
  if (
    (e.result !== null) !== ready ||
    (assessment === 'fault' &&
      (e.fault === null ||
        !actualFault(row) ||
        e.fault.origin !== 'source' ||
        e.fault.source_event_id !== source.id)) ||
    (['waiting', 'continuing'].includes(assessment) &&
      (!valuationNormalWait(row) || (assessment === 'waiting') !== (e.fault === null))) ||
    (ready && row.status !== 'ready')
  )
    return false;
  return !ready || result(e.result, e as ValuationTransitionEvidence);
}
