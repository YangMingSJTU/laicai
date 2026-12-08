import { apiFetch } from './api-fetch';
import { parseAlertItem, type AlertScope, type SystemAlert } from './alerts-api';
import {
  FINANCIAL_SCANS,
  SCAN_COVERAGE,
  SCAN_REASONS,
  SCAN_SCOPES,
  type ScanItem,
} from './scans-api';
import { validTaskTransitionRow, type TaskTransitionSnapshot } from './task-transition-api';
import {
  validConfirmationTransitionRow,
  type ConfirmationTransitionSnapshot,
} from './confirmation-transition-api';
import {
  validValuationTransitionRow,
  type ValuationTransitionSnapshot,
} from './valuation-transition-api';

import {
  validCorporateTransitionRow,
  type CorporateTransitionSnapshot,
} from './corporate-transition-api';

import {
  validComparisonTransitionRow,
  type ComparisonTransitionSnapshot,
} from './comparison-transition-api';
import {
  validDecisionTransitionRow,
  type DecisionTransitionSnapshot,
} from './decision-transition-api';
export type IncidentFilter = 'unacknowledged' | 'all';
export type SourceScope = AlertScope | 'shared';
export type ScanEvidence = {
  item: ScanItem;
  record_fingerprint: string | null;
  worker_mode: 'full' | 'research_only' | null;
  configuration_match: 'matched' | 'mismatch' | 'unrecorded';
  cycle_started_at: string | null;
};
export type ValuationReportReference = {
  report_id: string;
  account_revision: number;
  last_fact_id: string | null;
  state_hash: string;
  binding_hash: string;
  input_hash: string;
  manifest_hash: string;
  payload_hash: string;
  as_of: string;
  known_at: string;
  recorded_at: string;
  verification: 'hash_and_anchor';
};
export type ValuationCheckEvidence = {
  basis_event_id: string;
  object_id: string;
  account_role: 'strategy' | 'benchmark';
  currency: string;
  reference_kind: 'source_check' | 'platform_observation';
  reference_at: string;
  record_fingerprint: string;
  verification: 'verified' | 'unverified';
  reason_code: 'VALUATION_REPORT_VERIFIED' | 'VALUATION_RECOVERY_UNVERIFIED';
  source_checked_at: string | null;
  next_check_at: string | null;
  checked_revision: number | null;
  report: ValuationReportReference | null;
};
export type CorporateReceiptReference = {
  receipt_id: string;
  input_hash: string;
  covered_from: string;
  covered_through: string;
  available_at: string;
  recorded_at: string;
  valid_until: string;
  verification: 'hash_and_metadata';
};
export type CorporateCheckEvidence = Omit<ValuationCheckEvidence, 'reason_code' | 'report'> & {
  reason_code: 'CORPORATE_RECEIPT_VERIFIED' | 'CORPORATE_RECOVERY_UNVERIFIED';
  receipt: CorporateReceiptReference | null;
};
export type ComparisonReportReference = {
  report_id: string;
  strategy_revision: number;
  benchmark_revision: number;
  strategy_state_hash: string;
  benchmark_state_hash: string;
  strategy_watermark: number;
  benchmark_watermark: number;
  input_hash: string;
  manifest_hash: string;
  payload_hash: string;
  start_at: string;
  end_at: string;
  known_at: string;
  recorded_at: string;
  verification: 'hash_and_heads';
};
export type ComparisonCheckEvidence = Omit<
  ValuationCheckEvidence,
  'reason_code' | 'report' | 'checked_revision' | 'account_role'
> & {
  reason_code: 'COMPARISON_REFERENCE_VERIFIED' | 'COMPARISON_RECOVERY_UNVERIFIED';
  checked_strategy_revision: number | null;
  checked_benchmark_revision: number | null;
  checked_strategy_valuation_sequence: number | null;
  checked_benchmark_valuation_sequence: number | null;
  report: ComparisonReportReference | null;
};
type ExistingObservationSnapshot =
  | ((
      | {
          task: SystemAlert | null;
          scan: ScanEvidence | null;
          monitor: { reason_code: 'INCIDENT_SOURCE_UNAVAILABLE' } | null;
          contract?: never;
          valuation?: never;
          corporate?: never;
          comparison?: never;
          task_transition?: never;
        }
      | {
          contract: 'platform-valuation-check/v1';
          valuation: ValuationCheckEvidence;
          // Type-only compatibility: these keys must not be serialized in this variant.
          task?: never;
          scan?: never;
          monitor?: never;
          corporate?: never;
          comparison?: never;
          task_transition?: never;
        }
      | {
          contract: 'platform-corporate-check/v1';
          corporate: CorporateCheckEvidence;
          task?: never;
          scan?: never;
          monitor?: never;
          valuation?: never;
          comparison?: never;
          task_transition?: never;
        }
      | {
          contract: 'platform-comparison-check/v1';
          comparison: ComparisonCheckEvidence;
          task?: never;
          scan?: never;
          monitor?: never;
          valuation?: never;
          corporate?: never;
          task_transition?: never;
        }
      | TaskTransitionSnapshot
    ) & { confirmation_transition?: never })
  | ConfirmationTransitionSnapshot;
type PreviousObservationSnapshot =
  | ((
      | (ExistingObservationSnapshot & { valuation_transition?: never })
      | ValuationTransitionSnapshot
    ) & { corporate_transition?: never })
  | CorporateTransitionSnapshot;
type BeforeDecisionSnapshot =
  | (PreviousObservationSnapshot & { comparison_transition?: never })
  | ComparisonTransitionSnapshot;
export type ObservationSnapshot =
  | (BeforeDecisionSnapshot & { decision_transition?: never })
  | DecisionTransitionSnapshot;
export type IncidentRow = {
  incident_id: string;
  binding: {
    source_scope: SourceScope;
    source_type: 'task' | 'scan' | 'monitor';
    source_key: string;
    source_id: string;
    instrument_id: string | null;
  };
  first_detected_at: string;
  version: number;
  event_id: string;
  state: 'open' | 'waiting' | 'recovered' | 'closed' | 'unverified';
  snapshot: ObservationSnapshot;
  source_occurred_at: string | null;
  detected_at: string;
  recorded_at: string;
  acknowledgement: {
    event_id: string;
    request_id: string;
    acknowledged_event_id: string;
    acknowledged_at: string;
  } | null;
  history_terminal: boolean;
};
export type IncidentCounts = Record<
  'total' | 'unacknowledged' | 'acknowledged' | IncidentRow['state'] | 'historical',
  number
>;
export type IncidentPage = {
  scope: AlertScope;
  checked_at: string;
  history_complete: false;
  watermark: number;
  counts: IncidentCounts;
  filtered_count: number;
  items: IncidentRow[];
  next_cursor: string | null;
};
export type IncidentContinuation = {
  cursor: string;
  first: IncidentPage;
  previous: IncidentRow;
  seenIds: string[];
};
export type AcknowledgeCommand = {
  scope: AlertScope;
  expected_event_id: string;
  request_id: string;
};
export type AcknowledgeReceipt = {
  scope: AlertScope;
  incident_id: string;
  source_scope: SourceScope;
  version: number;
  event_id: string;
  acknowledged_event_id: string;
  request_id: string;
  acknowledged_at: string;
};

const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: Record<string, unknown>, keys: string[]) =>
  Object.keys(v).length === keys.length && keys.every((key) => Object.hasOwn(v, key));
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const cursor = (v: unknown): v is string => {
  if (typeof v !== 'string' || !/^[A-Za-z0-9_-]{1,2048}$/.test(v)) return false;
  const tail = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'.indexOf(
    v.at(-1)!,
  );
  return (
    v.length % 4 !== 1 &&
    (v.length % 4 !== 2 || tail % 16 === 0) &&
    (v.length % 4 !== 3 || tail % 4 === 0)
  );
};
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
const sameClock = (a: unknown, b: unknown) =>
  a === null || b === null ? a === b : utc(a) && utc(b) && micros(a) === micros(b);
const states = ['open', 'waiting', 'recovered', 'closed', 'unverified'] as const;
const countKeys = ['total', 'unacknowledged', 'acknowledged', ...states, 'historical'];
const scanIds = {
  market_collection: '50165594fc1093ad2544fffaf485ec1202637d4323c50baca0db833f32a1280d',
  registered_observation: 'ed08fff501bfeda67b61041beb7f755e13ba93bf1b415724d21b11e515d3927f',
  market_research: 'f35b09754ee59423e6efcb7af098d1b1719f04bea4c462125c6080cdf4ee7cbc',
  fund_distributions: 'fbf9842427075aae5b488361235660348f8e71a5930fcf4f7be5df4a6e18391c',
  fund_profiles: '230de4dee77a72cd665b47318baec50edf9e61d03ead0ede3dcbdbc938b24815',
  fund_cash_sources: '1e1a3d60f428260843402e6e9e17cc9e8f13dcfcd60b3d4565c04df43ba511eb',
  stock_profiles: 'be145d725deb26568bacedee2fc31785553d281d3768cb723e231829d885e602',
  stock_daily: '4ebd02c9441fdb8924307ab7b2e49f5e647d059f1b42bb445f4fc47bf5a385fc',
  backtest: '770b0516531f01f929afba89357fd3c44c3ca6871229a46f03bbd3653789cb62',
  prediction: '689edb3af43df7765cef66bc599f23213cfc11ecadd3d7b6631beab8a7619ca6',
  corporate_action: '47fedef77e56a026f53bc95c5a40d1d12e34143915cf2b57043e2880964b4cf9',
  account_valuation: '9a78c561691cd7513b6b421ad7a848a08d70cf4566761cbf95d666db637a723e',
  account_comparison: '66932afd26151b15bdc51e340d83d0739e3af1daf47029b152166db853b7adaa',
  decision_window: '61cd07f83b4597b83d2f8856d115318295200bf8a79ef5aab1c2cf41061414c8',
  order_confirmation: 'f648f6cd085325e5ba54045f43feab8b933296fd7c0be91f5a67256da36adf50',
};
const monitorId = '8fc29b96e07343bf0b926f8baed2a3a6fdda8ad86c66aa73793443402cf734c4';
const clockKeys = new Set([
  'occurred_at',
  'due_at',
  'next_attempt_at',
  'next_check_at',
  'valuation_checked_at',
  'matures_at',
  'evaluated_at',
  'recorded_at',
  'decision_close',
  'window_start',
  'window_end',
  'opens_at',
  'execution_closes_at',
  'last_checked_at',
]);
function utcTree(v: unknown): boolean {
  if (!object(v)) return true;
  return Object.entries(v).every(([key, child]) =>
    clockKeys.has(key) ? child === null || utc(child) : utcTree(child),
  );
}

export class IncidentApiError extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
  ) {
    super(code);
    this.name = 'IncidentApiError';
  }
}
const invalid = () => new IncidentApiError('INVALID_RESPONSE', 502);
export function validScanEvidence(v: unknown, detected: string): v is ScanEvidence {
  if (
    !object(v) ||
    !exact(v, [
      'item',
      'record_fingerprint',
      'worker_mode',
      'configuration_match',
      'cycle_started_at',
    ]) ||
    !(v.record_fingerprint === null || hash(v.record_fingerprint)) ||
    ![null, 'full', 'research_only'].includes(v.worker_mode as null | string) ||
    !['matched', 'mismatch', 'unrecorded'].includes(String(v.configuration_match)) ||
    (v.worker_mode === null) !== (v.cycle_started_at === null) ||
    (v.worker_mode === null) !== (v.configuration_match === 'unrecorded') ||
    !(v.cycle_started_at === null || utc(v.cycle_started_at))
  )
    return false;
  const item = v.item;
  if (
    !object(item) ||
    !exact(item, [
      'key',
      'state',
      'last_scan',
      'reason_code',
      'execution_scope',
      'started_at',
      'outcome',
    ]) ||
    !SCAN_COVERAGE.includes(item.key as ScanItem['key']) ||
    !Object.hasOwn(SCAN_REASONS, String(item.state)) ||
    // Frozen financial events retain their original fixture scope and binding.
    (item.execution_scope !== SCAN_SCOPES[item.key as ScanItem['key']] &&
      !(
        item.execution_scope === 'fixture' && FINANCIAL_SCANS.includes(item.key as ScanItem['key'])
      )) ||
    !(item.started_at === null || utc(item.started_at)) ||
    !(item.last_scan === null || utc(item.last_scan)) ||
    ![null, 'returned', 'dispatch_errors', 'raised'].includes(item.outcome as null | string)
  )
    return false;
  const i = item as ScanItem;
  const financialResearchSkip =
    FINANCIAL_SCANS.includes(i.key) && v.worker_mode === 'research_only';
  if (
    (v.configuration_match === 'mismatch') !== (i.reason_code === 'SCAN_CONFIGURATION_MISMATCH') ||
    (v.worker_mode === null && !['missing', 'invalid'].includes(i.state)) ||
    (i.execution_scope === 'shared' &&
      (i.state === 'disabled' ||
        (i.state === 'not_scheduled' && !financialResearchSkip) ||
        v.configuration_match === 'mismatch')) ||
    financialResearchSkip !== (i.state === 'not_scheduled') ||
    (i.state === 'not_scheduled' && i.reason_code !== 'RESEARCH_ONLY_NOT_SCHEDULED')
  )
    return false;
  if (
    i.outcome === 'dispatch_errors' &&
    ![
      'market_research',
      'corporate_action',
      'account_valuation',
      'account_comparison',
      'decision_window',
    ].includes(i.key)
  )
    return false;
  if (i.state === 'not_scheduled') {
    if (
      ![
        'COMPONENT_OTHER_SCOPE',
        'REAL_SIMULATION_NOT_SCHEDULED',
        'RESEARCH_ONLY_NOT_SCHEDULED',
      ].includes(i.reason_code)
    )
      return false;
  } else if (
    i.reason_code !== SCAN_REASONS[i.state] &&
    !(i.state === 'invalid' && i.reason_code === 'SCAN_CONFIGURATION_MISMATCH')
  )
    return false;
  if (
    ['missing', 'invalid', 'disabled', 'not_scheduled', 'pending'].includes(i.state) &&
    (i.started_at !== null || i.last_scan !== null || i.outcome !== null)
  )
    return false;
  if (
    i.state === 'running' &&
    (i.started_at === null || i.last_scan !== null || i.outcome !== null)
  )
    return false;
  if (
    i.outcome !== null &&
    (i.started_at === null || i.last_scan === null || micros(i.last_scan) < micros(i.started_at))
  )
    return false;
  if (i.state === 'fresh' && !['returned', 'dispatch_errors'].includes(String(i.outcome)))
    return false;
  if ((i.state === 'failed') !== (i.outcome === 'raised')) return false;
  if (i.state === 'late' && i.outcome === null && i.last_scan !== null) return false;
  if (
    (i.state === 'disabled' || i.reason_code === 'SCAN_CONFIGURATION_MISMATCH') &&
    ![
      'market_collection',
      'fund_distributions',
      'fund_profiles',
      'fund_cash_sources',
      'stock_profiles',
      'stock_daily',
    ].includes(i.key)
  )
    return false;
  if (v.cycle_started_at !== null && micros(v.cycle_started_at as string) > micros(detected))
    return false;
  return [i.started_at, i.last_scan].every(
    (time) =>
      time === null ||
      (v.cycle_started_at !== null &&
        micros(time) >= micros(v.cycle_started_at as string) &&
        micros(time) <= micros(detected)),
  );
}

function valuationEvidence(v: Record<string, unknown>, scope: AlertScope): boolean {
  const b = v.binding as Record<string, unknown>,
    s = v.snapshot as Record<string, unknown>;
  if (
    !exact(s, ['contract', 'valuation']) ||
    s.contract !== 'platform-valuation-check/v1' ||
    scope !== 'fixture' ||
    b.source_scope !== scope ||
    b.source_type !== 'task' ||
    b.source_key !== 'account_valuation' ||
    typeof b.instrument_id !== 'string' ||
    !/^TEST:[A-Za-z0-9._-]{1,47}$/.test(b.instrument_id) ||
    !object(s.valuation)
  )
    return false;
  const e = s.valuation;
  if (
    !exact(e, [
      'basis_event_id',
      'object_id',
      'account_role',
      'currency',
      'reference_kind',
      'reference_at',
      'record_fingerprint',
      'verification',
      'reason_code',
      'source_checked_at',
      'next_check_at',
      'checked_revision',
      'report',
    ]) ||
    !hash(e.basis_event_id) ||
    e.basis_event_id === v.event_id ||
    (v.version as number) < 2 ||
    !uuid(e.object_id) ||
    !['strategy', 'benchmark'].includes(String(e.account_role)) ||
    typeof e.currency !== 'string' ||
    !/^[A-Z]{3,8}$/.test(e.currency) ||
    !['source_check', 'platform_observation'].includes(String(e.reference_kind)) ||
    !utc(e.reference_at) ||
    micros(e.reference_at) > micros(v.detected_at as string) ||
    !hash(e.record_fingerprint) ||
    v.history_terminal !== false
  )
    return false;
  if (e.verification === 'unverified')
    return (
      e.reason_code === 'VALUATION_RECOVERY_UNVERIFIED' &&
      e.reference_kind === 'platform_observation' &&
      e.source_checked_at === null &&
      e.next_check_at === null &&
      e.checked_revision === null &&
      e.report === null &&
      v.source_occurred_at === null &&
      v.state === 'unverified'
    );
  if (
    e.verification !== 'verified' ||
    e.reason_code !== 'VALUATION_REPORT_VERIFIED' ||
    !utc(e.source_checked_at) ||
    !utc(e.next_check_at) ||
    !count(e.checked_revision) ||
    micros(e.reference_at) >= micros(e.source_checked_at) ||
    micros(e.source_checked_at) > micros(v.detected_at as string) ||
    micros(e.next_check_at) <= micros(e.source_checked_at) ||
    !sameClock(v.source_occurred_at, e.source_checked_at) ||
    !['recovered', 'unverified'].includes(String(v.state)) ||
    !object(e.report)
  )
    return false;
  const r = e.report;
  return (
    exact(r, [
      'report_id',
      'account_revision',
      'last_fact_id',
      'state_hash',
      'binding_hash',
      'input_hash',
      'manifest_hash',
      'payload_hash',
      'as_of',
      'known_at',
      'recorded_at',
      'verification',
    ]) &&
    [
      'report_id',
      'state_hash',
      'binding_hash',
      'input_hash',
      'manifest_hash',
      'payload_hash',
    ].every((key) => hash(r[key])) &&
    count(r.account_revision) &&
    r.account_revision <= e.checked_revision &&
    (r.account_revision === 0 ? r.last_fact_id === null : hash(r.last_fact_id)) &&
    r.verification === 'hash_and_anchor' &&
    utc(r.as_of) &&
    utc(r.known_at) &&
    utc(r.recorded_at) &&
    micros(r.as_of) <= micros(r.known_at) &&
    micros(r.known_at) <= micros(r.recorded_at) &&
    micros(r.recorded_at) <= micros(e.source_checked_at)
  );
}

function financialCheckEvidence(v: Record<string, unknown>, scope: AlertScope): boolean {
  const b = v.binding as Record<string, unknown>,
    s = v.snapshot as Record<string, unknown>;
  const corporate = s.contract === 'platform-corporate-check/v1';
  const field = corporate ? 'corporate' : 'comparison';
  if (
    (!corporate && s.contract !== 'platform-comparison-check/v1') ||
    !exact(s, ['contract', field]) ||
    scope !== 'fixture' ||
    b.source_scope !== scope ||
    b.source_type !== 'task' ||
    b.source_key !== (corporate ? 'corporate_action' : 'account_comparison') ||
    typeof b.instrument_id !== 'string' ||
    !/^TEST:[A-Za-z0-9._-]{1,47}$/.test(b.instrument_id) ||
    !object(s[field])
  )
    return false;
  const e = s[field] as Record<string, unknown>;
  const sourceFields = corporate
    ? ['source_checked_at', 'next_check_at', 'checked_revision', 'receipt']
    : [
        'source_checked_at',
        'next_check_at',
        'checked_strategy_revision',
        'checked_benchmark_revision',
        'checked_strategy_valuation_sequence',
        'checked_benchmark_valuation_sequence',
        'report',
      ];
  if (
    !exact(e, [
      'basis_event_id',
      'object_id',
      'currency',
      'reference_kind',
      'reference_at',
      'record_fingerprint',
      'verification',
      'reason_code',
      ...sourceFields,
      ...(corporate ? ['account_role'] : []),
    ]) ||
    !hash(e.basis_event_id) ||
    e.basis_event_id === v.event_id ||
    (v.version as number) < 2 ||
    !uuid(e.object_id) ||
    typeof e.currency !== 'string' ||
    !/^[A-Z]{3,8}$/.test(e.currency) ||
    (corporate && !['strategy', 'benchmark'].includes(String(e.account_role))) ||
    !['source_check', 'platform_observation'].includes(String(e.reference_kind)) ||
    !utc(e.reference_at) ||
    micros(e.reference_at) > micros(v.detected_at as string) ||
    !hash(e.record_fingerprint) ||
    v.history_terminal !== false
  )
    return false;
  if (e.verification === 'unverified')
    return (
      e.reason_code ===
        (corporate ? 'CORPORATE_RECOVERY_UNVERIFIED' : 'COMPARISON_RECOVERY_UNVERIFIED') &&
      e.reference_kind === 'platform_observation' &&
      sourceFields.every((key) => e[key] === null) &&
      v.source_occurred_at === null &&
      v.state === 'unverified'
    );
  if (
    e.verification !== 'verified' ||
    e.reason_code !==
      (corporate ? 'CORPORATE_RECEIPT_VERIFIED' : 'COMPARISON_REFERENCE_VERIFIED') ||
    !utc(e.source_checked_at) ||
    !utc(e.next_check_at) ||
    micros(e.reference_at) >= micros(e.source_checked_at) ||
    micros(e.source_checked_at) > micros(v.detected_at as string) ||
    micros(e.next_check_at) <= micros(e.source_checked_at) ||
    !sameClock(v.source_occurred_at, e.source_checked_at) ||
    !['recovered', 'unverified'].includes(String(v.state))
  )
    return false;
  if (corporate) {
    const r = e.receipt;
    return (
      count(e.checked_revision) &&
      object(r) &&
      exact(r, [
        'receipt_id',
        'input_hash',
        'covered_from',
        'covered_through',
        'available_at',
        'recorded_at',
        'valid_until',
        'verification',
      ]) &&
      hash(r.receipt_id) &&
      hash(r.input_hash) &&
      r.verification === 'hash_and_metadata' &&
      utc(r.covered_from) &&
      utc(r.covered_through) &&
      utc(r.available_at) &&
      utc(r.recorded_at) &&
      utc(r.valid_until) &&
      micros(r.covered_from) <= micros(e.source_checked_at) &&
      micros(e.source_checked_at) <= micros(r.covered_through) &&
      micros(r.available_at) <= micros(r.recorded_at) &&
      micros(r.recorded_at) <= micros(e.source_checked_at) &&
      micros(e.source_checked_at) < micros(r.valid_until) &&
      micros(r.valid_until) <= micros(r.covered_through)
    );
  }
  const r = e.report;
  return (
    [
      'checked_strategy_revision',
      'checked_benchmark_revision',
      'checked_strategy_valuation_sequence',
      'checked_benchmark_valuation_sequence',
    ].every((key) => count(e[key])) &&
    object(r) &&
    exact(r, [
      'report_id',
      'strategy_revision',
      'benchmark_revision',
      'strategy_state_hash',
      'benchmark_state_hash',
      'strategy_watermark',
      'benchmark_watermark',
      'input_hash',
      'manifest_hash',
      'payload_hash',
      'start_at',
      'end_at',
      'known_at',
      'recorded_at',
      'verification',
    ]) &&
    [
      'report_id',
      'strategy_state_hash',
      'benchmark_state_hash',
      'input_hash',
      'manifest_hash',
      'payload_hash',
    ].every((key) => hash(r[key])) &&
    r.strategy_revision === e.checked_strategy_revision &&
    r.benchmark_revision === e.checked_benchmark_revision &&
    r.strategy_watermark === e.checked_strategy_valuation_sequence &&
    r.benchmark_watermark === e.checked_benchmark_valuation_sequence &&
    r.verification === 'hash_and_heads' &&
    utc(r.start_at) &&
    utc(r.end_at) &&
    utc(r.known_at) &&
    utc(r.recorded_at) &&
    micros(r.start_at) <= micros(r.end_at) &&
    micros(r.end_at) <= micros(r.known_at) &&
    micros(r.known_at) <= micros(r.recorded_at) &&
    micros(r.recorded_at) <= micros(e.source_checked_at)
  );
}

function row(v: unknown, scope: AlertScope, checked: string): v is IncidentRow {
  if (
    !object(v) ||
    !exact(v, [
      'incident_id',
      'binding',
      'first_detected_at',
      'version',
      'event_id',
      'state',
      'snapshot',
      'source_occurred_at',
      'detected_at',
      'recorded_at',
      'acknowledgement',
      'history_terminal',
    ]) ||
    !hash(v.incident_id) ||
    !hash(v.event_id) ||
    !count(v.version) ||
    v.version < 1 ||
    !states.includes(v.state as IncidentRow['state']) ||
    typeof v.history_terminal !== 'boolean' ||
    !utc(v.first_detected_at) ||
    !utc(v.detected_at) ||
    !utc(v.recorded_at) ||
    !(v.source_occurred_at === null || utc(v.source_occurred_at)) ||
    micros(v.first_detected_at) > micros(v.detected_at) ||
    micros(v.detected_at) > micros(v.recorded_at) ||
    micros(v.recorded_at) > micros(checked) ||
    (v.source_occurred_at !== null && micros(v.source_occurred_at) > micros(v.detected_at)) ||
    !object(v.binding) ||
    !exact(v.binding, [
      'source_scope',
      'source_type',
      'source_key',
      'source_id',
      'instrument_id',
    ]) ||
    ![scope, 'shared'].includes(String(v.binding.source_scope)) ||
    !hash(v.binding.source_id) ||
    !object(v.snapshot)
  )
    return false;
  const b = v.binding,
    s = v.snapshot;
  if (['contract', 'valuation', 'corporate', 'comparison'].some((key) => Object.hasOwn(s, key))) {
    if (
      !(s.contract === 'platform-decision-transition/v1'
        ? validDecisionTransitionRow(v, scope)
        : s.contract === 'platform-comparison-transition/v1'
          ? validComparisonTransitionRow(v, scope)
          : s.contract === 'platform-corporate-transition/v1'
            ? validCorporateTransitionRow(v, scope)
            : s.contract === 'platform-valuation-transition/v1'
              ? validValuationTransitionRow(v, scope)
              : s.contract === 'platform-confirmation-transition/v1'
                ? validConfirmationTransitionRow(v, scope)
                : s.contract === 'platform-task-transition/v1'
                  ? validTaskTransitionRow(v, scope)
                  : s.contract === 'platform-valuation-check/v1'
                    ? valuationEvidence(v, scope)
                    : financialCheckEvidence(v, scope))
    )
      return false;
  } else if (
    !exact(s, ['task', 'scan', 'monitor']) ||
    Object.values(s).filter((value) => value !== null).length !== 1
  )
    return false;
  else if (b.source_type === 'task') {
    if (
      b.source_scope !== scope ||
      !object(s.task) ||
      s.scan !== null ||
      s.monitor !== null ||
      b.source_key !== s.task.kind ||
      b.source_id !== s.task.id ||
      b.instrument_id !== s.task.instrument_id ||
      !utcTree(s.task) ||
      !sameClock(v.source_occurred_at, s.task.occurred_at)
    )
      return false;
    try {
      parseAlertItem(s.task, scope, v.detected_at);
    } catch {
      return false;
    }
    const mapped = { active: 'open', waiting: 'waiting', recovered: 'recovered', closed: 'closed' };
    if (v.state !== 'unverified' && v.state !== mapped[s.task.state as keyof typeof mapped])
      return false;
  } else if (b.source_type === 'scan') {
    if (
      s.task !== null ||
      s.monitor !== null ||
      b.instrument_id !== null ||
      !validScanEvidence(s.scan, v.detected_at) ||
      b.source_key !== s.scan.item.key ||
      b.source_scope !== s.scan.item.execution_scope ||
      b.source_id !== scanIds[s.scan.item.key]
    )
      return false;
    if (!sameClock(v.source_occurred_at, s.scan.item.last_scan ?? s.scan.item.started_at))
      return false;
    const i = s.scan.item;
    const mapped =
      ['late', 'missing', 'invalid', 'failed'].includes(i.state) || i.outcome === 'dispatch_errors'
        ? 'open'
        : i.state === 'fresh' && i.outcome === 'returned'
          ? 'recovered'
          : ['pending', 'running'].includes(i.state)
            ? 'waiting'
            : 'unverified';
    if (v.state !== 'unverified' && v.state !== mapped) return false;
    if (v.state !== 'unverified' && ['fresh', 'late', 'pending', 'running'].includes(i.state)) {
      const anchor = i.last_scan ?? i.started_at ?? s.scan.cycle_started_at;
      if (
        anchor === null ||
        micros(v.detected_at) - micros(anchor) <= 180_000_000n !== (i.state !== 'late')
      )
        return false;
    }
  } else if (b.source_type === 'monitor') {
    if (
      b.source_scope !== scope ||
      b.source_key !== 'source_snapshot' ||
      b.source_id !== monitorId ||
      b.instrument_id !== null ||
      s.task !== null ||
      s.scan !== null ||
      !object(s.monitor) ||
      !exact(s.monitor, ['reason_code']) ||
      s.monitor.reason_code !== 'INCIDENT_SOURCE_UNAVAILABLE'
    )
      return false;
    if (v.state !== 'unverified' || v.source_occurred_at !== null) return false;
  } else return false;
  const a = v.acknowledgement;
  return (
    a === null ||
    (object(a) &&
      exact(a, ['event_id', 'request_id', 'acknowledged_event_id', 'acknowledged_at']) &&
      a.event_id === v.event_id &&
      hash(a.acknowledged_event_id) &&
      a.acknowledged_event_id !== a.event_id &&
      uuid(a.request_id) &&
      utc(a.acknowledged_at) &&
      micros(a.acknowledged_at) === micros(v.recorded_at) &&
      v.version >= 2)
  );
}
const ordered = (a: IncidentRow, b: IncidentRow) =>
  micros(a.first_detected_at) > micros(b.first_detected_at) ||
  (micros(a.first_detected_at) === micros(b.first_detected_at) && a.incident_id > b.incident_id);

// Shared by the read-only event timeline; it does not infer current source health.
export function parseIncidentRow(value: unknown, scope: AlertScope, checked: string): IncidentRow {
  if (!['real', 'fixture'].includes(scope) || !utc(checked) || !row(value, scope, checked))
    throw invalid();
  return value;
}

export function parseIncidentPage(
  value: unknown,
  scope: AlertScope,
  status: IncidentFilter,
  continuation?: IncidentContinuation,
): IncidentPage {
  if (
    !['real', 'fixture'].includes(scope) ||
    !['unacknowledged', 'all'].includes(status) ||
    !object(value) ||
    !exact(value, [
      'scope',
      'checked_at',
      'history_complete',
      'watermark',
      'counts',
      'filtered_count',
      'items',
      'next_cursor',
    ]) ||
    value.scope !== scope ||
    !utc(value.checked_at) ||
    value.history_complete !== false ||
    !count(value.watermark) ||
    !object(value.counts) ||
    !exact(value.counts, countKeys) ||
    !Object.values(value.counts).every(count) ||
    !count(value.filtered_count) ||
    !Array.isArray(value.items) ||
    value.items.length > 20 ||
    !value.items.every((item) => row(item, scope, value.checked_at as string)) ||
    !(value.next_cursor === null || cursor(value.next_cursor))
  )
    throw invalid();
  const page = value as IncidentPage,
    c = page.counts;
  if (
    !count(c.unacknowledged + c.acknowledged) ||
    !count(states.reduce((sum, key) => sum + c[key], 0)) ||
    c.total !== c.unacknowledged + c.acknowledged ||
    c.total > page.watermark ||
    c.total !== states.reduce((sum, key) => sum + c[key], 0) ||
    c.historical > c.total ||
    page.filtered_count !== (status === 'all' ? c.total : c.unacknowledged) ||
    page.items.some(
      (item) =>
        item.version > page.watermark ||
        (status === 'unacknowledged' && item.acknowledgement !== null),
    ) ||
    states.some((state) => page.items.filter((item) => item.state === state).length > c[state]) ||
    page.items.filter((item) => item.acknowledgement !== null).length > c.acknowledged ||
    page.items.filter((item) => item.acknowledgement === null).length > c.unacknowledged ||
    page.items.filter((item) => item.history_terminal).length > c.historical ||
    new Set(page.items.map((item) => item.incident_id)).size !== page.items.length ||
    page.items.some((item, index) => index > 0 && !ordered(page.items[index - 1], item))
  )
    throw invalid();
  const seen = continuation?.seenIds.length ?? 0;
  if (
    page.items.length !== Math.min(20, page.filtered_count - seen) ||
    (page.next_cursor === null) !== (seen + page.items.length === page.filtered_count)
  )
    throw invalid();
  if (
    continuation &&
    (page.scope !== continuation.first.scope ||
      page.checked_at !== continuation.first.checked_at ||
      page.watermark !== continuation.first.watermark ||
      page.filtered_count !== continuation.first.filtered_count ||
      countKeys.some(
        (key) =>
          c[key as keyof IncidentCounts] !== continuation.first.counts[key as keyof IncidentCounts],
      ) ||
      continuation.seenIds.some((id) => page.items.some((item) => item.incident_id === id)) ||
      !page.items.length ||
      !ordered(continuation.previous, page.items[0]) ||
      page.next_cursor === continuation.cursor)
  )
    throw invalid();
  return page;
}

async function responseBody(response: Response): Promise<unknown> {
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    if (!response.ok) throw new IncidentApiError('INCIDENTS_UNAVAILABLE', response.status);
    throw invalid();
  }
  if (!response.ok) {
    const code =
      object(body) &&
      object(body.detail) &&
      typeof body.detail.code === 'string' &&
      /^[A-Z_]{1,64}$/.test(body.detail.code)
        ? body.detail.code
        : 'INCIDENTS_UNAVAILABLE';
    throw new IncidentApiError(code, response.status);
  }
  return body;
}
export async function getIncidents(
  scope: AlertScope,
  status: IncidentFilter,
  signal?: AbortSignal,
  continuation?: IncidentContinuation,
): Promise<IncidentPage> {
  if (
    !['real', 'fixture'].includes(scope) ||
    !['unacknowledged', 'all'].includes(status) ||
    (continuation &&
      (!cursor(continuation.cursor) ||
        continuation.first.scope !== scope ||
        !continuation.seenIds.length ||
        !continuation.seenIds.every(hash) ||
        new Set(continuation.seenIds).size !== continuation.seenIds.length ||
        continuation.seenIds.at(-1) !== continuation.previous.incident_id))
  )
    throw new IncidentApiError('INVALID_QUERY', 422);
  const params = new URLSearchParams({ scope, status, limit: '20' });
  if (continuation) params.set('cursor', continuation.cursor);
  const response = await apiFetch(`/api/v1/system/incidents?${params}`, {
    method: 'GET',
    cache: 'no-store',
    signal,
    headers: { Accept: 'application/json' },
  });
  const body = await responseBody(response);
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  return parseIncidentPage(body, scope, status, continuation);
}
export function parseAcknowledgeReceipt(
  value: unknown,
  row: IncidentRow,
  command: AcknowledgeCommand,
): AcknowledgeReceipt {
  if (
    !object(value) ||
    !exact(value, [
      'scope',
      'incident_id',
      'source_scope',
      'version',
      'event_id',
      'acknowledged_event_id',
      'request_id',
      'acknowledged_at',
    ]) ||
    value.scope !== command.scope ||
    value.incident_id !== row.incident_id ||
    value.source_scope !== row.binding.source_scope ||
    !count(value.version) ||
    value.version !== row.version + 1 ||
    !hash(value.event_id) ||
    value.event_id === command.expected_event_id ||
    value.acknowledged_event_id !== command.expected_event_id ||
    value.request_id !== command.request_id ||
    !utc(value.acknowledged_at) ||
    micros(value.acknowledged_at) < micros(row.recorded_at)
  )
    throw invalid();
  return value as AcknowledgeReceipt;
}
export async function acknowledgeIncident(
  scope: AlertScope,
  row: IncidentRow,
  requestId: string,
): Promise<AcknowledgeReceipt> {
  if (
    !['real', 'fixture'].includes(scope) ||
    !hash(row.incident_id) ||
    !hash(row.event_id) ||
    !uuid(requestId) ||
    ![scope, 'shared'].includes(row.binding.source_scope) ||
    row.acknowledgement !== null
  )
    throw new IncidentApiError('INVALID_QUERY', 422);
  const command: AcknowledgeCommand = {
    scope,
    expected_event_id: row.event_id,
    request_id: requestId,
  };
  // A browser abort cannot cancel a committed acknowledgement. Retries reuse requestId.
  const response = await apiFetch(`/api/v1/system/incidents/${row.incident_id}/acknowledgements`, {
    method: 'POST',
    cache: 'no-store',
    credentials: 'same-origin',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(command),
  });
  return parseAcknowledgeReceipt(await responseBody(response), row, command);
}
export function incidentError(error: unknown): string {
  if (error instanceof IncidentApiError) {
    if (error.status === 400) return '固定读取上下文已过期或无效，请刷新异常记录；未追加新的记录。';
    if (error.status === 403)
      return '当前服务不允许读取或知悉此范围的异常记录；TEST 金融记录需要隔离测试数据库。';
    if (error.status === 404) return '当前服务尚未提供此范围的异常记录，或该记录已不可访问。';
    if (error.status === 409)
      return '记录版本或固定读取上下文已变化，请刷新后重新核对；未自动知悉新版本。';
    if (error.code === 'INVALID_RESPONSE')
      return '异常记录响应未通过核验，未显示不可信主体或依据。';
    if (error.status === 422) return '本次请求未通过核验，请刷新记录后重新操作。';
  }
  return '暂时无法更新异常记录，请稍后重试；这不代表异常已经消失。';
}
export const incidentWithdrawn = (error: unknown) =>
  error instanceof IncidentApiError &&
  (error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE');
