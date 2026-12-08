import { apiFetch } from './api-fetch';
import type { AlertScope } from './alerts-api';

export const SCAN_COVERAGE = [
  'market_collection',
  'registered_observation',
  'market_research',
  'fund_distributions',
  'fund_profiles',
  'fund_cash_sources',
  'stock_profiles',
  'stock_daily',
  'backtest',
  'prediction',
  'corporate_action',
  'account_valuation',
  'account_comparison',
  'decision_window',
  'order_confirmation',
] as const;
export type ScanKey = (typeof SCAN_COVERAGE)[number];
export const FINANCIAL_SCANS: readonly ScanKey[] = [
  'corporate_action',
  'account_valuation',
  'account_comparison',
  'decision_window',
  'order_confirmation',
];
export const SCAN_SCOPES: Record<ScanKey, 'real' | 'fixture' | 'shared'> = {
  market_collection: 'real',
  registered_observation: 'real',
  market_research: 'shared',
  fund_distributions: 'real',
  fund_profiles: 'real',
  fund_cash_sources: 'real',
  stock_profiles: 'real',
  stock_daily: 'real',
  backtest: 'shared',
  prediction: 'shared',
  corporate_action: 'shared',
  account_valuation: 'shared',
  account_comparison: 'shared',
  decision_window: 'shared',
  order_confirmation: 'shared',
};
export const SCAN_REASONS = {
  fresh: 'RECENT_SCAN',
  late: 'SCAN_OVERDUE',
  missing: 'SCAN_NOT_RECORDED',
  invalid: 'SCAN_RECORD_INVALID',
  disabled: 'COMPONENT_DISABLED',
  not_scheduled: 'COMPONENT_OTHER_SCOPE',
  pending: 'SCAN_PENDING',
  running: 'SCAN_RUNNING',
  failed: 'SCAN_RAISED',
} as const;
export type ScanItem = {
  key: ScanKey;
  state: keyof typeof SCAN_REASONS;
  last_scan: string | null;
  reason_code:
    | (typeof SCAN_REASONS)[keyof typeof SCAN_REASONS]
    | 'SCAN_CONFIGURATION_MISMATCH'
    | 'REAL_SIMULATION_NOT_SCHEDULED'
    | 'RESEARCH_ONLY_NOT_SCHEDULED';
  execution_scope: 'real' | 'fixture' | 'shared';
  started_at: string | null;
  outcome: null | 'returned' | 'dispatch_errors' | 'raised';
};
export type ScansResponse = {
  scope: AlertScope;
  checked_at: string;
  expires_at: string;
  threshold_seconds: 180;
  coverage: ScanKey[];
  items: ScanItem[];
  worker_mode: null | 'full' | 'research_only';
  configuration_match: 'matched' | 'mismatch' | 'unrecorded';
  cycle_started_at: string | null;
};
// Client validity belongs to the reading, never to the server's immutable DTO.
export type ScansReading = { response: ScansResponse; expiresAtMonotonic: number };
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: Record<string, unknown>, fields: string[]) =>
  Object.keys(v).length === fields.length && fields.every((field) => field in v);
function instant(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(
      value,
    ) &&
    !value.startsWith('0000') &&
    Number.isFinite(Date.parse(value)) &&
    new Date(`${value.slice(0, 19)}Z`).toISOString().slice(0, 19) === value.slice(0, 19) &&
    (value.endsWith('Z') || /[+-](?:[01]\d|2[0-3]):[0-5]\d$/.test(value))
  );
}
const micros = (value: string) =>
  BigInt(Date.parse(value)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
const utc = (value: unknown): value is string => instant(value) && /(?:Z|[+-]00:00)$/.test(value);

export class ScansApiError extends Error {
  constructor(
    readonly code: 'INVALID_QUERY' | 'INVALID_RESPONSE' | 'SCANS_UNAVAILABLE',
    readonly status = 503,
  ) {
    super(code);
    this.name = 'ScansApiError';
  }
}
const invalid = () => new ScansApiError('INVALID_RESPONSE');

export function parseScansResponse(value: unknown, scope: AlertScope): ScansResponse {
  if (
    !['real', 'fixture'].includes(scope) ||
    !object(value) ||
    !exact(value, [
      'scope',
      'checked_at',
      'expires_at',
      'threshold_seconds',
      'coverage',
      'items',
      'worker_mode',
      'configuration_match',
      'cycle_started_at',
    ]) ||
    value.scope !== scope ||
    !utc(value.checked_at) ||
    !utc(value.expires_at) ||
    value.threshold_seconds !== 180 ||
    !Array.isArray(value.coverage) ||
    value.coverage.length !== SCAN_COVERAGE.length ||
    !SCAN_COVERAGE.every((key, index) => (value.coverage as unknown[])[index] === key) ||
    !Array.isArray(value.items) ||
    value.items.length !== SCAN_COVERAGE.length ||
    ![null, 'full', 'research_only'].includes(value.worker_mode as null | string) ||
    typeof value.configuration_match !== 'string' ||
    !['matched', 'mismatch', 'unrecorded'].includes(value.configuration_match) ||
    (value.worker_mode === null) !== (value.cycle_started_at === null) ||
    (value.worker_mode === null) !== (value.configuration_match === 'unrecorded') ||
    (value.cycle_started_at !== null && !utc(value.cycle_started_at)) ||
    (scope === 'fixture' && value.configuration_match === 'mismatch')
  )
    throw invalid();
  const checked = micros(value.checked_at);
  const cycle = value.cycle_started_at === null ? null : micros(value.cycle_started_at as string);
  if (cycle !== null && cycle > checked) throw invalid();
  let expires = checked + 60_000_000n;
  let mismatches = 0;
  for (const [index, item] of value.items.entries()) {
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
      item.key !== SCAN_COVERAGE[index] ||
      typeof item.state !== 'string' ||
      !Object.hasOwn(SCAN_REASONS, item.state) ||
      item.execution_scope !== SCAN_SCOPES[SCAN_COVERAGE[index]] ||
      !(item.started_at === null || utc(item.started_at)) ||
      !(item.last_scan === null || utc(item.last_scan)) ||
      ![null, 'returned', 'dispatch_errors', 'raised'].includes(item.outcome as null | string)
    )
      throw invalid();
    if (
      item.outcome === 'dispatch_errors' &&
      ![
        'market_research',
        'corporate_action',
        'account_valuation',
        'account_comparison',
        'decision_window',
      ].includes(String(item.key))
    )
      throw invalid();
    const skip =
      scope === 'fixture' && item.execution_scope === 'real'
        ? 'COMPONENT_OTHER_SCOPE'
        : value.worker_mode === 'research_only' && FINANCIAL_SCANS.includes(item.key as ScanKey)
          ? 'RESEARCH_ONLY_NOT_SCHEDULED'
          : null;
    if (skip !== null) {
      if (
        item.state !== 'not_scheduled' ||
        item.reason_code !== skip ||
        item.last_scan !== null ||
        item.started_at !== null ||
        item.outcome !== null
      )
        throw invalid();
      continue;
    }
    if (item.state === 'not_scheduled') throw invalid();
    if (item.reason_code === 'SCAN_CONFIGURATION_MISMATCH') {
      if (
        scope !== 'real' ||
        value.configuration_match !== 'mismatch' ||
        item.state !== 'invalid' ||
        ![
          'market_collection',
          'fund_distributions',
          'fund_profiles',
          'fund_cash_sources',
          'stock_profiles',
          'stock_daily',
        ].includes(String(item.key))
      )
        throw invalid();
      mismatches += 1;
    } else if (item.reason_code !== SCAN_REASONS[item.state as ScanItem['state']]) throw invalid();
    if (['missing', 'invalid', 'disabled'].includes(item.state)) {
      if (
        item.last_scan !== null ||
        item.started_at !== null ||
        item.outcome !== null ||
        (item.state === 'disabled' &&
          (cycle === null ||
            ![
              'market_collection',
              'fund_distributions',
              'fund_profiles',
              'fund_cash_sources',
              'stock_profiles',
              'stock_daily',
            ].includes(String(item.key))))
      )
        throw invalid();
      continue;
    }
    if (cycle === null) throw invalid();
    const started = item.started_at === null ? null : micros(item.started_at as string);
    const finished = item.last_scan === null ? null : micros(item.last_scan as string);
    if (
      (started !== null && (started < cycle || started > checked)) ||
      (finished !== null && (started === null || finished < started || finished > checked))
    )
      throw invalid();
    if (item.state === 'failed') {
      if (started === null || finished === null || item.outcome !== 'raised') throw invalid();
      continue;
    }
    let anchor: bigint;
    if (item.state === 'fresh' || (item.state === 'late' && item.outcome !== null)) {
      if (
        started === null ||
        finished === null ||
        !['returned', 'dispatch_errors'].includes(String(item.outcome))
      )
        throw invalid();
      anchor = finished;
    } else {
      if (
        finished !== null ||
        item.outcome !== null ||
        (item.state === 'pending' && started !== null) ||
        (item.state === 'running' && started === null)
      )
        throw invalid();
      anchor = started ?? cycle;
    }
    const age = checked - anchor;
    if (item.state === 'late' ? age <= 180_000_000n : age > 180_000_000n) throw invalid();
    if (item.state !== 'late' && anchor + 180_000_000n < expires) expires = anchor + 180_000_000n;
  }
  if ((value.configuration_match === 'mismatch') !== mismatches > 0) throw invalid();
  if (micros(value.expires_at) !== expires) throw invalid();
  return value as ScansResponse;
}

export async function getScans(scope: AlertScope, signal?: AbortSignal): Promise<ScansReading> {
  if (!['real', 'fixture'].includes(scope)) throw new ScansApiError('INVALID_QUERY', 422);
  const started = performance.now();
  const response = await apiFetch(`/api/v1/system/scans?${new URLSearchParams({ scope })}`, {
    method: 'GET',
    cache: 'no-store',
    headers: { Accept: 'application/json' },
    signal,
  });
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  // No server error text, token, environment or private reason enters the UI.
  if (!response.ok) throw new ScansApiError('SCANS_UNAVAILABLE', response.status);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw invalid();
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  const parsed = parseScansResponse(body, scope);
  const lifetimeMs = Number(micros(parsed.expires_at) - micros(parsed.checked_at)) / 1000;
  return { response: parsed, expiresAtMonotonic: started + lifetimeMs };
}

export function scansError(error: unknown): string {
  if (error instanceof ScansApiError) {
    if (error.status === 404) return '当前服务尚未提供扫描状态；其他页面功能仍可使用。';
    if (error.status === 403) return '当前服务不允许读取此范围的扫描状态。';
    if (error.code === 'INVALID_RESPONSE') return '扫描响应未通过核验，当前状态待核对。';
  }
  return '暂时无法读取扫描状态，当前状态待核对；不代表后台没有异常。';
}
