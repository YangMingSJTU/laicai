import { apiFetch } from '../platform/api-fetch';
import { STOCK_DAILY_ID } from './stock-daily-api';

export type StockDailyRefresh = {
  contract: 'stock-daily-refresh/v1';
  instrument_id: typeof STOCK_DAILY_ID;
  checked_at: string;
  expires_at: string;
  collection_enabled: boolean;
  state:
    | 'disabled'
    | 'not_recorded'
    | 'in_progress'
    | 'unconfirmed'
    | 'scheduled'
    | 'retry_wait'
    | 'overdue';
  last_attempt_at: string | null;
  last_finished_at: string | null;
  last_success_at: string | null;
  next_attempt_at: string | null;
  consecutive_failures: number;
  outcome: 'in_progress' | 'published' | 'unchanged' | 'failed' | null;
  reason_code:
    | 'STOCK_DAILY_REFRESH_IN_PROGRESS'
    | 'STOCK_DAILY_REFRESH_PUBLISHED'
    | 'STOCK_DAILY_REFRESH_UNCHANGED'
    | 'STOCK_DAILY_REFRESH_SOURCE_REJECTED'
    | 'STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN'
    | 'STOCK_DAILY_REFRESH_FAILED'
    | null;
  snapshot_id: string | null;
  receipt_id: string | null;
};
export type StockDailyRefreshReading = {
  response: StockDailyRefresh;
  expiresAtMonotonic: number;
};
export class StockDailyRefreshApiError extends Error {
  constructor(
    readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    readonly status: number,
  ) {
    super(code);
  }
}
export const stockDailyRefreshKey = (id: string) => ['service', 'stock-daily-refresh', id] as const;
const invalid = () => new StockDailyRefreshApiError('INVALID_RESPONSE', 502);
const keys = [
  'contract',
  'instrument_id',
  'checked_at',
  'expires_at',
  'collection_enabled',
  'state',
  'last_attempt_at',
  'last_finished_at',
  'last_success_at',
  'next_attempt_at',
  'consecutive_failures',
  'outcome',
  'reason_code',
  'snapshot_id',
  'receipt_id',
];
function utc(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value.slice(0, 10) >= '1970-01-01' &&
    /^(?!0000)\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\\+00:00)$/.test(
      value,
    ) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(`${value.slice(0, 19)}Z`).toISOString().slice(0, 19) === value.slice(0, 19)
  );
}
const micros = (value: string) =>
  BigInt(Date.parse(value)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
export function parseStockDailyRefresh(value: unknown, id: string): StockDailyRefresh {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw invalid();
  const v = value as Record<string, unknown>;
  if (
    id !== STOCK_DAILY_ID ||
    Object.keys(v).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(v, key)) ||
    v.contract !== 'stock-daily-refresh/v1' ||
    v.instrument_id !== id ||
    !utc(v.checked_at) ||
    !utc(v.expires_at) ||
    typeof v.collection_enabled !== 'boolean' ||
    !Number.isSafeInteger(v.consecutive_failures) ||
    (v.consecutive_failures as number) < 0 ||
    (v.consecutive_failures as number) > 6 ||
    ![null, 'in_progress', 'published', 'unchanged', 'failed'].includes(
      v.outcome as string | null,
    ) ||
    ![
      null,
      'STOCK_DAILY_REFRESH_IN_PROGRESS',
      'STOCK_DAILY_REFRESH_PUBLISHED',
      'STOCK_DAILY_REFRESH_UNCHANGED',
      'STOCK_DAILY_REFRESH_SOURCE_REJECTED',
      'STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN',
      'STOCK_DAILY_REFRESH_FAILED',
    ].includes(v.reason_code as string | null) ||
    !(
      v.snapshot_id === null ||
      (typeof v.snapshot_id === 'string' && /^[a-f0-9]{64}$/.test(v.snapshot_id))
    )
  )
    throw invalid();
  for (const field of ['last_attempt_at', 'last_finished_at', 'last_success_at', 'next_attempt_at'])
    if (v[field] !== null && !utc(v[field])) throw invalid();
  if (
    !(
      v.receipt_id === null ||
      (typeof v.receipt_id === 'string' && /^[a-f0-9]{64}$/.test(v.receipt_id))
    )
  )
    throw invalid();
  const result = value as StockDailyRefresh;
  const checked = micros(result.checked_at),
    attempt = result.last_attempt_at === null ? null : micros(result.last_attempt_at),
    finished = result.last_finished_at === null ? null : micros(result.last_finished_at),
    success = result.last_success_at === null ? null : micros(result.last_success_at),
    next = result.next_attempt_at === null ? null : micros(result.next_attempt_at);
  if (
    (success === null) !== (result.snapshot_id === null) ||
    (success === null) !== (result.receipt_id === null) ||
    (attempt !== null && attempt > checked) ||
    (finished !== null && finished > checked) ||
    (success !== null && success > checked)
  )
    throw invalid();
  if (attempt === null) {
    if (
      finished !== null ||
      success !== null ||
      next !== null ||
      result.outcome !== null ||
      result.reason_code !== null ||
      result.consecutive_failures !== 0
    )
      throw invalid();
  } else {
    if (
      next === null ||
      next <= attempt ||
      result.outcome === null ||
      (success !== null && success > (finished ?? attempt))
    )
      throw invalid();
    if (result.outcome === 'in_progress' || result.outcome === 'failed') {
      if (result.outcome === 'failed' && result.consecutive_failures === 0) throw invalid();
      const scheduledFailure =
        result.outcome === 'in_progress'
          ? Math.min(result.consecutive_failures + 1, 6)
          : result.consecutive_failures;
      const interval = BigInt(Math.min(15 * 2 ** (scheduledFailure - 1), 360)) * 60_000_000n;
      if (next !== attempt + interval || (success !== null && success > attempt)) throw invalid();
    } else {
      if (finished === null) throw invalid();
      let scheduled =
        BigInt(Date.parse(`${result.last_finished_at!.slice(0, 10)}T09:35:00Z`)) * 1000n;
      if (scheduled <= finished) scheduled += 86_400_000_000n;
      if (next !== scheduled) throw invalid();
    }
    if (result.outcome === 'in_progress') {
      if (finished !== null || result.reason_code !== 'STOCK_DAILY_REFRESH_IN_PROGRESS')
        throw invalid();
    } else {
      if (finished === null || finished < attempt) throw invalid();
      if (result.outcome === 'failed') {
        if (
          result.consecutive_failures === 0 ||
          ![
            'STOCK_DAILY_REFRESH_SOURCE_REJECTED',
            'STOCK_DAILY_REFRESH_ACCESS_WITHDRAWN',
            'STOCK_DAILY_REFRESH_FAILED',
          ].includes(String(result.reason_code))
        )
          throw invalid();
      } else if (
        result.consecutive_failures !== 0 ||
        success !== finished ||
        result.snapshot_id === null ||
        result.reason_code !==
          (result.outcome === 'published'
            ? 'STOCK_DAILY_REFRESH_PUBLISHED'
            : 'STOCK_DAILY_REFRESH_UNCHANGED')
      )
        throw invalid();
    }
  }
  const expected = !result.collection_enabled
    ? 'disabled'
    : attempt === null
      ? 'not_recorded'
      : result.outcome === 'in_progress' && checked < attempt + 90_000_000n
        ? 'in_progress'
        : next !== null && checked >= next
          ? 'overdue'
          : result.outcome === 'in_progress'
            ? 'unconfirmed'
            : result.outcome === 'failed'
              ? 'retry_wait'
              : 'scheduled';
  if (result.state !== expected) throw invalid();
  let expiry = checked + 60_000_000n;
  if (result.collection_enabled && next !== null && next > checked && next < expiry) expiry = next;
  if (
    result.collection_enabled &&
    result.outcome === 'in_progress' &&
    attempt !== null &&
    attempt + 90_000_000n > checked &&
    attempt + 90_000_000n < expiry
  )
    expiry = attempt + 90_000_000n;
  if (micros(result.expires_at) !== expiry) throw invalid();
  return result;
}
export async function getStockDailyRefresh(
  id: string,
  signal?: AbortSignal,
): Promise<StockDailyRefreshReading> {
  if (id !== STOCK_DAILY_ID) throw new StockDailyRefreshApiError('INVALID_OPTIONS', 422);
  signal?.throwIfAborted();
  const started = performance.now();
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/instruments/${encodeURIComponent(id)}/stock-daily-refresh`, {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
    signal?.throwIfAborted();
  } catch (error) {
    signal?.throwIfAborted();
    if (error instanceof StockDailyRefreshApiError) throw error;
    throw new StockDailyRefreshApiError('UNAVAILABLE', 0);
  }
  if (response.status !== 200) throw new StockDailyRefreshApiError('UNAVAILABLE', response.status);
  if (
    response.redirected ||
    !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
  )
    throw invalid();
  let body: unknown;
  try {
    const raw = await response.text();
    if (raw.length > 32_768) throw invalid();
    body = JSON.parse(raw);
  } catch {
    signal?.throwIfAborted();
    throw invalid();
  }
  signal?.throwIfAborted();
  const parsed = parseStockDailyRefresh(body, id);
  return {
    response: parsed,
    expiresAtMonotonic:
      started + Number(micros(parsed.expires_at) - micros(parsed.checked_at)) / 1000,
  };
}
