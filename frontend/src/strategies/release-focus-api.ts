import { getRelease, StrategyApiError, type Release } from './api';
import { isPredictionTarget } from './prediction-target';

export type ReleaseFocusTarget = {
  releaseId: string;
  scope: 'real' | 'fixture';
  instrumentId: string;
};
const uuid = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const integer = (value: unknown, low: number, high = Number.MAX_SAFE_INTEGER): value is number =>
  Number.isSafeInteger(value) && Number(value) >= low && Number(value) <= high;
const bounded = (value: unknown, maximum: number, nonblank = true): value is string =>
  typeof value === 'string' && value.length <= maximum && (!nonblank || value.trim().length > 0);
function utc(value: string): bigint | null {
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);
  if (!match) return null;
  const base = Date.parse(`${match[1]}Z`);
  if (!Number.isFinite(base) || new Date(base).toISOString().slice(0, 19) !== match[1]) return null;
  return BigInt(base) * 1_000n + BigInt((match[2] ?? '').padEnd(6, '0'));
}
function units(value: unknown): bigint | null {
  if (typeof value !== 'string') return null;
  // Registered parameters preserve Decimal strings, including exponent syntax.
  // Validate the same exact scale without changing the sealed display value.
  const match = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/.exec(
    value.trim().replaceAll('_', ''),
  );
  if (!match) return null;
  const fraction = match[3] ?? match[4] ?? '';
  const power = Number(match[5] ?? 0) - fraction.length;
  if (!Number.isSafeInteger(power) || power < -10) return null;
  const digits = `${match[2] ?? '0'}${fraction}`.replace(/^0+/, '') || '0';
  if (digits === '0') return 0n;
  if (match[1] === '-' || digits.length + power > 2) return null;
  return BigInt(digits) * 10n ** BigInt(power + 10);
}
const ONE = 10_000_000_000n;
export function validReleaseFocusTarget(target: ReleaseFocusTarget): boolean {
  return (
    uuid(target.releaseId) &&
    (target.scope === 'real' || target.scope === 'fixture') &&
    typeof target.instrumentId === 'string' &&
    target.instrumentId.length <= 64 &&
    /^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(target.instrumentId) &&
    target.instrumentId.startsWith('TEST:') === (target.scope === 'fixture')
  );
}
export class ReleaseFocusError extends Error {
  constructor(
    public status: number,
    public code: 'INVALID_TARGET' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
  ) {
    super(code);
  }
}
export function parseFocusedRelease(value: Release, target: ReleaseFocusTarget): Release {
  if (!validReleaseFocusTarget(target)) throw new ReleaseFocusError(422, 'INVALID_TARGET');
  const config = value.config;
  const published = utc(value.published_at);
  const instanceUpdated = utc(value.instance.updated_at);
  const visibilityUpdated = utc(value.lifecycle.updated_at);
  const maximum = units(config.risk.max_position_weight);
  const reserve = units(config.risk.min_cash_weight);
  const parameters = config.parameters;
  let history = 0;
  let validParameters = false;
  if (config.algorithm_id === 'dual-ma') {
    validParameters =
      Object.keys(parameters).sort().join(',') === 'fast_period,slow_period' &&
      integer(parameters.fast_period, 1, 251) &&
      integer(parameters.slow_period, 2, 252) &&
      parameters.fast_period < parameters.slow_period;
    history = Number(parameters.slow_period);
  } else if (config.algorithm_id === 'price-momentum') {
    const threshold = units(parameters.threshold_ratio);
    validParameters =
      Object.keys(parameters).sort().join(',') === 'lookback,threshold_ratio' &&
      integer(parameters.lookback, 1, 252) &&
      threshold !== null &&
      threshold <= ONE / 2n;
    history = Number(parameters.lookback) + 1;
  }
  const prediction = config.prediction_target;
  if (
    value.id !== target.releaseId ||
    !uuid(value.id) ||
    !uuid(value.draft_id) ||
    !integer(value.version, 1) ||
    !integer(value.draft_revision, 1) ||
    value.strategy_version_id !== `strategy:${value.draft_id}:v${value.version}` ||
    !hash(value.code_hash) ||
    !hash(value.config_hash) ||
    published === null ||
    instanceUpdated === null ||
    visibilityUpdated === null ||
    instanceUpdated < published ||
    visibilityUpdated < published ||
    value.instance.release_id !== value.id ||
    value.lifecycle.release_id !== value.id ||
    !integer(value.instance.revision, 1) ||
    !integer(value.lifecycle.revision, 1) ||
    typeof value.archived !== 'boolean' ||
    value.lifecycle.archived !== value.archived ||
    config.instrument_ids.length !== 1 ||
    config.instrument_ids[0] !== target.instrumentId ||
    !bounded(config.name, 80) ||
    !bounded(config.hypothesis, 2_000) ||
    !bounded(config.note, 2_000, false) ||
    !validParameters ||
    !integer(config.minimum_history, history, 5_000) ||
    maximum === null ||
    reserve === null ||
    maximum > ONE ||
    reserve > ONE ||
    maximum + reserve > ONE ||
    !integer(config.timing.delay_minutes, 30, 180) ||
    !integer(config.timing.deadline_minutes, 60, 360) ||
    config.timing.delay_minutes >= config.timing.deadline_minutes ||
    !integer(config.timing.max_data_delay_sessions, 0, 5) ||
    !isPredictionTarget(prediction) ||
    (prediction != null &&
      Object.keys(prediction).sort().join(',') !==
        'down_threshold,horizon_sessions,kind,price_basis,return_basis,up_threshold')
  )
    throw new ReleaseFocusError(502, 'INVALID_RESPONSE');
  return value;
}
function aborted(signal?: AbortSignal) {
  if (signal?.aborted) throw new DOMException('The read was aborted', 'AbortError');
}
export async function getFocusedRelease(target: ReleaseFocusTarget, signal?: AbortSignal) {
  if (!validReleaseFocusTarget(target)) throw new ReleaseFocusError(422, 'INVALID_TARGET');
  aborted(signal);
  try {
    const value = await getRelease(target.releaseId, signal);
    aborted(signal);
    return parseFocusedRelease(value, target);
  } catch (error) {
    aborted(signal);
    if (error instanceof ReleaseFocusError) throw error;
    if (error instanceof Error && error.name === 'AbortError') throw error;
    throw new ReleaseFocusError(
      error instanceof StrategyApiError ? error.status : 0,
      error instanceof StrategyApiError && error.code === 'INVALID_RESPONSE'
        ? 'INVALID_RESPONSE'
        : 'UNAVAILABLE',
    );
  }
}
