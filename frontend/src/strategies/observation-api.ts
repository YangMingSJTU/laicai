import { apiFetch } from '../platform/api-fetch';
import { StrategyApiError, type Algorithm, type Release, type StrategyInstance } from './api';

export type ObservationIdentity = {
  release_id: string;
  instrument_id: string;
  strategy_version_id: string;
  algorithm_id: Algorithm;
  config_hash: string;
  code_hash: string;
  data_mode: 'real' | 'fixture';
};
export type StrategyObservation = ObservationIdentity & {
  id: string;
  kind: 'formal' | 'initialization';
  status: 'valid' | 'insufficient';
  direction: 'bullish' | 'bearish' | 'neutral' | null;
  target_weight: string | null;
  cash_weight: string | null;
  reason_code: string | null;
  decision_date: string;
  generated_at: string;
  recorded_at: string;
  valid_until: string;
  explanation: string;
  metrics: { key: string; label: string; value: string; unit: 'price' | 'ratio' | 'integer' }[];
  limitations: string[];
  inputs: {
    snapshot_id: string;
    input_hash: string;
    calendar_id: string;
    cutoff: string;
    sample_count: number;
    source_observation_id: string;
    calendar_snapshot_id: string;
    calendar_evidence_hash: string;
    sources: { source_id: string; evidence_hash: string; evidence_refs: string[] }[];
  };
  run_id: string;
  attempt: number;
  instance_revision: number;
  contract_hash: string;
};
export type ObservationRuntime = ObservationIdentity & {
  checked_at: string;
  instance: StrategyInstance;
  worker_status: 'online' | 'late' | 'unknown';
  worker_last_scan: string | null;
  registered: boolean;
  last_run: {
    id: string;
    status: 'queued' | 'running' | 'retry_wait' | 'succeeded' | 'failed' | 'missed' | 'blocked';
    decision_date: string;
    kind: StrategyObservation['kind'];
    attempt: number;
    updated_at: string;
    reason_code: string | null;
  } | null;
  next_window: { decision_date: string; window_start: string; window_end: string } | null;
  next_retry_at: string | null;
  latest_observation: StrategyObservation | null;
};
export type StrategyObservationPage = ObservationIdentity & {
  context: string;
  as_of: string;
  items: StrategyObservation[];
  next_cursor: string | null;
};
export type ObservationCursor = { context: string; cursor: string; asOf: string };

const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === 'string' && value.length > 0;
const oneOf = (value: unknown, values: readonly string[]) =>
  typeof value === 'string' && values.includes(value);
const count = (value: unknown): value is number =>
  Number.isSafeInteger(value) && Number(value) >= 0;
const positive = (value: unknown) => count(value) && value > 0;
const hash = (value: unknown) => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const nullableText = (value: unknown) => value === null || text(value);
const decimal = (value: unknown): value is string =>
  typeof value === 'string' && /^-?\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value));
// Configured indicator thresholds may retain Decimal scientific notation. This
// display-only boundary is deliberately separate from ordinary-decimal weights.
const metricNumber = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(value) &&
  Number.isFinite(Number(value));
const weight = (value: unknown): value is string =>
  decimal(value) && Number(value) >= 0 && Number(value) <= 1;
function instant(value: unknown): value is string {
  if (
    typeof value !== 'string' ||
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value)
  )
    return false;
  const parsed = Date.parse(value);
  return (
    Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 19) === value.slice(0, 19)
  );
}
function day(value: unknown): value is string {
  return (
    typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) && instant(`${value}T00:00:00Z`)
  );
}
function identity(value: Record<string, unknown>, release: Release) {
  return (
    value.release_id === release.id &&
    value.instrument_id === release.config.instrument_ids[0] &&
    value.strategy_version_id === release.strategy_version_id &&
    value.algorithm_id === release.config.algorithm_id &&
    hash(value.config_hash) &&
    value.config_hash === release.config_hash &&
    hash(value.code_hash) &&
    value.code_hash === release.code_hash &&
    value.data_mode === (release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real')
  );
}
function metric(value: unknown) {
  return (
    record(value) &&
    text(value.key) &&
    text(value.label) &&
    metricNumber(value.value) &&
    oneOf(value.unit, ['price', 'ratio', 'integer']) &&
    (value.unit !== 'price' || Number(value.value) > 0) &&
    (value.unit !== 'integer' ||
      (Number.isSafeInteger(Number(value.value)) && Number(value.value) >= 0))
  );
}
export function isStrategyObservation(
  value: unknown,
  release: Release,
): value is StrategyObservation {
  if (
    !record(value) ||
    !identity(value, release) ||
    !text(value.id) ||
    !oneOf(value.kind, ['formal', 'initialization']) ||
    !oneOf(value.status, ['valid', 'insufficient']) ||
    !day(value.decision_date) ||
    !instant(value.generated_at) ||
    !instant(value.recorded_at) ||
    !instant(value.valid_until) ||
    !text(value.explanation) ||
    !nullableText(value.reason_code) ||
    !Array.isArray(value.metrics) ||
    !value.metrics.every(metric) ||
    new Set(value.metrics.map((item) => (item as { key: string }).key)).size !==
      value.metrics.length ||
    !Array.isArray(value.limitations) ||
    !value.limitations.every(text) ||
    !record(value.inputs) ||
    !text(value.inputs.snapshot_id) ||
    !hash(value.inputs.input_hash) ||
    !text(value.inputs.calendar_id) ||
    !instant(value.inputs.cutoff) ||
    !positive(value.inputs.sample_count) ||
    !hash(value.inputs.source_observation_id) ||
    !hash(value.inputs.calendar_snapshot_id) ||
    !hash(value.inputs.calendar_evidence_hash) ||
    !Array.isArray(value.inputs.sources) ||
    value.inputs.sources.length === 0 ||
    !value.inputs.sources.every(
      (source) =>
        record(source) &&
        text(source.source_id) &&
        hash(source.evidence_hash) &&
        Array.isArray(source.evidence_refs) &&
        source.evidence_refs.length > 0 &&
        source.evidence_refs.every(text),
    ) ||
    new Set(
      value.inputs.sources.map((source) => {
        const evidence = source as { source_id: string; evidence_hash: string };
        return `${evidence.source_id}:${evidence.evidence_hash}`;
      }),
    ).size !== value.inputs.sources.length ||
    !text(value.run_id) ||
    !positive(value.attempt) ||
    !positive(value.instance_revision) ||
    !hash(value.contract_hash)
  )
    return false;
  if (
    Date.parse(value.generated_at) < Date.parse(value.inputs.cutoff) ||
    Date.parse(value.generated_at) >= Date.parse(value.valid_until) ||
    Date.parse(value.recorded_at) < Date.parse(value.generated_at) ||
    Date.parse(value.recorded_at) >= Date.parse(value.valid_until)
  )
    return false;
  if (value.status === 'insufficient')
    return (
      value.direction === null &&
      value.target_weight === null &&
      value.cash_weight === null &&
      text(value.reason_code) &&
      value.metrics.length === 0
    );
  return (
    value.reason_code === null &&
    oneOf(value.direction, ['bullish', 'bearish', 'neutral']) &&
    weight(value.target_weight) &&
    weight(value.cash_weight) &&
    Math.abs(Number(value.target_weight) + Number(value.cash_weight) - 1) < 1e-9 &&
    Number(value.target_weight) <= Number(release.config.risk.max_position_weight) + 1e-9 &&
    Number(value.cash_weight) >= Number(release.config.risk.min_cash_weight) - 1e-9
  );
}
const observation = isStrategyObservation;
function instance(value: unknown, release: Release): value is StrategyInstance {
  return (
    record(value) &&
    value.release_id === release.id &&
    positive(value.revision) &&
    oneOf(value.desired_state, ['disabled', 'running', 'paused', 'stopped']) &&
    oneOf(value.actual_state, ['disabled', 'running', 'paused', 'stopped', 'blocked']) &&
    nullableText(value.reason_code) &&
    typeof value.reason === 'string' &&
    instant(value.updated_at)
  );
}
export function isObservationRuntime(
  value: unknown,
  release: Release,
): value is ObservationRuntime {
  if (
    !record(value) ||
    !identity(value, release) ||
    !instant(value.checked_at) ||
    !instance(value.instance, release) ||
    !oneOf(value.worker_status, ['online', 'late', 'unknown']) ||
    !(value.worker_last_scan === null || instant(value.worker_last_scan)) ||
    typeof value.registered !== 'boolean' ||
    !(value.next_retry_at === null || instant(value.next_retry_at)) ||
    !(value.latest_observation === null || observation(value.latest_observation, release))
  )
    return false;
  if (
    value.worker_status === 'online' &&
    (value.worker_last_scan === null ||
      Date.parse(value.worker_last_scan as string) > Date.parse(value.checked_at) ||
      Date.parse(value.checked_at) - Date.parse(value.worker_last_scan as string) > 180_000)
  )
    return false;
  if (
    value.last_run !== null &&
    (!record(value.last_run) ||
      !text(value.last_run.id) ||
      !oneOf(value.last_run.status, [
        'queued',
        'running',
        'retry_wait',
        'succeeded',
        'failed',
        'missed',
        'blocked',
      ]) ||
      !day(value.last_run.decision_date) ||
      !oneOf(value.last_run.kind, ['formal', 'initialization']) ||
      !count(value.last_run.attempt) ||
      !instant(value.last_run.updated_at) ||
      !nullableText(value.last_run.reason_code))
  )
    return false;
  if (
    value.next_window !== null &&
    (!record(value.next_window) ||
      !day(value.next_window.decision_date) ||
      !instant(value.next_window.window_start) ||
      !instant(value.next_window.window_end) ||
      Date.parse(value.next_window.window_start) >= Date.parse(value.next_window.window_end))
  )
    return false;
  if (
    value.latest_observation !== null &&
    Date.parse((value.latest_observation as StrategyObservation).recorded_at) >
      Date.parse(value.checked_at)
  )
    return false;
  return (
    value.instance.actual_state !== 'running' ||
    (value.instance.desired_state === 'running' &&
      value.worker_status === 'online' &&
      value.registered &&
      (value.last_run !== null ||
        (value.latest_observation !== null &&
          (value.latest_observation as StrategyObservation).instance_revision ===
            value.instance.revision)))
  );
}
const runtime = isObservationRuntime;
function page(
  value: unknown,
  release: Release,
  cursor?: ObservationCursor,
): value is StrategyObservationPage {
  return (
    record(value) &&
    identity(value, release) &&
    text(value.context) &&
    instant(value.as_of) &&
    (!cursor || (value.context === cursor.context && value.as_of === cursor.asOf)) &&
    Array.isArray(value.items) &&
    value.items.every(
      (item) =>
        observation(item, release) &&
        Date.parse(item.recorded_at) <= Date.parse(value.as_of as string),
    ) &&
    new Set(value.items.map((item) => (item as StrategyObservation).id)).size ===
      value.items.length &&
    nullableText(value.next_cursor) &&
    (!value.next_cursor || value.items.length > 0)
  );
}
async function read(path: string, signal?: AbortSignal): Promise<unknown> {
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/strategies${path}`, { signal });
  } catch (error) {
    if (
      typeof error === 'object' &&
      error !== null &&
      'name' in error &&
      error.name === 'AbortError'
    )
      throw error;
    throw new StrategyApiError(0, 'NETWORK_ERROR');
  }
  const value: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = record(value) && record(value.detail) ? value.detail : null;
    throw new StrategyApiError(
      response.status,
      text(detail?.code) ? detail.code : 'OBSERVATIONS_UNAVAILABLE',
    );
  }
  return value;
}
export const observationRuntimeKey = (release: Release) =>
  [
    'strategy-observation',
    'runtime',
    release.id,
    release.strategy_version_id,
    release.config.instrument_ids[0],
    release.config.algorithm_id,
    release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
    release.config_hash,
    release.code_hash,
  ] as const;
export async function getObservationRuntime(release: Release, signal?: AbortSignal) {
  const value = await read(`/releases/${encodeURIComponent(release.id)}/runtime`, signal);
  if (!runtime(value, release)) throw new StrategyApiError(0, 'INVALID_RESPONSE');
  return value;
}
export async function getStrategyObservationPage(
  release: Release,
  cursor?: ObservationCursor,
  signal?: AbortSignal,
) {
  const query = new URLSearchParams({ limit: '20' });
  if (cursor) {
    query.set('context', cursor.context);
    query.set('cursor', cursor.cursor);
  }
  const value = await read(
    `/releases/${encodeURIComponent(release.id)}/observations?${query}`,
    signal,
  );
  if (!page(value, release, cursor)) throw new StrategyApiError(0, 'INVALID_RESPONSE');
  return value;
}
