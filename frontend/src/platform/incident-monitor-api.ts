import { apiFetch } from './api-fetch';
import type { AlertScope } from './alerts-api';

export const MONITOR_STATES = [
  'disabled',
  'starting',
  'queued',
  'running',
  'recorded',
  'delivery_pending',
  'source_unavailable',
  'busy',
  'failed',
  'stopping',
  'stopped',
  'late',
] as const;
export type MonitorAttempt = {
  cycle: number;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
  outcome:
    | 'queued'
    | 'running'
    | 'recorded'
    | 'delivery_pending'
    | 'source_unavailable'
    | 'busy'
    | 'failed';
};
export type MonitorCommit = {
  cycle: number;
  source_checked_at: string;
  confirmed_at: string;
  source_outcome: 'sampled' | 'unavailable';
  delivery_outcome: 'no_pending' | 'pending';
};
export type IncidentMonitorStatus = {
  contract: 'platform-incident-monitor/v2';
  scope: AlertScope;
  authority: 'serving_api';
  observer_context: string;
  history_complete: false;
  checked_at: string;
  valid_until: string;
  interval_seconds: 60;
  stale_after_seconds: 180;
  process_started_at: string;
  enabled: boolean;
  state: (typeof MONITOR_STATES)[number];
  attempt: MonitorAttempt | null;
  last_commit: MonitorCommit | null;
};
export type MonitorReading = { response: IncidentMonitorStatus; expiresAtMonotonic: number };
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: Record<string, unknown>, keys: string[]) =>
  Object.keys(v).length === keys.length && keys.every((key) => key in v);
const cycle = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v > 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const oneOf = <T extends string>(v: unknown, values: readonly T[]): v is T =>
  typeof v === 'string' && values.includes(v as T);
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
export class IncidentMonitorApiError extends Error {
  constructor(
    readonly code: 'INVALID_QUERY' | 'INVALID_RESPONSE' | 'MONITOR_UNAVAILABLE',
    readonly status = 503,
  ) {
    super(code);
    this.name = 'IncidentMonitorApiError';
  }
}
const invalid = () => new IncidentMonitorApiError('INVALID_RESPONSE', 502);
export const monitorWithdrawn = (error: unknown) =>
  error instanceof IncidentMonitorApiError &&
  (error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE');

export function parseIncidentMonitor(value: unknown, scope: AlertScope): IncidentMonitorStatus {
  if (
    !oneOf(scope, ['real', 'fixture']) ||
    !object(value) ||
    !exact(value, [
      'contract',
      'scope',
      'authority',
      'observer_context',
      'history_complete',
      'checked_at',
      'valid_until',
      'interval_seconds',
      'stale_after_seconds',
      'process_started_at',
      'enabled',
      'state',
      'attempt',
      'last_commit',
    ]) ||
    value.contract !== 'platform-incident-monitor/v2' ||
    value.scope !== scope ||
    value.authority !== 'serving_api' ||
    !hash(value.observer_context) ||
    value.history_complete !== false ||
    !utc(value.checked_at) ||
    !utc(value.valid_until) ||
    !utc(value.process_started_at) ||
    value.interval_seconds !== 60 ||
    value.stale_after_seconds !== 180 ||
    typeof value.enabled !== 'boolean' ||
    !oneOf(value.state, MONITOR_STATES)
  )
    throw invalid();
  const checked = micros(value.checked_at),
    started = micros(value.process_started_at),
    until = micros(value.valid_until);
  if (
    started > checked ||
    until <= checked ||
    until > checked + 60_000_000n ||
    (!value.enabled &&
      (value.state !== 'disabled' || value.attempt !== null || value.last_commit !== null)) ||
    (value.enabled && value.state === 'disabled')
  )
    throw invalid();
  const attempt = value.attempt;
  if (attempt !== null) {
    if (
      !object(attempt) ||
      !exact(attempt, ['cycle', 'queued_at', 'started_at', 'finished_at', 'outcome']) ||
      !cycle(attempt.cycle) ||
      !utc(attempt.queued_at) ||
      !oneOf(attempt.outcome, [
        'queued',
        'running',
        'recorded',
        'delivery_pending',
        'source_unavailable',
        'busy',
        'failed',
      ]) ||
      !(attempt.started_at === null || utc(attempt.started_at)) ||
      !(attempt.finished_at === null || utc(attempt.finished_at))
    )
      throw invalid();
    const queued = micros(attempt.queued_at),
      entry = attempt.started_at === null ? null : micros(attempt.started_at as string),
      finished = attempt.finished_at === null ? null : micros(attempt.finished_at as string);
    if (
      queued < started ||
      queued > checked ||
      (entry !== null && (entry < queued || entry > checked)) ||
      (finished !== null && (finished < (entry ?? queued) || finished > checked))
    )
      throw invalid();
    if (
      attempt.outcome === 'queued'
        ? entry !== null || finished !== null
        : attempt.outcome === 'running'
          ? entry === null || finished !== null
          : attempt.outcome === 'failed'
            ? finished === null
            : entry === null || finished === null
    )
      throw invalid();
  }
  const commit = value.last_commit;
  if (commit !== null) {
    if (
      !object(commit) ||
      !exact(commit, [
        'cycle',
        'source_checked_at',
        'confirmed_at',
        'source_outcome',
        'delivery_outcome',
      ]) ||
      !cycle(commit.cycle) ||
      !utc(commit.source_checked_at) ||
      !utc(commit.confirmed_at) ||
      !oneOf(commit.source_outcome, ['sampled', 'unavailable']) ||
      !oneOf(commit.delivery_outcome, ['no_pending', 'pending']) ||
      !object(attempt) ||
      commit.cycle > (attempt.cycle as number) ||
      micros(commit.source_checked_at) < started ||
      micros(commit.source_checked_at) > micros(commit.confirmed_at) ||
      micros(commit.confirmed_at) > checked ||
      (commit.cycle === attempt.cycle &&
        (!oneOf(attempt.outcome, ['recorded', 'delivery_pending', 'source_unavailable']) ||
          !utc(attempt.started_at) ||
          !utc(attempt.finished_at) ||
          micros(commit.confirmed_at) !== micros(attempt.finished_at) ||
          micros(commit.source_checked_at) < micros(attempt.started_at)))
    )
      throw invalid();
  }
  if (
    object(attempt) &&
    oneOf(attempt.outcome, ['recorded', 'delivery_pending', 'source_unavailable']) &&
    (!object(commit) ||
      commit.cycle !== attempt.cycle ||
      attempt.outcome !==
        (commit.source_outcome === 'unavailable'
          ? 'source_unavailable'
          : commit.delivery_outcome === 'pending'
            ? 'delivery_pending'
            : 'recorded'))
  )
    throw invalid();
  if (value.enabled) {
    if (value.state === 'starting' && (attempt !== null || commit !== null)) throw invalid();
    if (
      !oneOf(value.state, ['starting', 'late', 'stopping', 'stopped']) &&
      (!object(attempt) || value.state !== attempt.outcome)
    )
      throw invalid();
    if (
      value.state === 'stopped' &&
      object(attempt) &&
      oneOf(attempt.outcome, ['queued', 'running'])
    )
      throw invalid();
    if (!oneOf(value.state, ['late', 'stopping', 'stopped'])) {
      const anchor = object(attempt)
        ? (attempt.finished_at ?? attempt.started_at ?? attempt.queued_at)
        : value.process_started_at;
      const remaining = 180_000_000n - (checked - micros(anchor as string));
      if (remaining <= 0n || until > checked + (remaining < 60_000_000n ? remaining : 60_000_000n))
        throw invalid();
    }
  }
  return value as IncidentMonitorStatus;
}

export async function getIncidentMonitor(
  scope: AlertScope,
  signal?: AbortSignal,
): Promise<MonitorReading> {
  if (!oneOf(scope, ['real', 'fixture'])) throw new IncidentMonitorApiError('INVALID_QUERY', 422);
  const started = performance.now();
  const response = await apiFetch(
    `/api/v1/system/incident-monitor?${new URLSearchParams({ scope })}`,
    {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    },
  );
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  if (!response.ok) throw new IncidentMonitorApiError('MONITOR_UNAVAILABLE', response.status);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    throw invalid();
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  const parsed = parseIncidentMonitor(body, scope);
  return {
    response: parsed,
    expiresAtMonotonic:
      started + Number(micros(parsed.valid_until) - micros(parsed.checked_at)) / 1000,
  };
}
export function monitorError(error: unknown): string {
  if (error instanceof IncidentMonitorApiError) {
    if (error.status === 403) return '本 API 不允许读取此范围的监测状态；历史记录权限独立核验。';
    if (error.status === 404) return '当前 API 尚未提供监测状态，不能据此判断监测已启用。';
    if (error.code === 'INVALID_RESPONSE')
      return '监测状态响应未通过核验，未使用原状态或不可信依据。';
  }
  return '暂时无法核对本 API 监测状态；旧状态不再作为当前依据，不代表异常消失。';
}
