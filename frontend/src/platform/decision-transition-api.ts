import type { AlertScope } from './alerts-api';
import {
  DECISION_ACTIVE,
  DECISION_TERMINAL,
  DECISION_ERROR_REASONS,
  DECISION_WAIT_REASONS,
  DECISION_REASONS,
  NO_TRADE_REASONS,
  type DecisionReason,
  type DecisionAssessment,
  type DecisionIdentity,
  type DecisionPrefix,
  type DecisionVerifiedPrefix,
  type DecisionNoTrade,
  type DecisionWindow,
  type DecisionProjection,
  type DecisionFault,
  type DecisionMissed,
  type DecisionLegacyNotice,
  type DecisionFinancialReference,
  type DecisionResult,
  type DecisionTransitionEvidence,
} from './decision-transition-contract';
export * from './decision-transition-contract';
const object = (v: unknown): v is Record<string, unknown> =>
  v !== null && typeof v === 'object' && !Array.isArray(v);
const exact = (v: Record<string, unknown>, keys: readonly string[]) =>
  Object.keys(v).length === keys.length && keys.every((k) => Object.hasOwn(v, k));
const positive = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v > 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const nullable = (v: unknown, check: (x: unknown) => boolean) => v === null || check(v);
const reason = (v: unknown) => v === null || DECISION_REASONS.includes(v as DecisionReason);
const utc = (v: unknown): v is string =>
  typeof v === 'string' &&
  /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(v) &&
  !v.startsWith('0000') &&
  Number.isFinite(Date.parse(v)) &&
  new Date(v.slice(0, 19) + 'Z').toISOString().slice(0, 19) === v.slice(0, 19);
const micros = (v: string) =>
  BigInt(Date.parse(v)) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
export const sameDecisionClock = (a: string, b: string) => micros(a) === micros(b);
const active = (v: string) => (DECISION_ACTIVE as readonly string[]).includes(v),
  terminal = (v: string) => (DECISION_TERMINAL as readonly string[]).includes(v);
const identityClocks = [
  'resume_processed_at',
  'created_at',
  'decision_close',
  'window_start',
  'window_end',
  'opens_at',
  'execution_closes_at',
] as const;
const identityKeys = [
  'account_id',
  'release_id',
  'instrument_id',
  'currency',
  'data_mode',
  'binding_fingerprint',
  'window_fingerprint',
  'resume_fingerprint',
  'resume_revision',
  ...identityClocks,
];
export function sameDecisionIdentity(a: DecisionIdentity, b: DecisionIdentity) {
  return identityKeys.every((k) =>
    (identityClocks as readonly string[]).includes(k)
      ? sameDecisionClock(
          a[k as (typeof identityClocks)[number]],
          b[k as (typeof identityClocks)[number]],
        )
      : a[k as keyof DecisionIdentity] === b[k as keyof DecisionIdentity],
  );
}
export function sameDecisionWindow(a: DecisionWindow, b: DecisionWindow) {
  return Object.keys(a).every((k) => {
    const x = a[k as keyof DecisionWindow],
      y = b[k as keyof DecisionWindow];
    return ['last_checked_at', 'next_check_at'].includes(k) &&
      typeof x === 'string' &&
      typeof y === 'string'
      ? sameDecisionClock(x, y)
      : x === y;
  });
}
function identity(v: unknown): v is DecisionIdentity {
  if (
    !object(v) ||
    !exact(v, identityKeys) ||
    !uuid(v.account_id) ||
    !uuid(v.release_id) ||
    typeof v.instrument_id !== 'string' ||
    v.instrument_id.length > 64 ||
    !/^[A-Z][A-Z0-9]{1,15}:[A-Za-z0-9][A-Za-z0-9._-]{0,46}$/.test(v.instrument_id) ||
    typeof v.currency !== 'string' ||
    !/^[A-Z]{3,8}$/.test(v.currency) ||
    (v.data_mode !== 'fixture' && v.data_mode !== 'real') ||
    v.instrument_id.startsWith('TEST:') !== (v.data_mode === 'fixture') ||
    !['binding_fingerprint', 'window_fingerprint', 'resume_fingerprint'].every((k) => hash(v[k])) ||
    !positive(v.resume_revision) ||
    !identityClocks.every((k) => utc(v[k]))
  )
    return false;
  const i = v as DecisionIdentity;
  return (
    micros(i.resume_processed_at) <= micros(i.created_at) &&
    micros(i.created_at) < micros(i.decision_close) &&
    micros(i.decision_close) <= micros(i.window_start) &&
    micros(i.window_start) < micros(i.window_end) &&
    micros(i.window_end) <= micros(i.opens_at) &&
    micros(i.opens_at) < micros(i.execution_closes_at)
  );
}
function prefix(v: unknown, verified = false): v is DecisionPrefix {
  return (
    object(v) &&
    exact(v, ['revision', 'state_fingerprint', ...(verified ? ['prefix_fingerprint'] : [])]) &&
    positive(v.revision) &&
    hash(v.state_fingerprint) &&
    (!verified || hash(v.prefix_fingerprint))
  );
}
function noTrade(v: unknown): v is DecisionNoTrade {
  return (
    object(v) &&
    exact(v, ['reference_fingerprint', 'sequence', 'account_revision', 'consumed_at']) &&
    hash(v.reference_fingerprint) &&
    positive(v.sequence) &&
    positive(v.account_revision) &&
    utc(v.consumed_at)
  );
}
function window(v: unknown): v is DecisionWindow {
  if (
    !object(v) ||
    !exact(v, [
      'status',
      'reason_code',
      'successor_reason_code',
      'last_checked_at',
      'next_check_at',
      'order_fingerprint',
    ]) ||
    ![
      'waiting',
      'waiting_input',
      'blocked',
      'submitted',
      'no_trade',
      'missed',
      'superseded',
      'unknown',
    ].includes(String(v.status)) ||
    !reason(v.reason_code) ||
    !(v.successor_reason_code === null || v.successor_reason_code === 'NEXT_COVERAGE_MISSING') ||
    !nullable(v.last_checked_at, utc) ||
    !nullable(v.next_check_at, utc) ||
    !nullable(v.order_fingerprint, hash) ||
    (v.status === 'submitted') !== (v.order_fingerprint !== null)
  )
    return false;
  if (terminal(String(v.status)) && (v.last_checked_at === null || v.next_check_at !== null))
    return false;
  if (
    active(String(v.status)) &&
    (v.next_check_at === null ||
      (v.last_checked_at !== null &&
        micros(v.next_check_at as string) <= micros(v.last_checked_at as string)) ||
      (v.last_checked_at === null && (v.status !== 'waiting' || v.reason_code !== null)))
  )
    return false;
  return (
    !(v.status === 'submitted' && v.reason_code !== null) &&
    !(
      v.status === 'no_trade' && !(NO_TRADE_REASONS as readonly unknown[]).includes(v.reason_code)
    ) &&
    !(
      v.successor_reason_code !== null &&
      !['submitted', 'no_trade', 'missed'].includes(String(v.status))
    )
  );
}
export function validDecisionProjection(v: unknown): v is DecisionProjection {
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
      'prefix',
      'no_trade',
      'before',
      'after',
    ]) ||
    v.contract !== 'platform-decision-projection/v1' ||
    !positive(v.id) ||
    v.source_relation !== 'decision_windows' ||
    !hash(v.subject_reference) ||
    !utc(v.captured_at) ||
    !['insert', 'update'].includes(String(v.operation)) ||
    (v.before === null) !== (v.operation === 'insert') ||
    !identity(v.identity) ||
    !prefix(v.prefix) ||
    !nullable(v.no_trade, noTrade) ||
    !window(v.after) ||
    (v.before !== null && !window(v.before))
  )
    return false;
  const i = v.identity,
    p = v.prefix,
    a = v.after,
    b = v.before as DecisionWindow | null,
    n = v.no_trade as DecisionNoTrade | null;
  if (
    (b && sameDecisionWindow(b, a)) ||
    micros(i.created_at) > micros(v.captured_at) ||
    p.revision < i.resume_revision ||
    (a.status === 'no_trade') !== (n !== null)
  )
    return false;
  for (const row of [b, a]) {
    if (!row) continue;
    const checked = row.last_checked_at,
      planned = row.next_check_at;
    if (
      checked !== null &&
      (micros(checked) < micros(i.created_at) || micros(checked) > micros(v.captured_at))
    )
      return false;
    if (
      active(row.status) &&
      (planned === null ||
        micros(planned) < micros(i.window_start) ||
        micros(planned) > micros(i.window_end) ||
        (checked === null && !sameDecisionClock(planned, i.window_start)) ||
        (checked !== null && micros(checked) >= micros(i.window_end)))
    )
      return false;
    if (
      ['submitted', 'no_trade', 'missed'].includes(row.status) &&
      (checked === null || micros(checked) < micros(i.window_start))
    )
      return false;
    if (
      row.status === 'missed' &&
      ['WINDOW_EXPIRED', 'DECISION_WINDOW_EXPIRED'].includes(row.reason_code ?? '') &&
      (checked === null || micros(checked) < micros(i.window_end))
    )
      return false;
  }
  if (
    n &&
    (n.account_revision < i.resume_revision ||
      n.account_revision > p.revision ||
      micros(n.consumed_at) < micros(i.window_start) ||
      micros(n.consumed_at) >= micros(i.window_end) ||
      a.last_checked_at === null ||
      micros(n.consumed_at) > micros(a.last_checked_at))
  )
    return false;
  if (b) {
    if (
      b.last_checked_at !== null &&
      (a.last_checked_at === null || micros(a.last_checked_at) < micros(b.last_checked_at))
    )
      return false;
    if (
      terminal(b.status) &&
      (a.status !== b.status ||
        a.reason_code !== b.reason_code ||
        a.order_fingerprint !== b.order_fingerprint ||
        a.last_checked_at === null ||
        b.last_checked_at === null ||
        !sameDecisionClock(a.last_checked_at, b.last_checked_at) ||
        (b.successor_reason_code !== null && a.successor_reason_code !== b.successor_reason_code))
    )
      return false;
  }
  return true;
}
export const decisionNormalWait = (r: DecisionWindow) =>
  (r.status === 'waiting' && r.reason_code === null) ||
  (r.status === 'waiting_input' && r.reason_code === 'REGISTERED_FORMAL_OBSERVATION_REQUIRED') ||
  (r.status === 'blocked' &&
    r.reason_code !== null &&
    r.reason_code !== 'REGISTERED_FORMAL_OBSERVATION_REQUIRED' &&
    (DECISION_WAIT_REASONS as readonly string[]).includes(r.reason_code));
const actualFault = (r: DecisionWindow) =>
  r.status === 'blocked' &&
  r.reason_code !== null &&
  (DECISION_ERROR_REASONS as readonly string[]).includes(r.reason_code);
function reference(
  v: unknown,
  s: DecisionProjection,
  missed = false,
): v is DecisionFault | DecisionMissed | null {
  if (v === null) return true;
  if (
    !object(v) ||
    !exact(v, ['origin', 'source_event_id', 'platform_event_id', 'reason_code', 'occurred_at']) ||
    !['source', 'sample'].includes(String(v.origin)) ||
    !nullable(v.source_event_id, positive) ||
    !nullable(v.platform_event_id, hash) ||
    (v.origin === 'source') !== (v.source_event_id !== null) ||
    (v.origin === 'sample') !== (v.platform_event_id !== null) ||
    !utc(v.occurred_at) ||
    micros(v.occurred_at) > micros(s.captured_at) ||
    (v.source_event_id !== null && (v.source_event_id as number) > s.id)
  )
    return false;
  if (missed)
    return v.origin === 'sample'
      ? v.reason_code === 'DECISION_WINDOW_MISSED'
      : reason(v.reason_code);
  return v.origin === 'sample'
    ? v.reason_code === 'DECISION_CHECK_BLOCKED'
    : typeof v.reason_code === 'string' &&
        (DECISION_ERROR_REASONS as readonly string[]).includes(v.reason_code);
}
function legacy(v: unknown, detected: string): v is DecisionLegacyNotice | null {
  return (
    v === null ||
    (object(v) &&
      exact(v, [
        'platform_event_id',
        'reason_code',
        'source_status',
        'occurred_at',
        'source_checked_at',
        'record_fingerprint',
      ]) &&
      hash(v.platform_event_id) &&
      [
        'DECISION_WAITING_INPUT',
        'DECISION_CHECK_BLOCKED',
        'DECISION_WINDOW_OVERDUE',
        'DECISION_WINDOW_MISSED',
        'DECISION_NEXT_COVERAGE_MISSING',
      ].includes(String(v.reason_code)) &&
      ['waiting', 'waiting_input', 'blocked', 'missed', 'submitted', 'no_trade'].includes(
        String(v.source_status),
      ) &&
      utc(v.occurred_at) &&
      micros(v.occurred_at) <= micros(detected) &&
      nullable(v.source_checked_at, utc) &&
      hash(v.record_fingerprint))
  );
}
function financialReference(v: unknown): v is DecisionFinancialReference {
  return (
    object(v) &&
    exact(v, [
      'kind',
      'reference_fingerprint',
      'original_revision',
      'original_processed_at',
      'receipt_sequence',
      'order_fingerprint',
    ]) &&
    ['submit_fact', 'no_trade_receipt'].includes(String(v.kind)) &&
    hash(v.reference_fingerprint) &&
    positive(v.original_revision) &&
    utc(v.original_processed_at) &&
    nullable(v.receipt_sequence, positive) &&
    nullable(v.order_fingerprint, hash) &&
    (v.kind === 'no_trade_receipt') === (v.receipt_sequence !== null) &&
    (v.kind === 'submit_fact') === (v.order_fingerprint !== null)
  );
}
function result(v: unknown, e: DecisionTransitionEvidence): v is DecisionResult {
  const s = e.source_projection,
    a = s.after,
    i = s.identity;
  if (
    !object(v) ||
    !exact(v, [
      'status',
      'reason',
      'source_event_id',
      'outcome',
      'source_checked_at',
      'verification',
      'prefix',
      'reference',
    ]) ||
    !['verified', 'unverified'].includes(String(v.status)) ||
    ![
      'VERIFIED',
      'MISSING_REFERENCE',
      'IDENTITY_MISMATCH',
      'HASH_MISMATCH',
      'SOURCE_UNRECOGNIZED',
      'PREFIX_UNAVAILABLE',
      'INPUT_UNVERIFIED',
      'RUNTIME_UNAVAILABLE',
      'CHECK_NOT_AFTER_REFERENCE',
    ].includes(String(v.reason)) ||
    (v.status === 'verified') !== (v.reason === 'VERIFIED') ||
    (v.status === 'verified') !== (e.assessment === 'terminal_verified') ||
    !nullable(v.source_event_id, positive) ||
    (v.source_event_id !== null && v.source_event_id !== s.id) ||
    !nullable(v.outcome, (x) =>
      ['submitted', 'no_trade', 'missed', 'superseded'].includes(String(x)),
    ) ||
    !nullable(v.source_checked_at, utc) ||
    !nullable(v.verification, (x) =>
      [
        'submit_fact_and_command',
        'no_trade_receipt_and_command',
        'captured_terminal_and_binding',
      ].includes(String(x)),
    ) ||
    !nullable(v.prefix, (x) => prefix(x, true)) ||
    !nullable(v.reference, financialReference)
  )
    return false;
  const anchors = [v.outcome, v.source_checked_at, v.verification, v.prefix];
  if (v.status === 'unverified') return [...anchors, v.reference].every((x) => x === null);
  if (v.source_event_id === null || anchors.some((x) => x === null)) return false;
  const outcome = v.outcome as NonNullable<DecisionResult['outcome']>,
    p = v.prefix as DecisionVerifiedPrefix,
    r = v.reference as DecisionFinancialReference | null,
    at = v.source_checked_at as string;
  const scope = {
    submitted: 'submit_fact_and_command',
    no_trade: 'no_trade_receipt_and_command',
    missed: 'captured_terminal_and_binding',
    superseded: 'captured_terminal_and_binding',
  }[outcome];
  if (
    outcome !== a.status ||
    v.verification !== scope ||
    (r !== null) !== ['submitted', 'no_trade'].includes(outcome) ||
    a.last_checked_at === null ||
    !sameDecisionClock(at, a.last_checked_at) ||
    p.revision !== s.prefix.revision ||
    p.state_fingerprint !== s.prefix.state_fingerprint
  )
    return false;
  if (
    r &&
    (r.kind !== (outcome === 'submitted' ? 'submit_fact' : 'no_trade_receipt') ||
      r.original_revision > p.revision ||
      micros(r.original_processed_at) > micros(at) ||
      micros(r.original_processed_at) < micros(i.window_start) ||
      micros(r.original_processed_at) >= micros(i.window_end))
  )
    return false;
  if (outcome === 'submitted' && r?.order_fingerprint !== a.order_fingerprint) return false;
  if (outcome === 'no_trade') {
    const n = s.no_trade;
    if (
      !r ||
      !n ||
      r.reference_fingerprint !== n.reference_fingerprint ||
      r.receipt_sequence !== n.sequence ||
      r.original_revision !== n.account_revision ||
      !sameDecisionClock(r.original_processed_at, n.consumed_at)
    )
      return false;
  }
  if (
    ['submitted', 'no_trade'].includes(outcome) &&
    e.fault &&
    micros(at) <= micros(e.fault.occurred_at)
  )
    return false;
  return true;
}
export function decisionTransitionState(e: DecisionTransitionEvidence) {
  if (e.assessment === 'source_unverified' || e.assessment === 'terminal_unverified')
    return 'unverified' as const;
  if (e.assessment === 'fault') return 'open' as const;
  if (e.assessment === 'waiting' || e.assessment === 'continuing') return 'waiting' as const;
  const row = e.source_projection.after;
  if (
    e.missed !== null ||
    row.status === 'missed' ||
    row.successor_reason_code !== null ||
    e.legacy_notice?.reason_code === 'DECISION_NEXT_COVERAGE_MISSING'
  )
    return 'open' as const;
  if (row.status === 'superseded') return 'closed' as const;
  return e.fault ? ('recovered' as const) : ('closed' as const);
}
export function decisionAssessmentText(e: DecisionTransitionEvidence) {
  if (e.assessment === 'waiting') return '原窗口正常等待，未记为故障';
  if (e.assessment === 'continuing') return '后续仍待依据，原故障保留';
  if (e.assessment === 'fault') return '原窗口检查需处理';
  if (e.assessment === 'source_unverified') return '原窗口来源状态尚未核验';
  if (e.assessment === 'terminal_unverified') return '原登记已终态，结果依据未通过核验';
  const row = e.source_projection.after;
  if (row.status === 'missed') return '原已登记错过，历史保留不可补做';
  if (
    row.successor_reason_code ||
    e.legacy_notice?.reason_code === 'DECISION_NEXT_COVERAGE_MISSING'
  )
    return '原结果已核对，原记录的当次后继覆盖缺口保留';
  if (row.status === 'superseded') return '原替代终态与绑定已核对';
  return row.status === 'submitted'
    ? '原提交事实与命令已核对，尚非成交'
    : '原无需下单收据与命令已核对';
}
export function validDecisionTransitionRow(v: Record<string, unknown>, scope: AlertScope): boolean {
  const snapshot = v.snapshot,
    b = v.binding;
  if (
    !object(snapshot) ||
    !object(b) ||
    !exact(snapshot, ['contract', 'decision_transition']) ||
    snapshot.contract !== 'platform-decision-transition/v1' ||
    !object(snapshot.decision_transition)
  )
    return false;
  const e = snapshot.decision_transition;
  if (
    !exact(e, [
      'source_projection',
      'capture_started_at',
      'source_fingerprint',
      'basis_event_id',
      'assessment',
      'fault',
      'missed',
      'legacy_notice',
      'historical',
      'result',
    ]) ||
    !validDecisionProjection(e.source_projection) ||
    !utc(e.capture_started_at) ||
    !hash(e.source_fingerprint) ||
    !nullable(e.basis_event_id, hash) ||
    e.basis_event_id === v.event_id ||
    ![
      'waiting',
      'continuing',
      'fault',
      'terminal_verified',
      'terminal_unverified',
      'source_unverified',
    ].includes(String(e.assessment)) ||
    typeof e.historical !== 'boolean' ||
    e.historical !== v.history_terminal
  )
    return false;
  const s = e.source_projection,
    a = s.after,
    assessment = e.assessment as DecisionAssessment,
    withResult = assessment.startsWith('terminal_');
  if (
    (scope !== 'fixture' && scope !== 'real') ||
    s.identity.data_mode !== scope ||
    b.source_scope !== scope ||
    b.source_type !== 'task' ||
    b.source_key !== 'decision_window' ||
    b.source_id !== s.subject_reference ||
    b.instrument_id !== s.identity.instrument_id ||
    v.state !== decisionTransitionState(e as DecisionTransitionEvidence) ||
    micros(e.capture_started_at) > micros(s.captured_at) ||
    micros(s.captured_at) > micros(v.detected_at as string) ||
    (a.last_checked_at === null
      ? v.source_occurred_at !== null
      : !utc(v.source_occurred_at) ||
        !sameDecisionClock(v.source_occurred_at, a.last_checked_at)) ||
    !reference(e.fault, s) ||
    !reference(e.missed, s, true) ||
    !legacy(e.legacy_notice, v.detected_at as string) ||
    (e.fault !== null && e.fault.platform_event_id === v.event_id) ||
    (e.missed !== null && e.missed.platform_event_id === v.event_id) ||
    (e.legacy_notice !== null && e.legacy_notice.platform_event_id === v.event_id)
  )
    return false;
  if (
    v.version === 1 &&
    (e.basis_event_id !== null ||
      e.legacy_notice !== null ||
      e.historical !== (e.missed !== null || s.after.successor_reason_code !== null) ||
      [e.fault, e.missed].some(
        (ref) => ref !== null && (ref.origin !== 'source' || ref.source_event_id !== s.id),
      ))
  )
    return false;
  if (
    (e.result !== null) !== withResult ||
    (e.legacy_notice !== null &&
      assessment !== 'source_unverified' &&
      (a.last_checked_at === null ||
        micros(a.last_checked_at) < micros(e.legacy_notice.occurred_at) ||
        (e.legacy_notice.source_checked_at !== null &&
          micros(a.last_checked_at) < micros(e.legacy_notice.source_checked_at)))) ||
    (e.legacy_notice !== null &&
      assessment !== 'source_unverified' &&
      terminal(e.legacy_notice.source_status) &&
      a.status !== e.legacy_notice.source_status) ||
    (e.missed !== null && !e.historical) ||
    (a.successor_reason_code !== null && !e.historical) ||
    (e.missed !== null &&
      assessment !== 'source_unverified' &&
      (a.status !== 'missed' ||
        a.last_checked_at === null ||
        !sameDecisionClock(e.missed.occurred_at, a.last_checked_at))) ||
    (e.missed !== null &&
      e.missed.origin === 'source' &&
      e.missed.source_event_id === s.id &&
      (a.status !== 'missed' ||
        e.missed.reason_code !== a.reason_code ||
        a.last_checked_at === null ||
        !sameDecisionClock(e.missed.occurred_at, a.last_checked_at))) ||
    (a.status === 'missed' && assessment !== 'source_unverified' && e.missed === null)
  )
    return false;
  if (
    assessment === 'fault' &&
    (!actualFault(a) ||
      e.fault === null ||
      e.fault.origin !== 'source' ||
      e.fault.source_event_id !== s.id ||
      a.last_checked_at === null ||
      !sameDecisionClock(e.fault.occurred_at, a.last_checked_at) ||
      e.fault.reason_code !== a.reason_code)
  )
    return false;
  if (
    e.fault !== null &&
    e.fault.origin === 'source' &&
    e.fault.source_event_id === s.id &&
    (!actualFault(a) ||
      e.fault.reason_code !== a.reason_code ||
      a.last_checked_at === null ||
      !sameDecisionClock(e.fault.occurred_at, a.last_checked_at))
  )
    return false;
  if (
    (['waiting', 'continuing'].includes(assessment) &&
      (!decisionNormalWait(a) || (assessment === 'waiting') !== (e.fault === null))) ||
    (withResult &&
      (!terminal(a.status) ||
        ((e.result as DecisionResult).source_event_id !== null &&
          (e.result as DecisionResult).source_event_id !== s.id)))
  )
    return false;
  return !withResult || result(e.result, e as DecisionTransitionEvidence);
}
export function decisionSourceProgress(next: DecisionProjection, old: DecisionProjection) {
  return (
    next.prefix.revision >= old.prefix.revision &&
    (next.prefix.revision !== old.prefix.revision ||
      next.prefix.state_fingerprint === old.prefix.state_fingerprint)
  );
}
export function sameDecisionReference(
  a: DecisionFinancialReference | null,
  b: DecisionFinancialReference | null,
) {
  if (a === null || b === null) return a === b;
  return Object.keys(a).every((k) =>
    k === 'original_processed_at'
      ? sameDecisionClock(a.original_processed_at, b.original_processed_at)
      : a[k as keyof DecisionFinancialReference] === b[k as keyof DecisionFinancialReference],
  );
}
export function decisionProofProgress(
  next: DecisionTransitionEvidence,
  old: DecisionTransitionEvidence,
) {
  const a = next.result,
    b = old.result;
  if (a?.status !== 'verified' || b?.status !== 'verified') return true;
  return (
    a.prefix!.revision >= b.prefix!.revision &&
    (a.prefix!.revision !== b.prefix!.revision ||
      (a.prefix!.state_fingerprint === b.prefix!.state_fingerprint &&
        a.prefix!.prefix_fingerprint === b.prefix!.prefix_fingerprint)) &&
    (b.reference === null || sameDecisionReference(a.reference, b.reference))
  );
}
