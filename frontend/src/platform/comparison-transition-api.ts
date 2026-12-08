import type { AlertScope } from './alerts-api';

export const COMPARISON_WAIT_REASONS = [
  'COMPARISON_EVIDENCE_MISSING',
  'COMPARISON_CALENDAR_COVERAGE',
  'COMPARISON_CALENDAR_UNAPPROVED',
  'COMPARISON_NO_COMPLETED_SESSION',
] as const;
export const COMPARISON_REASONS = [
  'COMPARISON_EVIDENCE_MISSING',
  'COMPARISON_CALENDAR_COVERAGE',
  'COMPARISON_CALENDAR_UNAPPROVED',
  'COMPARISON_NO_COMPLETED_SESSION',
  'COMPARISON_INCOMPLETE',
  'COMPARISON_PROVIDER_UNAVAILABLE',
  'COMPARISON_PROVIDER_STORAGE_UNAVAILABLE',
  'COMPARISON_ACTION_TERMS_CHANGED',
  'COMPARISON_AMOUNT_INVALID',
  'COMPARISON_ARTIFACT_MISMATCH',
  'COMPARISON_CALENDAR_CHANGED',
  'COMPARISON_CALENDAR_PROOF_INVALID',
  'COMPARISON_CALENDAR_TOO_LARGE',
  'COMPARISON_CLOCK_INVALID',
  'COMPARISON_CLOCK_REGRESSED',
  'COMPARISON_CLOSE_MISMATCH',
  'COMPARISON_DATABASE_MISMATCH',
  'COMPARISON_FAILED',
  'COMPARISON_HASH_INVALID',
  'COMPARISON_HEAD_INVALID',
  'COMPARISON_HEAD_REGRESSED',
  'COMPARISON_HISTORICAL_FACTS_CHANGED',
  'COMPARISON_IDENTITY_INVALID',
  'COMPARISON_INPUT_INVALID',
  'COMPARISON_JOB_NOT_FOUND',
  'COMPARISON_JOB_REFERENCE_INVALID',
  'COMPARISON_JOB_STATE_INVALID',
  'COMPARISON_PAYLOAD_HASH_INVALID',
  'COMPARISON_POINT_CALENDAR_INVALID',
  'COMPARISON_POINT_ORDER_INVALID',
  'COMPARISON_PREFIX_CONFLICT',
  'COMPARISON_PREFIX_REGRESSED',
  'COMPARISON_PRICE_CORRUPT',
  'COMPARISON_PRICE_MISMATCH',
  'COMPARISON_PRICE_REQUIRED',
  'COMPARISON_PROGRESS_INVALID',
  'COMPARISON_RANGE_ENDPOINT_INVALID',
  'COMPARISON_REFERENCE_FROM_FUTURE',
  'COMPARISON_REFERENCE_INVALID',
  'COMPARISON_REFERENCE_TIME_INVALID',
  'COMPARISON_REPORT_INVALID',
  'COMPARISON_REPORT_NOT_FOUND',
  'COMPARISON_RUNTIME_UNAVAILABLE',
  'COMPARISON_VALUATION_BLOCK_INVALID',
  'COMPARISON_VALUATION_BLOCKED',
  'COMPARISON_WATERMARK_EXCEEDED',
  'COMPARISON_WATERMARK_INVALID',
  'COMPARISON_WATERMARK_REGRESSED',
  'BENCHMARK_PAIR_INVALID',
  'FIXTURE_IDENTITY_REQUIRED',
  'FIXTURE_TEST_DATABASE_REQUIRED',
  'ACCOUNT_NOT_FOUND',
  'ACCOUNT_HISTORY_INVALID',
  'ACCOUNT_INTEGRITY_ISSUE',
  'PROJECTION_MISMATCH',
  'FACT_COMMAND_MISMATCH',
  'COMPARISON_REASON_UNRECOGNIZED',
] as const;
export type ComparisonReason = (typeof COMPARISON_REASONS)[number];
export type ComparisonAssessment =
  | 'waiting'
  | 'fault'
  | 'continuing'
  | 'incomplete_verified'
  | 'incomplete_unverified'
  | 'ready_verified'
  | 'ready_unverified'
  | 'source_unverified';
export type ComparisonIdentity = {
  account_id: string;
  instrument_id: string;
  currency: string;
  data_mode: 'fixture';
  binding_fingerprint: string;
};
export type ComparisonSide = {
  head_revision: number;
  head_fingerprint: string;
  valuation_sequence: number;
  valuation_fingerprint: string | null;
};
export type ComparisonVerifiedSide = ComparisonSide & { prefix_fingerprint: string };
export type ComparisonJob = {
  status: 'waiting' | 'ready' | 'incomplete' | 'blocked' | 'unknown';
  reason_code: ComparisonReason | null;
  last_strategy_revision: number | null;
  last_benchmark_revision: number | null;
  last_strategy_valuation_sequence: number | null;
  last_benchmark_valuation_sequence: number | null;
  last_input_hash: string | null;
  last_report_id: string | null;
  last_checked_at: string | null;
  next_check_at: string;
};
export type ComparisonProjection = {
  contract: 'platform-comparison-projection/v1';
  id: number;
  source_relation: 'comparison_jobs';
  subject_reference: string;
  captured_at: string;
  operation: 'insert' | 'update';
  identity: ComparisonIdentity;
  strategy: ComparisonSide;
  benchmark: ComparisonSide;
  before: ComparisonJob | null;
  after: ComparisonJob;
};
export type ComparisonFault = {
  origin: 'source' | 'sample';
  source_event_id: number | null;
  platform_event_id: string | null;
  status: 'blocked' | 'incomplete' | 'sampled_notice';
  reason_code: ComparisonReason | 'COMPARISON_CHECK_BLOCKED';
  occurred_at: string;
  strategy_revision: number | null;
  benchmark_revision: number | null;
  strategy_valuation_sequence: number | null;
  benchmark_valuation_sequence: number | null;
};
export type ComparisonLegacyCheck = {
  platform_event_id: string;
  verification: 'verified' | 'unverified';
  reason_code: 'COMPARISON_REFERENCE_VERIFIED' | 'COMPARISON_RECOVERY_UNVERIFIED';
  reference_kind: 'source_check' | 'platform_observation';
  reference_at: string;
  record_fingerprint: string;
  source_checked_at: string | null;
  next_check_at: string | null;
  checked_strategy_revision: number | null;
  checked_benchmark_revision: number | null;
  checked_strategy_valuation_sequence: number | null;
  checked_benchmark_valuation_sequence: number | null;
  report_id: string | null;
};
export type ComparisonPublicReport = {
  report_id: string;
  sequence: number;
  status: 'complete' | 'incomplete';
  strategy_revision: number;
  benchmark_revision: number;
  strategy_valuation_sequence: number;
  benchmark_valuation_sequence: number;
  input_hash: string;
  manifest_hash: string;
  payload_hash: string;
  start_at: string;
  end_at: string;
  known_at: string;
  recorded_at: string;
};
export type ComparisonPointCounts = {
  complete: number;
  missing: number;
  incomplete: number;
  invalid: number;
};
export type ComparisonQuality = {
  point_count: number;
  comparable_points: number;
  strategy: ComparisonPointCounts;
  benchmark: ComparisonPointCounts;
  price_mismatch_points: number;
};
export type ComparisonResult = {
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
  outcome: 'complete_report' | 'incomplete_report' | null;
  source_checked_at: string | null;
  reference_change: 'first' | 'changed' | 'unchanged' | null;
  strategy: ComparisonVerifiedSide | null;
  benchmark: ComparisonVerifiedSide | null;
  report: ComparisonPublicReport | null;
  quality: ComparisonQuality | null;
  verification: 'captured_check_reproduced_comparison_and_valuations';
};
export type ComparisonTransitionEvidence = {
  source_projection: ComparisonProjection;
  capture_started_at: string;
  source_fingerprint: string;
  basis_event_id: string | null;
  assessment: ComparisonAssessment;
  fault: ComparisonFault | null;
  legacy_check: ComparisonLegacyCheck | null;
  historical: boolean;
  result: ComparisonResult | null;
};
export type ComparisonTransitionSnapshot = {
  contract: 'platform-comparison-transition/v1';
  comparison_transition: ComparisonTransitionEvidence;
  task?: never;
  scan?: never;
  monitor?: never;
  valuation?: never;
  corporate?: never;
  comparison?: never;
  task_transition?: never;
  confirmation_transition?: never;
  valuation_transition?: never;
  corporate_transition?: never;
};
const sides = ['strategy', 'benchmark'] as const,
  dimensions = ['revision', 'valuation_sequence'] as const;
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
const nullable = (v: unknown, check: (x: unknown) => boolean) => v === null || check(v);
const reason = (v: unknown) => v === null || COMPARISON_REASONS.includes(v as ComparisonReason);
const utc = (v: unknown): v is string =>
  typeof v === 'string' &&
  /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(v) &&
  !v.startsWith('0000') &&
  Number.isFinite(Date.parse(v)) &&
  new Date(v.slice(0, 19) + 'Z').toISOString().slice(0, 19) === v.slice(0, 19);
const micros = (v: string) =>
  BigInt(Date.parse(v)) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
export const sameComparisonClock = (a: string, b: string) => micros(a) === micros(b);
const identityKeys = [
  'account_id',
  'instrument_id',
  'currency',
  'data_mode',
  'binding_fingerprint',
];
export const sameComparisonIdentity = (a: ComparisonIdentity, b: ComparisonIdentity) =>
  identityKeys.every((k) => a[k as keyof ComparisonIdentity] === b[k as keyof ComparisonIdentity]);
export function sameComparisonJob(a: ComparisonJob, b: ComparisonJob) {
  return Object.keys(a).every((k) => {
    const x = a[k as keyof ComparisonJob],
      y = b[k as keyof ComparisonJob];
    return ['last_checked_at', 'next_check_at'].includes(k) &&
      typeof x === 'string' &&
      typeof y === 'string'
      ? sameComparisonClock(x, y)
      : x === y;
  });
}
function identity(v: unknown): v is ComparisonIdentity {
  return (
    object(v) &&
    exact(v, identityKeys) &&
    uuid(v.account_id) &&
    typeof v.instrument_id === 'string' &&
    /^TEST:[A-Za-z0-9._-]{1,47}$/.test(v.instrument_id) &&
    typeof v.currency === 'string' &&
    /^[A-Z]{3,8}$/.test(v.currency) &&
    v.data_mode === 'fixture' &&
    hash(v.binding_fingerprint)
  );
}
function side(v: unknown, verified = false): v is ComparisonSide {
  return (
    object(v) &&
    exact(v, [
      'head_revision',
      'head_fingerprint',
      'valuation_sequence',
      'valuation_fingerprint',
      ...(verified ? ['prefix_fingerprint'] : []),
    ]) &&
    count(v.head_revision) &&
    hash(v.head_fingerprint) &&
    count(v.valuation_sequence) &&
    nullable(v.valuation_fingerprint, hash) &&
    (v.valuation_sequence === 0) === (v.valuation_fingerprint === null) &&
    (!verified || hash(v.prefix_fingerprint))
  );
}
function job(v: unknown): v is ComparisonJob {
  if (
    !object(v) ||
    !exact(v, [
      'status',
      'reason_code',
      'last_strategy_revision',
      'last_benchmark_revision',
      'last_strategy_valuation_sequence',
      'last_benchmark_valuation_sequence',
      'last_input_hash',
      'last_report_id',
      'last_checked_at',
      'next_check_at',
    ]) ||
    !['waiting', 'ready', 'incomplete', 'blocked', 'unknown'].includes(String(v.status)) ||
    !reason(v.reason_code) ||
    ![
      'last_strategy_revision',
      'last_benchmark_revision',
      'last_strategy_valuation_sequence',
      'last_benchmark_valuation_sequence',
    ].every((k) => nullable(v[k], count)) ||
    !nullable(v.last_input_hash, hash) ||
    !nullable(v.last_report_id, hash) ||
    !nullable(v.last_checked_at, utc) ||
    !utc(v.next_check_at)
  )
    return false;
  const progress = sides.flatMap((s) => dimensions.map((f) => v['last_' + s + '_' + f]));
  if (v.last_checked_at === null) {
    if (
      v.status !== 'waiting' ||
      [...progress, v.reason_code, v.last_input_hash, v.last_report_id].some((x) => x !== null)
    )
      return false;
  } else if (
    progress.some((x) => x === null) ||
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
export function validComparisonProjection(v: unknown): v is ComparisonProjection {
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
      'strategy',
      'benchmark',
      'before',
      'after',
    ]) ||
    v.contract !== 'platform-comparison-projection/v1' ||
    !positive(v.id) ||
    v.source_relation !== 'comparison_jobs' ||
    !hash(v.subject_reference) ||
    !utc(v.captured_at) ||
    !['insert', 'update'].includes(String(v.operation)) ||
    (v.before === null) !== (v.operation === 'insert') ||
    !identity(v.identity) ||
    !side(v.strategy) ||
    !side(v.benchmark) ||
    !job(v.after) ||
    (v.before !== null && !job(v.before))
  )
    return false;
  const before = v.before as ComparisonJob | null,
    after = v.after;
  if (before && sameComparisonJob(before, after)) return false;
  for (const row of [before, after]) {
    if (row === null) continue;
    if (row.last_checked_at !== null && micros(row.last_checked_at) > micros(v.captured_at))
      return false;
    for (const role of sides) {
      const witness = v[role] as ComparisonSide;
      for (const f of dimensions) {
        const seen = row[('last_' + role + '_' + f) as keyof ComparisonJob] as number | null,
          ceiling = f === 'revision' ? witness.head_revision : witness.valuation_sequence;
        if (seen !== null && (seen > ceiling || (row === after && seen !== ceiling))) return false;
      }
    }
  }
  if (before?.last_checked_at !== null && before?.last_checked_at !== undefined) {
    if (
      after.last_checked_at === null ||
      micros(after.last_checked_at) < micros(before.last_checked_at)
    )
      return false;
    for (const role of sides)
      for (const f of dimensions)
        if (
          (after[('last_' + role + '_' + f) as keyof ComparisonJob] as number) <
          (before[('last_' + role + '_' + f) as keyof ComparisonJob] as number)
        )
          return false;
  }
  return true;
}
export const comparisonNormalWait = (r: ComparisonJob) =>
  (r.status === 'waiting' && r.reason_code === null) ||
  (r.status === 'blocked' &&
    COMPARISON_WAIT_REASONS.includes(r.reason_code as (typeof COMPARISON_WAIT_REASONS)[number]));
const actualFault = (r: ComparisonJob) =>
  r.status === 'blocked' &&
  r.reason_code !== null &&
  !COMPARISON_WAIT_REASONS.includes(r.reason_code as (typeof COMPARISON_WAIT_REASONS)[number]) &&
  !['COMPARISON_INCOMPLETE', 'COMPARISON_REASON_UNRECOGNIZED'].includes(r.reason_code);
export const comparisonReferenceChange = (s: ComparisonProjection) =>
  s.before?.last_report_id == null
    ? 'first'
    : s.before.last_report_id === s.after.last_report_id
      ? 'unchanged'
      : 'changed';
export const comparisonTransitionState = (
  e: Pick<ComparisonTransitionEvidence, 'assessment' | 'fault'>,
) =>
  (
    ({
      waiting: 'waiting',
      fault: 'open',
      continuing: 'waiting',
      incomplete_verified: 'waiting',
      incomplete_unverified: 'unverified',
      ready_verified: e.fault === null ? 'closed' : 'recovered',
      ready_unverified: 'unverified',
      source_unverified: 'unverified',
    }) as const
  )[e.assessment];
export const comparisonAssessmentText = (e: ComparisonTransitionEvidence) =>
  ({
    waiting: '比较依据待齐，未记为故障',
    fault: '当时比较检查需处理',
    continuing: '后续仍待依据，原故障保留',
    incomplete_verified: '原不完整结果已复现，未证明恢复',
    incomplete_unverified: '不完整结果尚未通过核验',
    ready_verified: e.fault === null ? '该次完整比较已核对' : '原故障后的完整比较已核对',
    ready_unverified: '检查已就绪，比较依据未通过核验',
    source_unverified: '来源状态尚未核验',
  })[e.assessment];
function fault(v: unknown, s: ComparisonProjection, detected: string): v is ComparisonFault | null {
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
      'strategy_revision',
      'benchmark_revision',
      'strategy_valuation_sequence',
      'benchmark_valuation_sequence',
    ]) ||
    !['source', 'sample'].includes(String(v.origin)) ||
    !nullable(v.source_event_id, positive) ||
    !nullable(v.platform_event_id, hash) ||
    (v.origin === 'source') !== (v.source_event_id !== null) ||
    (v.origin === 'sample') !== (v.platform_event_id !== null) ||
    (v.origin === 'sample') !== (v.status === 'sampled_notice') ||
    (v.origin === 'sample') !== (v.reason_code === 'COMPARISON_CHECK_BLOCKED') ||
    !['blocked', 'incomplete', 'sampled_notice'].includes(String(v.status)) ||
    !(
      v.reason_code === 'COMPARISON_CHECK_BLOCKED' ||
      (v.reason_code !== null && reason(v.reason_code))
    ) ||
    !utc(v.occurred_at) ||
    micros(v.occurred_at) > micros(detected) ||
    !sides.every((role) => dimensions.every((f) => nullable(v[role + '_' + f], count))) ||
    (v.source_event_id !== null && (v.source_event_id as number) > s.id)
  )
    return false;
  if (
    v.origin === 'source' &&
    (v.status !== 'blocked' ||
      sides.some((role) => dimensions.some((f) => v[role + '_' + f] === null)) ||
      COMPARISON_WAIT_REASONS.includes(v.reason_code as (typeof COMPARISON_WAIT_REASONS)[number]) ||
      ['COMPARISON_INCOMPLETE', 'COMPARISON_REASON_UNRECOGNIZED'].includes(String(v.reason_code)))
  )
    return false;
  return (
    v.source_event_id !== s.id ||
    (v.status === s.after.status &&
      v.reason_code === s.after.reason_code &&
      s.after.last_checked_at !== null &&
      sameComparisonClock(v.occurred_at, s.after.last_checked_at) &&
      sides.every((role) =>
        dimensions.every(
          (f) => v[role + '_' + f] === s.after[('last_' + role + '_' + f) as keyof ComparisonJob],
        ),
      ))
  );
}
function legacy(v: unknown, detected: string): v is ComparisonLegacyCheck | null {
  if (v === null) return true;
  const progress = sides.flatMap((s) => dimensions.map((f) => 'checked_' + s + '_' + f));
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
      ...progress,
      'report_id',
    ]) ||
    !hash(v.platform_event_id) ||
    !['verified', 'unverified'].includes(String(v.verification)) ||
    !['COMPARISON_REFERENCE_VERIFIED', 'COMPARISON_RECOVERY_UNVERIFIED'].includes(
      String(v.reason_code),
    ) ||
    !['source_check', 'platform_observation'].includes(String(v.reference_kind)) ||
    !utc(v.reference_at) ||
    micros(v.reference_at) > micros(detected) ||
    !hash(v.record_fingerprint) ||
    !nullable(v.source_checked_at, utc) ||
    !nullable(v.next_check_at, utc) ||
    !nullable(v.report_id, hash) ||
    !progress.every((k) => nullable(v[k], count))
  )
    return false;
  const anchors = [v.source_checked_at, v.next_check_at, v.report_id, ...progress.map((k) => v[k])];
  return v.verification === 'verified'
    ? v.reason_code === 'COMPARISON_REFERENCE_VERIFIED' &&
        anchors.every((x) => x !== null) &&
        micros(v.reference_at) < micros(v.source_checked_at as string) &&
        micros(v.source_checked_at as string) < micros(v.next_check_at as string) &&
        micros(v.source_checked_at as string) <= micros(detected)
    : v.reason_code === 'COMPARISON_RECOVERY_UNVERIFIED' &&
        v.reference_kind === 'platform_observation' &&
        anchors.every((x) => x === null);
}
function report(v: unknown): v is ComparisonPublicReport {
  return (
    object(v) &&
    exact(v, [
      'report_id',
      'sequence',
      'status',
      'strategy_revision',
      'benchmark_revision',
      'strategy_valuation_sequence',
      'benchmark_valuation_sequence',
      'input_hash',
      'manifest_hash',
      'payload_hash',
      'start_at',
      'end_at',
      'known_at',
      'recorded_at',
    ]) &&
    ['report_id', 'input_hash', 'manifest_hash', 'payload_hash'].every((k) => hash(v[k])) &&
    positive(v.sequence) &&
    ['complete', 'incomplete'].includes(String(v.status)) &&
    sides.every((s) => dimensions.every((f) => count(v[s + '_' + f]))) &&
    ['start_at', 'end_at', 'known_at', 'recorded_at'].every((k) => utc(v[k])) &&
    micros(v.start_at as string) < micros(v.end_at as string) &&
    micros(v.end_at as string) <= micros(v.known_at as string) &&
    micros(v.known_at as string) <= micros(v.recorded_at as string)
  );
}
function quality(v: unknown): v is ComparisonQuality {
  const keys = ['complete', 'missing', 'incomplete', 'invalid'];
  if (
    !object(v) ||
    !exact(v, [
      'point_count',
      'comparable_points',
      'strategy',
      'benchmark',
      'price_mismatch_points',
    ]) ||
    !count(v.point_count) ||
    v.point_count < 2 ||
    !positive(v.comparable_points) ||
    v.comparable_points > v.point_count ||
    !count(v.price_mismatch_points) ||
    v.price_mismatch_points > v.point_count - v.comparable_points
  )
    return false;
  const bounded = sides.every((s) => {
    const x = v[s];
    return (
      object(x) &&
      exact(x, keys) &&
      keys.every((k) => count(x[k])) &&
      keys.reduce((sum, k) => sum + (x[k] as number), 0) === v.point_count &&
      (x.complete as number) >= (v.comparable_points as number)
    );
  });
  if (!bounded) return false;
  const left = v.strategy as ComparisonPointCounts,
    right = v.benchmark as ComparisonPointCounts;
  return (
    v.comparable_points + v.price_mismatch_points >= left.complete + right.complete - v.point_count
  );
}
function result(v: unknown, e: ComparisonTransitionEvidence): v is ComparisonResult {
  const s = e.source_projection,
    complete = e.assessment.startsWith('ready_');
  if (
    !object(v) ||
    !exact(v, [
      'status',
      'reason',
      'source_event_id',
      'outcome',
      'source_checked_at',
      'reference_change',
      'strategy',
      'benchmark',
      'report',
      'quality',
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
    (v.source_event_id !== null && v.source_event_id !== s.id) ||
    !nullable(v.outcome, (x) => x === 'complete_report' || x === 'incomplete_report') ||
    !nullable(v.source_checked_at, utc) ||
    !nullable(v.reference_change, (x) => ['first', 'changed', 'unchanged'].includes(String(x))) ||
    !sides.every((role) => nullable(v[role], (x) => side(x, true))) ||
    !nullable(v.report, report) ||
    !nullable(v.quality, quality) ||
    v.verification !== 'captured_check_reproduced_comparison_and_valuations'
  )
    return false;
  const anchors = [
    v.outcome,
    v.source_checked_at,
    v.reference_change,
    v.strategy,
    v.benchmark,
    v.report,
    v.quality,
  ];
  if (v.status === 'unverified') return anchors.every((x) => x === null);
  if (v.source_event_id === null || anchors.some((x) => x === null)) return false;
  const r = v.report as ComparisonPublicReport,
    q = v.quality as ComparisonQuality,
    at = v.source_checked_at as string;
  if (
    (r.status === 'complete') !== complete ||
    (q.comparable_points === q.point_count) !== complete ||
    v.outcome !== (complete ? 'complete_report' : 'incomplete_report') ||
    micros(r.recorded_at) > micros(at) ||
    s.after.last_checked_at === null ||
    !sameComparisonClock(at, s.after.last_checked_at) ||
    r.report_id !== s.after.last_report_id ||
    r.input_hash !== s.after.last_input_hash ||
    v.reference_change !== comparisonReferenceChange(s) ||
    s.after.reason_code !== (complete ? null : 'COMPARISON_INCOMPLETE')
  )
    return false;
  for (const role of sides) {
    const p = v[role] as ComparisonVerifiedSide,
      w = s[role];
    if (
      Object.keys(w).some((k) => p[k as keyof ComparisonSide] !== w[k as keyof ComparisonSide]) ||
      r[(role + '_revision') as keyof ComparisonPublicReport] !== p.head_revision ||
      r[(role + '_valuation_sequence') as keyof ComparisonPublicReport] !== p.valuation_sequence
    )
      return false;
    for (const f of dimensions) {
      const value = f === 'revision' ? p.head_revision : p.valuation_sequence,
        minimum = e.fault?.[(role + '_' + f) as keyof ComparisonFault],
        old = e.legacy_check?.[('checked_' + role + '_' + f) as keyof ComparisonLegacyCheck];
      if (
        (typeof minimum === 'number' && value < minimum) ||
        (typeof old === 'number' && value < old)
      )
        return false;
    }
  }
  for (const prior of [
    e.fault?.occurred_at,
    e.legacy_check?.source_checked_at ?? e.legacy_check?.reference_at,
  ])
    if (prior && (micros(at) < micros(prior) || (complete && sameComparisonClock(at, prior))))
      return false;
  return true;
}
export function validComparisonTransitionRow(
  v: Record<string, unknown>,
  scope: AlertScope,
): boolean {
  const snapshot = v.snapshot,
    b = v.binding;
  if (
    !object(snapshot) ||
    !object(b) ||
    !exact(snapshot, ['contract', 'comparison_transition']) ||
    snapshot.contract !== 'platform-comparison-transition/v1' ||
    !object(snapshot.comparison_transition)
  )
    return false;
  const e = snapshot.comparison_transition;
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
    !validComparisonProjection(e.source_projection) ||
    !utc(e.capture_started_at) ||
    !hash(e.source_fingerprint) ||
    !nullable(e.basis_event_id, hash) ||
    e.basis_event_id === v.event_id ||
    ![
      'waiting',
      'fault',
      'continuing',
      'incomplete_verified',
      'incomplete_unverified',
      'ready_verified',
      'ready_unverified',
      'source_unverified',
    ].includes(String(e.assessment)) ||
    typeof e.historical !== 'boolean' ||
    e.historical !== v.history_terminal
  )
    return false;
  const s = e.source_projection,
    r = s.after,
    a = e.assessment as ComparisonAssessment,
    withResult = a.startsWith('ready_') || a.startsWith('incomplete_'),
    complete = a.startsWith('ready_');
  if (
    scope !== 'fixture' ||
    b.source_scope !== scope ||
    b.source_type !== 'task' ||
    b.source_key !== 'account_comparison' ||
    b.source_id !== s.subject_reference ||
    b.instrument_id !== s.identity.instrument_id ||
    v.state !== comparisonTransitionState(e as ComparisonTransitionEvidence) ||
    micros(e.capture_started_at) > micros(s.captured_at) ||
    micros(s.captured_at) > micros(v.detected_at as string) ||
    (r.last_checked_at === null
      ? v.source_occurred_at !== null
      : !utc(v.source_occurred_at) ||
        !sameComparisonClock(v.source_occurred_at, r.last_checked_at)) ||
    !fault(e.fault, s, v.detected_at as string) ||
    !legacy(e.legacy_check, v.detected_at as string) ||
    (e.fault !== null && e.fault.platform_event_id === v.event_id) ||
    (e.legacy_check !== null && e.legacy_check.platform_event_id === v.event_id) ||
    (v.version === 1 &&
      (e.basis_event_id !== null ||
        e.legacy_check !== null ||
        ![
          'waiting',
          'fault',
          'incomplete_verified',
          'incomplete_unverified',
          'source_unverified',
        ].includes(a) ||
        (e.fault !== null && (e.fault.origin !== 'source' || e.fault.source_event_id !== s.id))))
  )
    return false;
  if (
    (e.result !== null) !== withResult ||
    (a === 'fault' &&
      (e.fault === null ||
        !actualFault(r) ||
        e.fault.origin !== 'source' ||
        e.fault.source_event_id !== s.id)) ||
    (['waiting', 'continuing'].includes(a) &&
      (!comparisonNormalWait(r) || (a === 'waiting') !== (e.fault === null))) ||
    (withResult && r.status !== (complete ? 'ready' : 'incomplete'))
  )
    return false;
  return !withResult || result(e.result, e as ComparisonTransitionEvidence);
}
export function comparisonSourceProgress(next: ComparisonProjection, old: ComparisonProjection) {
  return sides.every((role) => {
    const a = next[role],
      b = old[role];
    return (
      a.head_revision >= b.head_revision &&
      a.valuation_sequence >= b.valuation_sequence &&
      (a.head_revision !== b.head_revision || a.head_fingerprint === b.head_fingerprint) &&
      (a.valuation_sequence !== b.valuation_sequence ||
        a.valuation_fingerprint === b.valuation_fingerprint)
    );
  });
}
export function comparisonProofProgress(
  next: ComparisonTransitionEvidence,
  old: ComparisonTransitionEvidence,
) {
  const a = next.result,
    b = old.result;
  if (a?.status !== 'verified' || b?.status !== 'verified') return true;
  return sides.every((role) => {
    const x = a[role]!,
      y = b[role]!;
    return (
      x.head_revision >= y.head_revision &&
      x.valuation_sequence >= y.valuation_sequence &&
      (x.head_revision !== y.head_revision ||
        (x.head_fingerprint === y.head_fingerprint &&
          x.prefix_fingerprint === y.prefix_fingerprint)) &&
      (x.valuation_sequence !== y.valuation_sequence ||
        x.valuation_fingerprint === y.valuation_fingerprint)
    );
  });
}
function canonical(v: unknown): string {
  if (Array.isArray(v)) return '[' + v.map(canonical).join(',') + ']';
  if (object(v))
    return (
      '{' +
      Object.keys(v)
        .sort()
        .map((k) => JSON.stringify(k) + ':' + canonical(v[k]))
        .join(',') +
      '}'
    );
  return JSON.stringify(v);
}
export function sameComparisonReport(a: ComparisonResult, b: ComparisonResult) {
  const x = a.report,
    y = b.report;
  const sameReport =
    x === null || y === null
      ? x === y
      : Object.keys(x).every((k) =>
          ['start_at', 'end_at', 'known_at', 'recorded_at'].includes(k)
            ? sameComparisonClock(x[k as 'start_at'], y[k as 'start_at'])
            : x[k as keyof ComparisonPublicReport] === y[k as keyof ComparisonPublicReport],
        );
  return sameReport && canonical(a.quality) === canonical(b.quality);
}
