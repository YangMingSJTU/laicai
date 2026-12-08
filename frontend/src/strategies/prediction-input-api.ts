import { apiFetch } from '../platform/api-fetch';
import { StrategyApiError, type Release } from './api';
import type { StrategyObservation } from './observation-api';

export const INPUT_CHECK_REASONS = {
  target: ['PREDICTION_TARGET_REQUIRED'],
  sealed_input: [
    'SEALED_INPUT_INVALID',
    'SOURCE_NOT_VERIFIED',
    'CALENDAR_NOT_APPROVED',
    'IDENTITY_NOT_VERIFIED',
    'SOURCE_COVERAGE_INCOMPLETE',
    'SEALED_INPUT_UNAVAILABLE',
  ],
  registered_observation: [
    'REGISTERED_PROOF_INVALID',
    'FORMAL_OBSERVATION_REQUIRED',
    'OBSERVATION_INSUFFICIENT',
    'INSTANCE_REVISION_MISMATCH',
    'OBSERVATION_EXPIRED',
    'REGISTERED_INPUT_NOT_CHECKED',
  ],
  calendar_target: [
    'TARGET_NOT_CONFIGURED',
    'CALENDAR_INPUT_NOT_CHECKED',
    'FUTURE_CALENDAR_INCOMPLETE',
    'TARGET_CALENDAR_INVALID',
    'CALENDAR_COVERAGE_ENDED',
  ],
  formal_window: [
    'FORMAL_WINDOW_NOT_CHECKED',
    'FORMAL_OBSERVATION_REQUIRED',
    'OUTSIDE_FORMAL_WINDOW',
    'HISTORICAL_REQUIRES_BACKFILL',
    'OBSERVATION_EXPIRED',
  ],
  prediction_use: [
    'FIXTURE_PREVIEW_ONLY',
    'REAL_PREDICTION_NOT_APPROVED',
    'SOURCE_INPUT_NOT_CHECKED',
  ],
  strategy_intent: ['STRATEGY_NOT_RUNNING', 'RESEARCH_DISABLED', 'INSTANCE_UNAVAILABLE'],
} as const;
export type InputCheckCategory = keyof typeof INPUT_CHECK_REASONS;
export type InputCheckReason = (typeof INPUT_CHECK_REASONS)[InputCheckCategory][number];
export type InputCheck = {
  category: InputCheckCategory;
  status: 'verified' | 'blocked' | 'not_checked';
  reason_code: InputCheckReason | null;
};
type RecordStatus = 'verified' | 'invalid' | 'not_checked';
export type PredictionInputPreview = {
  contract: 'prediction-input-preview/v1';
  release_id: string;
  strategy_observation_id: string;
  instrument_id: string;
  config_hash: string;
  code_hash: string;
  data_mode: 'real' | 'fixture';
  checked_at: string;
  expires_at: string;
  status: 'blocked' | 'not_checked';
  reason_code: 'PREVIEW_BLOCKED' | 'ISSUANCE_TRANSACTION_NOT_RUN';
  snapshot_id: string;
  source_observation_id: string;
  calendar_snapshot_id: string;
  instance_revision: number | null;
  observation_instance_revision: number;
  input_context_hash: string;
  observation: Pick<
    StrategyObservation,
    'kind' | 'status' | 'decision_date' | 'generated_at' | 'recorded_at' | 'valid_until'
  >;
  market: {
    record_status: RecordStatus;
    sample_count: number | null;
    coverage_start: string | null;
    coverage_end: string | null;
    received_at: string | null;
  };
  calendar: {
    record_status: RecordStatus;
    calendar_id: string | null;
    evidence_hash: string | null;
    coverage_start: string | null;
    coverage_end: string | null;
    session_count: number | null;
    as_of: string | null;
  };
  target: {
    status: 'resolved' | 'unavailable';
    horizon_sessions: number | null;
    start_date: string | null;
    end_date: string | null;
    start_close_at: string | null;
    end_close_at: string | null;
  };
  checks: InputCheck[];
  limitations: string[];
};

const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const text = (v: unknown): v is string => typeof v === 'string' && v.trim().length > 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const positive = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) > 0;
const oneOf = (v: unknown, list: readonly string[]) => typeof v === 'string' && list.includes(v);
function keys(v: unknown, expected: readonly string[]): v is Record<string, unknown> {
  return (
    object(v) &&
    Object.keys(v).length === expected.length &&
    expected.every((key) => Object.hasOwn(v, key))
  );
}
// Preserve Python microseconds when checking the 60-second contract boundary.
function instant(v: unknown): v is string {
  if (
    typeof v !== 'string' ||
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(v)
  )
    return false;
  const parsed = Date.parse(v);
  return Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 19) === v.slice(0, 19);
}
function micros(v: string): bigint {
  const fraction = v.match(/\.(\d+)/)?.[1] ?? '';
  return BigInt(Date.parse(`${v.slice(0, 19)}Z`)) * 1000n + BigInt(fraction.padEnd(6, '0'));
}
const day = (v: unknown): v is string =>
  typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) && instant(`${v}T00:00:00Z`);
const range = (start: unknown, end: unknown) => day(start) && day(end) && start <= end;
const recordStatus = (v: unknown) => oneOf(v, ['verified', 'invalid', 'not_checked']);
function market(v: unknown, selected: StrategyObservation, checkedAt: string) {
  if (
    !keys(v, ['record_status', 'sample_count', 'coverage_start', 'coverage_end', 'received_at']) ||
    !recordStatus(v.record_status)
  )
    return false;
  if (v.record_status !== 'verified')
    return ['sample_count', 'coverage_start', 'coverage_end', 'received_at'].every(
      (key) => v[key] === null,
    );
  return (
    positive(v.sample_count) &&
    v.sample_count === selected.inputs.sample_count &&
    range(v.coverage_start, v.coverage_end) &&
    v.coverage_end === selected.decision_date &&
    instant(v.received_at) &&
    instant(selected.inputs.cutoff) &&
    micros(v.received_at) <= micros(selected.inputs.cutoff) &&
    micros(v.received_at) <= micros(checkedAt)
  );
}
function calendar(v: unknown, selected: StrategyObservation, checkedAt: string) {
  const fields = [
    'calendar_id',
    'evidence_hash',
    'coverage_start',
    'coverage_end',
    'session_count',
    'as_of',
  ];
  if (!keys(v, ['record_status', ...fields]) || !recordStatus(v.record_status)) return false;
  if (v.record_status !== 'verified') return fields.every((key) => v[key] === null);
  return (
    text(v.calendar_id) &&
    v.calendar_id === selected.inputs.calendar_id &&
    hash(v.evidence_hash) &&
    v.evidence_hash === selected.inputs.calendar_evidence_hash &&
    range(v.coverage_start, v.coverage_end) &&
    positive(v.session_count) &&
    instant(v.as_of) &&
    micros(v.as_of) <= micros(checkedAt)
  );
}
function target(v: unknown, release: Release, selected: StrategyObservation) {
  const dates = ['start_date', 'end_date', 'start_close_at', 'end_close_at'];
  if (
    !keys(v, ['status', 'horizon_sessions', ...dates]) ||
    !oneOf(v.status, ['resolved', 'unavailable'])
  )
    return false;
  const configured = release.config.prediction_target;
  if (!configured)
    return (
      v.status === 'unavailable' &&
      v.horizon_sessions === null &&
      dates.every((key) => v[key] === null)
    );
  if (
    !positive(v.horizon_sessions) ||
    v.horizon_sessions > 60 ||
    v.horizon_sessions !== configured.horizon_sessions
  )
    return false;
  if (v.status === 'unavailable') return dates.every((key) => v[key] === null);
  return (
    range(v.start_date, v.end_date) &&
    v.start_date === selected.decision_date &&
    v.start_date !== v.end_date &&
    instant(v.start_close_at) &&
    instant(v.end_close_at) &&
    instant(selected.inputs.cutoff) &&
    micros(v.start_close_at) <= micros(selected.inputs.cutoff) &&
    micros(v.start_close_at) < micros(v.end_close_at)
  );
}
const categories = Object.keys(INPUT_CHECK_REASONS) as InputCheckCategory[];
function check(v: unknown, category: InputCheckCategory) {
  return (
    keys(v, ['category', 'status', 'reason_code']) &&
    v.category === category &&
    oneOf(v.status, ['verified', 'blocked', 'not_checked']) &&
    (v.status === 'verified'
      ? v.reason_code === null
      : oneOf(v.reason_code, INPUT_CHECK_REASONS[category]))
  );
}
function valid(
  v: unknown,
  release: Release,
  selected: StrategyObservation,
): v is PredictionInputPreview {
  if (
    !keys(v, [
      'contract',
      'release_id',
      'strategy_observation_id',
      'instrument_id',
      'config_hash',
      'code_hash',
      'data_mode',
      'checked_at',
      'expires_at',
      'status',
      'reason_code',
      'snapshot_id',
      'source_observation_id',
      'calendar_snapshot_id',
      'instance_revision',
      'observation_instance_revision',
      'input_context_hash',
      'observation',
      'market',
      'calendar',
      'target',
      'checks',
      'limitations',
    ]) ||
    v.contract !== 'prediction-input-preview/v1' ||
    v.release_id !== release.id ||
    !hash(v.strategy_observation_id) ||
    v.strategy_observation_id !== selected.id ||
    v.instrument_id !== release.config.instrument_ids[0] ||
    !hash(v.config_hash) ||
    v.config_hash !== release.config_hash ||
    !hash(v.code_hash) ||
    v.code_hash !== release.code_hash ||
    v.data_mode !== (release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real') ||
    !instant(v.checked_at) ||
    !instant(v.expires_at) ||
    micros(v.expires_at) <= micros(v.checked_at) ||
    micros(v.expires_at) - micros(v.checked_at) > 60_000_000n ||
    !oneOf(v.status, ['blocked', 'not_checked']) ||
    !hash(v.snapshot_id) ||
    v.snapshot_id !== selected.inputs.snapshot_id ||
    !hash(v.source_observation_id) ||
    v.source_observation_id !== selected.inputs.source_observation_id ||
    !hash(v.calendar_snapshot_id) ||
    v.calendar_snapshot_id !== selected.inputs.calendar_snapshot_id ||
    !(v.instance_revision === null || positive(v.instance_revision)) ||
    !positive(v.observation_instance_revision) ||
    v.observation_instance_revision !== selected.instance_revision ||
    !hash(v.input_context_hash) ||
    !keys(v.observation, [
      'kind',
      'status',
      'decision_date',
      'generated_at',
      'recorded_at',
      'valid_until',
    ]) ||
    !['kind', 'status', 'decision_date', 'generated_at', 'recorded_at', 'valid_until'].every(
      (key) =>
        (v.observation as Record<string, unknown>)[key] ===
        selected[key as keyof StrategyObservation],
    ) ||
    !oneOf(v.observation.kind, ['formal', 'initialization']) ||
    !oneOf(v.observation.status, ['valid', 'insufficient']) ||
    !day(v.observation.decision_date) ||
    !instant(v.observation.generated_at) ||
    !instant(v.observation.recorded_at) ||
    !instant(v.observation.valid_until) ||
    micros(v.observation.generated_at) > micros(v.observation.recorded_at) ||
    micros(v.observation.recorded_at) >= micros(v.observation.valid_until) ||
    micros(v.observation.recorded_at) > micros(v.checked_at) ||
    !market(v.market, selected, v.checked_at) ||
    !calendar(v.calendar, selected, v.checked_at) ||
    !target(v.target, release, selected) ||
    !Array.isArray(v.checks) ||
    v.checks.length !== categories.length ||
    !v.checks.every((item, index) => check(item, categories[index])) ||
    !Array.isArray(v.limitations) ||
    !v.limitations.every(text)
  )
    return false;
  const checks = v.checks as InputCheck[];
  const blocked = checks.some((item) => item.status === 'blocked');
  if (
    v.status !== (blocked ? 'blocked' : 'not_checked') ||
    v.reason_code !== (blocked ? 'PREVIEW_BLOCKED' : 'ISSUANCE_TRANSACTION_NOT_RUN')
  )
    return false;
  if ((checks[0].status === 'verified') !== Boolean(release.config.prediction_target)) return false;
  if (
    (checks[3].status === 'verified') !==
    ((v.target as Record<string, unknown>).status === 'resolved')
  )
    return false;
  if (
    checks[2].status === 'verified' &&
    (v.observation.kind !== 'formal' ||
      v.observation.status !== 'valid' ||
      v.instance_revision !== v.observation_instance_revision ||
      micros(v.observation.valid_until as string) <= micros(v.checked_at))
  )
    return false;
  if (
    (checks[1].status === 'verified' || checks[2].status === 'verified') &&
    ((v.market as Record<string, unknown>).record_status !== 'verified' ||
      (v.calendar as Record<string, unknown>).record_status !== 'verified')
  )
    return false;
  if (
    v.data_mode === 'fixture' &&
    (checks[5].status !== 'not_checked' || checks[5].reason_code !== 'FIXTURE_PREVIEW_ONLY')
  )
    return false;
  if (v.data_mode === 'real' && checks[5].reason_code === 'FIXTURE_PREVIEW_ONLY') return false;
  return true;
}
export function parsePredictionInputPreview(
  value: unknown,
  release: Release,
  selected: StrategyObservation,
): PredictionInputPreview {
  if (!valid(value, release, selected)) throw new StrategyApiError(0, 'INVALID_RESPONSE');
  return value;
}
export async function getPredictionInputPreview(
  release: Release,
  selected: StrategyObservation,
  signal?: AbortSignal,
) {
  if (!hash(selected.id)) throw new StrategyApiError(0, 'INVALID_RESPONSE');
  const query = new URLSearchParams({ strategy_observation_id: selected.id });
  let response: Response;
  try {
    response = await apiFetch(
      `/api/v1/predictions/releases/${encodeURIComponent(release.id)}/input-preview?${query}`,
      { method: 'GET', cache: 'no-store', signal },
    );
  } catch (error) {
    if (object(error) && error.name === 'AbortError') throw error;
    throw new StrategyApiError(0, 'NETWORK_ERROR');
  }
  const value: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = object(value) && object(value.detail) ? value.detail : null;
    throw new StrategyApiError(
      response.status,
      text(detail?.code) ? detail.code : 'INPUT_PREVIEW_UNAVAILABLE',
    );
  }
  return parsePredictionInputPreview(value, release, selected);
}
export function inputPreviewError(error: unknown): string {
  if (error instanceof StrategyApiError) {
    if (error.code === 'INPUT_SELECTION_CHANGED')
      return '当前观察在核对期间再次变化，已停止有限重取；请手动重新核对。';
    if (error.code === 'INVALID_RESPONSE')
      return '返回的身份、封存事实或核对合同不一致，已撤下本次结果。';
    if (error.status === 403) return '当前来源或读取权限已受限，已撤下核对结果；不会尝试发行。';
    if (error.status === 404) return '所选发布或精确观察已不可读取，已撤下核对结果。';
  }
  return '输入核对暂不可用，已撤下旧结果；未执行发行、入队或来源采集。';
}
