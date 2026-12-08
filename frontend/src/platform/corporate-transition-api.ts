import type { AlertScope } from './alerts-api';

export const CORPORATE_WAIT_REASONS = [
  'CORPORATE_EVIDENCE_MISSING',
  'CORPORATE_APPROVAL_EXPIRED',
  'ACTION_FINALIZATION_APPROVAL_EXPIRED',
  'ACTION_FINALIZATION_NOT_APPROVED',
  'SOURCE_NOT_APPROVED',
  'APPROVAL_NOT_YET_AVAILABLE',
  'APPROVAL_WINDOW_INCOMPLETE',
  'EVIDENCE_STALE',
  'COVERAGE_UNPROVEN',
  'COVERAGE_INCOMPLETE',
  'ACTION_ORDER_UNSETTLED',
  'ACTION_PAYMENT_UNCONFIRMED',
  'ACTION_EXECUTION_UNRESOLVED',
] as const;
export const CORPORATE_REASONS = [
  ...CORPORATE_WAIT_REASONS,
  'ACTION_HISTORY_OMITTED',
  'ACTION_TERMS_CONFLICT',
  'ACTION_ORDER_AMBIGUOUS',
  'ACTION_FRACTIONAL_UNSUPPORTED',
  'ACTION_SPLIT_ORDERING_CONFLICT',
  'ACTION_FINALIZATIONS_INCOMPLETE',
  'ACTION_FINALIZATION_INVALID',
  'ACTION_UNSUPPORTED',
  'CORPORATE_PROVIDER_UNAVAILABLE',
  'RESUME_PROVIDER_UNAVAILABLE',
  'RESUME_PROVIDER_STORAGE_UNAVAILABLE',
  'ACTION_CLOCK_INVALID',
  'ACTION_DATABASE_MISMATCH',
  'ACTION_FAILED',
  'ACTION_HEAD_REGRESSED',
  'ACTION_JOB_NOT_FOUND',
  'ACTION_JOB_STATE_INVALID',
  'ACTION_RECHECK_NOT_FUTURE',
  'ACTION_REFERENCE_INVALID',
  'ACTION_REFRESH_RESULT_INVALID',
  'ACCOUNT_NOT_FOUND',
  'ACCOUNT_HISTORY_INVALID',
  'PROJECTION_MISMATCH',
  'FACT_COMMAND_MISMATCH',
  'CORPORATE_CLOCK_REGRESSED',
  'CORPORATE_INPUT_INVALID',
  'CORPORATE_TIME_INVALID',
  'ACTION_CANDIDATE_CHANGED',
  'ACTION_PRICE_UNIT_MISMATCH',
  'ACTION_RECEIPT_FROM_FUTURE',
  'ACTION_RECEIPT_MISMATCH',
  'ACTION_RECEIPT_MISSING',
  'ACTION_FINALIZATION_TERMS_MISMATCH',
  'ACTION_PAYMENT_CONFIRMATION_INVALID',
  'ACTION_TERMS_NOT_FINAL',
  'ACTION_ACCRUAL_MISSING',
  'ACTION_BEFORE_ACCOUNT',
  'ACTION_CLOCK_REGRESSED',
  'ACTION_CURRENCY_MISMATCH',
  'ACTION_DUPLICATE_KEY',
  'ACTION_HISTORY_INVALID',
  'ACTION_INPUT_INVALID',
  'ACTION_KEY_MISMATCH',
  'ACTION_NOT_DUE',
  'ACTION_PHASE_INVALID',
  'ACTION_RECEIPT_INVALID',
  'ACTION_RECORD_MISSING',
  'ACTION_SPLIT_MISSING',
  'ACTION_TERMS_HASH_MISMATCH',
  'AMBIGUOUS_APPROVAL',
  'APPROVAL_SCOPE_MISMATCH',
  'APPROVED_PAYLOAD_MISMATCH',
  'EVIDENCE_TIME_ORDER_INVALID',
  'FREE_AUTOMATIC_SOURCE_REQUIRED',
  'IDENTITY_CURRENCY_OR_MODE_MISMATCH',
  'ACTION_CAPABILITIES_UNPROVEN',
  'ACTION_IDENTITY_MISMATCH',
  'ACTION_NOT_YET_AVAILABLE',
  'DUPLICATE_ACTION_ID',
  'DUPLICATE_KNOWN_CASE',
  'KNOWN_CASE_ADAPTER_MISMATCH',
  'KNOWN_CASE_APPROVAL_NOT_YET_AVAILABLE',
  'KNOWN_CASE_MARKET_MISMATCH',
  'KNOWN_CASE_NORMALIZATION_MISMATCH',
  'KNOWN_CASE_NOT_APPROVED',
  'KNOWN_CASE_NOT_YET_AVAILABLE',
  'KNOWN_CASE_OUTSIDE_EVIDENCE',
  'KNOWN_EVENT_ADAPTATION_UNPROVEN',
  'FIXTURE_TEST_DATABASE_REQUIRED',
  'FIXTURE_IDENTITY_REQUIRED',
  'CORPORATE_REASON_UNRECOGNIZED',
] as const;
export type CorporateReason = (typeof CORPORATE_REASONS)[number];
export type CorporateAssessment =
  | 'waiting'
  | 'fault'
  | 'continuing'
  | 'progress_verified'
  | 'progress_unverified'
  | 'ready_verified'
  | 'ready_unverified'
  | 'source_unverified';
export type CorporatePublicIdentity = {
  account_id: string;
  account_role: 'strategy' | 'benchmark';
  instrument_id: string;
  currency: string;
  data_mode: 'fixture';
  binding_fingerprint: string;
};
export type CorporatePublicJob = {
  status: 'waiting' | 'ready' | 'blocked' | 'unknown';
  reason_code: CorporateReason | null;
  last_seen_revision: number | null;
  last_input_hash: string | null;
  last_checked_at: string | null;
  next_check_at: string;
};
export type CorporateProjection = {
  contract: 'platform-corporate-projection/v1';
  id: number;
  source_relation: 'action_jobs';
  // This is the original alerts subject, not a hash of the visible owner.
  subject_reference: string;
  captured_at: string;
  operation: 'insert' | 'update';
  identity: CorporatePublicIdentity;
  head_revision: number;
  head_fingerprint: string;
  before: CorporatePublicJob | null;
  after: CorporatePublicJob;
};
export type CorporateFault = {
  origin: 'source' | 'sample';
  source_event_id: number | null;
  platform_event_id: string | null;
  status: 'blocked' | 'sampled_notice';
  reason_code: CorporateReason | 'ACCOUNT_JOB_BLOCKED';
  occurred_at: string;
  head_revision: number | null;
  checked_revision: number | null;
};
export type CorporateLegacyCheck = {
  platform_event_id: string;
  verification: 'verified' | 'unverified';
  reason_code: 'CORPORATE_RECEIPT_VERIFIED' | 'CORPORATE_RECOVERY_UNVERIFIED';
  reference_kind: 'source_check' | 'platform_observation';
  reference_at: string;
  record_fingerprint: string;
  source_checked_at: string | null;
  next_check_at: string | null;
  checked_revision: number | null;
  receipt_id: string | null;
};
export type CorporatePublicReceipt = {
  receipt_id: string;
  input_hash: string;
  covered_from: string;
  covered_through: string;
  available_at: string;
  recorded_at: string;
  valid_until: string;
  verification: 'frozen_source_gate';
};
export type CorporatePhaseCounts = { record: number; accrue: number; pay: number; split: number };
export type CorporatePhase = 'record' | 'accrue' | 'pay' | 'split';
export type CorporatePublicPhase = {
  fact_reference: string;
  revision: number;
  action_reference: string;
  phase: CorporatePhase;
  terms_fingerprint: string;
  receipt_reference: string;
  effective_at: string;
  processed_at: string;
};
export type CorporateResult = {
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
  outcome: 'check_progress' | 'check_ready' | null;
  source_checked_at: string | null;
  checked_revision: number | null;
  reference_change: 'first' | 'changed' | 'unchanged' | null;
  receipt: CorporatePublicReceipt | null;
  phase_counts: CorporatePhaseCounts | null;
  latest_phase: CorporatePublicPhase | null;
  remaining_phase_count: number | null;
  phases_fingerprint: string | null;
  head_fingerprint: string | null;
  prefix_fingerprint: string | null;
  verification: 'captured_check_frozen_inputs_and_replayed_phases';
};
export type CorporateTransitionEvidence = {
  source_projection: CorporateProjection;
  capture_started_at: string;
  source_fingerprint: string;
  basis_event_id: string | null;
  assessment: CorporateAssessment;
  fault: CorporateFault | null;
  legacy_check: CorporateLegacyCheck | null;
  historical: boolean;
  result: CorporateResult | null;
};
export type CorporateTransitionSnapshot = {
  contract: 'platform-corporate-transition/v1';
  corporate_transition: CorporateTransitionEvidence;
  task?: never;
  scan?: never;
  monitor?: never;
  valuation?: never;
  valuation_transition?: never;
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
const reason = (v: unknown) => v === null || CORPORATE_REASONS.includes(v as CorporateReason);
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
export const sameCorporateClock = (a: string, b: string) => micros(a) === micros(b);
export function sameCorporateJob(a: CorporatePublicJob, b: CorporatePublicJob) {
  return Object.keys(a).every((k) => {
    const first = a[k as keyof CorporatePublicJob],
      second = b[k as keyof CorporatePublicJob];
    return ['last_checked_at', 'next_check_at'].includes(k) &&
      typeof first === 'string' &&
      typeof second === 'string'
      ? sameCorporateClock(first, second)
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
export const sameCorporateIdentity = (a: CorporatePublicIdentity, b: CorporatePublicIdentity) =>
  identityKeys.every(
    (k) => a[k as keyof CorporatePublicIdentity] === b[k as keyof CorporatePublicIdentity],
  );
function identity(v: unknown): v is CorporatePublicIdentity {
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
function publicJob(v: unknown): v is CorporatePublicJob {
  if (
    !object(v) ||
    !exact(v, [
      'status',
      'reason_code',
      'last_seen_revision',
      'last_input_hash',
      'last_checked_at',
      'next_check_at',
    ]) ||
    !['waiting', 'ready', 'blocked', 'unknown'].includes(String(v.status)) ||
    !reason(v.reason_code) ||
    !nullable(v.last_seen_revision, count) ||
    !nullable(v.last_input_hash, hash) ||
    !nullable(v.last_checked_at, utc) ||
    !utc(v.next_check_at)
  )
    return false;
  if (v.last_checked_at === null) {
    if (
      v.status !== 'waiting' ||
      [v.reason_code, v.last_seen_revision, v.last_input_hash].some((x) => x !== null)
    )
      return false;
  } else if (
    v.last_seen_revision === null ||
    micros(v.last_checked_at as string) >= micros(v.next_check_at)
  )
    return false;
  return true;
}
export function validCorporateProjection(v: unknown): v is CorporateProjection {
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
    v.contract !== 'platform-corporate-projection/v1' ||
    !positive(v.id) ||
    v.source_relation !== 'action_jobs' ||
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
    before = v.before as CorporatePublicJob | null,
    head = v.head_revision,
    captured = v.captured_at;
  if (before && sameCorporateJob(before, after)) return false;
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
export const corporateNormalWait = (row: CorporatePublicJob) =>
  (row.status === 'waiting' && row.reason_code === null) ||
  (row.status === 'blocked' &&
    CORPORATE_WAIT_REASONS.includes(row.reason_code as (typeof CORPORATE_WAIT_REASONS)[number]));
const actualFault = (row: CorporatePublicJob) =>
  row.status === 'blocked' &&
  row.reason_code !== null &&
  !CORPORATE_WAIT_REASONS.includes(row.reason_code as (typeof CORPORATE_WAIT_REASONS)[number]) &&
  row.reason_code !== 'CORPORATE_REASON_UNRECOGNIZED';
export const corporateReferenceChange = (source: CorporateProjection) =>
  source.before?.last_input_hash == null
    ? 'first'
    : source.before.last_input_hash === source.after.last_input_hash
      ? 'unchanged'
      : 'changed';
// These are public continuity checks, not recomputation of private commitments.
export function corporateProofProgress(
  next: CorporateTransitionEvidence,
  previous: CorporateTransitionEvidence,
) {
  const a = next.result,
    b = previous.result;
  if (a?.status !== 'verified' || b?.status !== 'verified') return true;
  const keys = ['record', 'accrue', 'pay', 'split'] as const;
  if (keys.some((k) => a.phase_counts![k] < b.phase_counts![k])) return false;
  const unchanged = keys.every((k) => a.phase_counts![k] === b.phase_counts![k]);
  const samePhase = (x: CorporatePublicPhase | null, y: CorporatePublicPhase | null) => {
    if (x === null || y === null) return x === y;
    return Object.keys(x).every((k) =>
      ['effective_at', 'processed_at'].includes(k)
        ? sameCorporateClock(
            x[k as 'effective_at' | 'processed_at'],
            y[k as 'effective_at' | 'processed_at'],
          )
        : x[k as keyof CorporatePublicPhase] === y[k as keyof CorporatePublicPhase],
    );
  };
  if (
    next.source_projection.head_revision === previous.source_projection.head_revision &&
    (!unchanged ||
      next.source_projection.head_fingerprint !== previous.source_projection.head_fingerprint ||
      a.prefix_fingerprint !== b.prefix_fingerprint)
  )
    return false;
  return unchanged
    ? samePhase(a.latest_phase, b.latest_phase) && a.phases_fingerprint === b.phases_fingerprint
    : a.latest_phase !== null &&
        a.latest_phase.revision > previous.source_projection.head_revision &&
        a.phases_fingerprint !== b.phases_fingerprint;
}
export const corporateTransitionState = (
  e: Pick<CorporateTransitionEvidence, 'assessment' | 'fault'>,
) =>
  (
    ({
      waiting: 'waiting',
      fault: 'open',
      continuing: 'waiting',
      progress_verified: 'waiting',
      progress_unverified: 'unverified',
      ready_verified: e.fault === null ? 'closed' : 'recovered',
      ready_unverified: 'unverified',
      source_unverified: 'unverified',
    }) as const
  )[e.assessment];
export const corporateAssessmentText = (e: CorporateTransitionEvidence) =>
  ({
    waiting: '公司行动依据待齐，未记为故障',
    fault: '当时公司行动检查需处理',
    continuing: '后续仍待依据，原故障保留',
    progress_verified: '行动检查已有核验进展，仍待后续阶段',
    progress_unverified: '检查仍在等待，阶段依据未通过核验',
    ready_verified:
      e.fault === null ? '该次检查与行动封存依据已核对' : '原故障后的检查与行动封存依据已核对',
    ready_unverified: '检查已就绪，阶段依据未通过核验',
    source_unverified: '来源状态尚未核验',
  })[e.assessment];
function fault(
  v: unknown,
  source: CorporateProjection,
  detected: string,
): v is CorporateFault | null {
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
    !['blocked', 'sampled_notice'].includes(String(v.status)) ||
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
      CORPORATE_WAIT_REASONS.includes(v.reason_code as (typeof CORPORATE_WAIT_REASONS)[number]) ||
      v.reason_code === 'CORPORATE_REASON_UNRECOGNIZED')
  )
    return false;
  return (
    v.source_event_id !== source.id ||
    (v.status === source.after.status &&
      v.reason_code === source.after.reason_code &&
      source.after.last_checked_at !== null &&
      sameCorporateClock(v.occurred_at, source.after.last_checked_at) &&
      v.head_revision === source.head_revision &&
      v.checked_revision === source.after.last_seen_revision)
  );
}
function legacyCheck(v: unknown, detected: string): v is CorporateLegacyCheck | null {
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
      'receipt_id',
    ]) ||
    !hash(v.platform_event_id) ||
    !['verified', 'unverified'].includes(String(v.verification)) ||
    !['CORPORATE_RECEIPT_VERIFIED', 'CORPORATE_RECOVERY_UNVERIFIED'].includes(
      String(v.reason_code),
    ) ||
    !['source_check', 'platform_observation'].includes(String(v.reference_kind)) ||
    !utc(v.reference_at) ||
    micros(v.reference_at) > micros(detected) ||
    !hash(v.record_fingerprint) ||
    !nullable(v.source_checked_at, utc) ||
    !nullable(v.next_check_at, utc) ||
    !nullable(v.checked_revision, count) ||
    !nullable(v.receipt_id, hash)
  )
    return false;
  const anchors = [v.source_checked_at, v.next_check_at, v.checked_revision, v.receipt_id];
  return v.verification === 'verified'
    ? v.reason_code === 'CORPORATE_RECEIPT_VERIFIED' &&
        anchors.every((x) => x !== null) &&
        micros(v.reference_at) < micros(v.source_checked_at as string) &&
        micros(v.source_checked_at as string) < micros(v.next_check_at as string) &&
        micros(v.source_checked_at as string) <= micros(detected)
    : v.reason_code === 'CORPORATE_RECOVERY_UNVERIFIED' &&
        v.reference_kind === 'platform_observation' &&
        anchors.every((x) => x === null);
}
function receipt(v: unknown): v is CorporatePublicReceipt {
  return (
    object(v) &&
    exact(v, [
      'receipt_id',
      'input_hash',
      'covered_from',
      'covered_through',
      'available_at',
      'recorded_at',
      'valid_until',
      'verification',
    ]) &&
    hash(v.receipt_id) &&
    hash(v.input_hash) &&
    ['covered_from', 'covered_through', 'available_at', 'recorded_at', 'valid_until'].every((k) =>
      utc(v[k]),
    ) &&
    v.verification === 'frozen_source_gate' &&
    micros(v.covered_from as string) <= micros(v.covered_through as string) &&
    micros(v.available_at as string) <= micros(v.recorded_at as string) &&
    micros(v.valid_until as string) <= micros(v.covered_through as string)
  );
}
function phaseCounts(v: unknown): v is CorporatePhaseCounts {
  return (
    object(v) &&
    exact(v, ['record', 'accrue', 'pay', 'split']) &&
    ['record', 'accrue', 'pay', 'split'].every((k) => count(v[k])) &&
    (v.pay as number) <= (v.accrue as number) &&
    (v.accrue as number) <= (v.record as number)
  );
}
function phase(v: unknown): v is CorporatePublicPhase {
  return (
    object(v) &&
    exact(v, [
      'fact_reference',
      'revision',
      'action_reference',
      'phase',
      'terms_fingerprint',
      'receipt_reference',
      'effective_at',
      'processed_at',
    ]) &&
    ['fact_reference', 'action_reference', 'terms_fingerprint', 'receipt_reference'].every((k) =>
      hash(v[k]),
    ) &&
    positive(v.revision) &&
    ['record', 'accrue', 'pay', 'split'].includes(String(v.phase)) &&
    utc(v.effective_at) &&
    utc(v.processed_at) &&
    micros(v.effective_at) <= micros(v.processed_at)
  );
}
function result(v: unknown, e: CorporateTransitionEvidence): v is CorporateResult {
  const source = e.source_projection,
    ready = e.assessment.startsWith('ready_');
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
      'receipt',
      'phase_counts',
      'latest_phase',
      'remaining_phase_count',
      'phases_fingerprint',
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
    (v.status === 'verified') !== e.assessment.endsWith('_verified') ||
    !nullable(v.source_event_id, positive) ||
    (v.source_event_id !== null && v.source_event_id !== source.id) ||
    !nullable(v.outcome, (x) => x === 'check_progress' || x === 'check_ready') ||
    !nullable(v.source_checked_at, utc) ||
    !nullable(v.checked_revision, count) ||
    !nullable(v.reference_change, (x) => ['first', 'changed', 'unchanged'].includes(String(x))) ||
    !nullable(v.receipt, receipt) ||
    !nullable(v.phase_counts, phaseCounts) ||
    !nullable(v.latest_phase, phase) ||
    !nullable(v.remaining_phase_count, count) ||
    !nullable(v.phases_fingerprint, hash) ||
    !nullable(v.head_fingerprint, hash) ||
    !nullable(v.prefix_fingerprint, hash) ||
    v.verification !== 'captured_check_frozen_inputs_and_replayed_phases'
  )
    return false;
  const anchors = [
    v.outcome,
    v.source_checked_at,
    v.checked_revision,
    v.reference_change,
    v.receipt,
    v.phase_counts,
    v.remaining_phase_count,
    v.phases_fingerprint,
    v.head_fingerprint,
    v.prefix_fingerprint,
  ];
  if (v.status === 'unverified') return [...anchors, v.latest_phase].every((x) => x === null);
  if (v.source_event_id === null || anchors.some((x) => x === null)) return false;
  const r = v.receipt as CorporatePublicReceipt,
    checked = v.source_checked_at as string,
    revision = v.checked_revision as number,
    counts = v.phase_counts as CorporatePhaseCounts,
    latest = v.latest_phase as CorporatePublicPhase | null,
    total = Object.values(counts).reduce((a, b) => a + b, 0),
    legacy = e.legacy_check;
  return (
    Number.isSafeInteger(total) &&
    (total === 0) === (latest === null) &&
    total <= revision &&
    (v.outcome === 'check_ready') === (v.remaining_phase_count === 0) &&
    v.outcome === (ready ? 'check_ready' : 'check_progress') &&
    micros(r.covered_from) <= micros(checked) &&
    micros(checked) <= micros(r.covered_through) &&
    micros(r.recorded_at) <= micros(checked) &&
    micros(checked) < micros(r.valid_until) &&
    (latest === null ||
      (latest.revision <= revision &&
        micros(latest.processed_at) <= micros(checked) &&
        counts[latest.phase] > 0)) &&
    revision === source.head_revision &&
    revision === source.after.last_seen_revision &&
    source.after.last_checked_at !== null &&
    sameCorporateClock(checked, source.after.last_checked_at) &&
    v.head_fingerprint === source.head_fingerprint &&
    r.input_hash === source.after.last_input_hash &&
    v.reference_change === corporateReferenceChange(source) &&
    source.after.reason_code === null &&
    (e.fault === null ||
      ((ready
        ? micros(checked) > micros(e.fault.occurred_at)
        : micros(checked) >= micros(e.fault.occurred_at)) &&
        [e.fault.head_revision, e.fault.checked_revision].every(
          (x) => x === null || revision >= x,
        ))) &&
    (legacy === null ||
      ((ready
        ? micros(checked) > micros(legacy.source_checked_at ?? legacy.reference_at)
        : micros(checked) >= micros(legacy.source_checked_at ?? legacy.reference_at)) &&
        (legacy.checked_revision === null || revision >= legacy.checked_revision)))
  );
}
export function validCorporateTransitionRow(
  v: Record<string, unknown>,
  scope: AlertScope,
): boolean {
  const s = v.snapshot,
    b = v.binding;
  if (
    !object(s) ||
    !object(b) ||
    !exact(s, ['contract', 'corporate_transition']) ||
    s.contract !== 'platform-corporate-transition/v1' ||
    !object(s.corporate_transition)
  )
    return false;
  const e = s.corporate_transition;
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
    !validCorporateProjection(e.source_projection) ||
    !utc(e.capture_started_at) ||
    !hash(e.source_fingerprint) ||
    !nullable(e.basis_event_id, hash) ||
    e.basis_event_id === v.event_id ||
    ![
      'waiting',
      'fault',
      'continuing',
      'progress_verified',
      'progress_unverified',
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
    assessment = e.assessment as CorporateAssessment,
    withResult = [
      'progress_verified',
      'progress_unverified',
      'ready_verified',
      'ready_unverified',
    ].includes(assessment),
    ready = assessment.startsWith('ready_');
  if (
    scope !== 'fixture' ||
    b.source_scope !== scope ||
    b.source_type !== 'task' ||
    b.source_key !== 'corporate_action' ||
    b.source_id !== source.subject_reference ||
    b.instrument_id !== source.identity.instrument_id ||
    v.state !== corporateTransitionState(e as CorporateTransitionEvidence) ||
    micros(e.capture_started_at) > micros(source.captured_at) ||
    micros(source.captured_at) > micros(v.detected_at as string) ||
    (row.last_checked_at === null
      ? v.source_occurred_at !== null
      : !utc(v.source_occurred_at) ||
        !sameCorporateClock(v.source_occurred_at, row.last_checked_at)) ||
    !fault(e.fault, source, v.detected_at as string) ||
    !legacyCheck(e.legacy_check, v.detected_at as string) ||
    (e.fault !== null && e.fault.platform_event_id === v.event_id) ||
    (e.legacy_check !== null && e.legacy_check.platform_event_id === v.event_id) ||
    (v.version === 1 &&
      (e.basis_event_id !== null ||
        e.legacy_check !== null ||
        ![
          'waiting',
          'fault',
          'progress_verified',
          'progress_unverified',
          'source_unverified',
        ].includes(assessment) ||
        (e.fault !== null &&
          (e.fault.origin !== 'source' || e.fault.source_event_id !== source.id))))
  )
    return false;
  if (
    (e.result !== null) !== withResult ||
    (assessment === 'fault' &&
      (e.fault === null ||
        !actualFault(row) ||
        e.fault.origin !== 'source' ||
        e.fault.source_event_id !== source.id)) ||
    (['waiting', 'continuing'].includes(assessment) &&
      (!corporateNormalWait(row) || (assessment === 'waiting') !== (e.fault === null))) ||
    (withResult && row.status !== (ready ? 'ready' : 'waiting'))
  )
    return false;
  return !withResult || result(e.result, e as CorporateTransitionEvidence);
}
