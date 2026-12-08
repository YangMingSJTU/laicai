import { apiFetch } from '../platform/api-fetch';
import { FUND_CASH_YIELD_ID } from './fund-cash-yield-api';
import { coverageMicros } from './market-coverage-api';

export type FundCashRecovery = {
  contract: 'fund-cash-recovery-status/v1';
  state: 'scheduled' | 'due' | 'consumed';
  request_id: string;
  original_attempt_id: string;
  original_attempt_at: string;
  approved_at: string;
  next_attempt_at: string;
  consumed_at: string | null;
  new_attempt_id: string | null;
};
export type FundCashRefresh = {
  contract: 'fund-cash-refresh/v2';
  instrument_id: typeof FUND_CASH_YIELD_ID;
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
    | 'FUND_CASH_REFRESH_IN_PROGRESS'
    | 'FUND_CASH_REFRESH_PUBLISHED'
    | 'FUND_CASH_REFRESH_UNCHANGED'
    | 'FUND_CASH_REFRESH_SOURCE_REJECTED'
    | 'FUND_CASH_REFRESH_ACCESS_WITHDRAWN'
    | 'FUND_CASH_REFRESH_FAILED'
    | null;
  snapshot_id: string | null;
  receipt_id: string | null;
  current_attempt_id: string | null;
  recovery: FundCashRecovery | null;
};
export type FundCashRefreshReading = { response: FundCashRefresh; expiresAtMonotonic: number };
export class FundCashRefreshApiError extends Error {
  constructor(
    readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    readonly status = 502,
  ) {
    super(code);
  }
}
export const fundCashRefreshKey = (id: string) => ['service', 'fund-cash-refresh', id] as const;
const invalid = (): never => {
  throw new FundCashRefreshApiError('INVALID_RESPONSE');
};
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
  'current_attempt_id',
  'recovery',
];
const recoveryKeys = [
  'contract',
  'state',
  'request_id',
  'original_attempt_id',
  'original_attempt_at',
  'approved_at',
  'next_attempt_at',
  'consumed_at',
  'new_attempt_id',
];
const failedReasons = [
  'FUND_CASH_REFRESH_SOURCE_REJECTED',
  'FUND_CASH_REFRESH_ACCESS_WITHDRAWN',
  'FUND_CASH_REFRESH_FAILED',
];
const hash = (v: unknown): v is string =>
  typeof v === 'string' && v.length === 64 && /^[a-f0-9]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && v.length === 32 && /^[a-f0-9]{32}$/.test(v);
function micros(v: unknown): bigint {
  const value = coverageMicros(v);
  return value !== null && value >= 0n ? value : invalid();
}
const day = 86_400_000_000n;
function nextDaily(finished: bigint) {
  const candidate = (finished / day) * day + 57_900_000_000n; // strictly next 16:05 UTC
  return candidate > finished ? candidate : candidate + day;
}
// This is a persisted plan, never a process-exit probe or permission to retry.
function recoveryDeadline(v: Record<string, unknown>, attempt: bigint | null, checked: bigint) {
  if (v.current_attempt_id !== null && (!uuid(v.current_attempt_id) || attempt === null))
    return invalid();
  if (v.recovery === null) return null;
  if (typeof v.recovery !== 'object' || Array.isArray(v.recovery)) return invalid();
  const r = v.recovery as Record<string, unknown>;
  if (
    Object.keys(r).length !== recoveryKeys.length ||
    !recoveryKeys.every((key) => Object.hasOwn(r, key)) ||
    r.contract !== 'fund-cash-recovery-status/v1' ||
    !uuid(r.request_id) ||
    !uuid(r.original_attempt_id) ||
    !uuid(v.current_attempt_id)
  )
    return invalid();
  const original = micros(r.original_attempt_at),
    approved = micros(r.approved_at),
    next = micros(r.next_attempt_at);
  if (original > approved || approved > checked || next !== nextDaily(approved)) return invalid();
  if (r.state === 'consumed') {
    const consumed = micros(r.consumed_at);
    if (
      !uuid(r.new_attempt_id) ||
      r.new_attempt_id === r.original_attempt_id ||
      next > consumed ||
      consumed > checked ||
      attempt === null ||
      attempt < consumed ||
      v.current_attempt_id === r.original_attempt_id ||
      (v.current_attempt_id === r.new_attempt_id) !== (attempt === consumed)
    )
      return invalid();
    return null;
  }
  if (
    r.state !== (checked < next ? 'scheduled' : 'due') ||
    r.consumed_at !== null ||
    r.new_attempt_id !== null ||
    v.current_attempt_id !== r.original_attempt_id ||
    attempt !== original ||
    v.outcome !== 'in_progress'
  )
    return invalid();
  return next > checked ? next : null;
}
export function parseFundCashRefresh(value: unknown, id: string): FundCashRefresh {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return invalid();
  const v = value as Record<string, unknown>;
  if (
    id !== FUND_CASH_YIELD_ID ||
    Object.keys(v).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(v, key)) ||
    v.contract !== 'fund-cash-refresh/v2' ||
    v.instrument_id !== id ||
    typeof v.collection_enabled !== 'boolean' ||
    !Number.isSafeInteger(v.consecutive_failures) ||
    Number(v.consecutive_failures) < 0 ||
    Number(v.consecutive_failures) > 6 ||
    ![null, 'in_progress', 'published', 'unchanged', 'failed'].includes(
      v.outcome as string | null,
    ) ||
    ![
      null,
      'FUND_CASH_REFRESH_IN_PROGRESS',
      'FUND_CASH_REFRESH_PUBLISHED',
      'FUND_CASH_REFRESH_UNCHANGED',
      ...failedReasons,
    ].includes(v.reason_code as string | null) ||
    !(v.snapshot_id === null || hash(v.snapshot_id)) ||
    !(v.receipt_id === null || hash(v.receipt_id))
  )
    return invalid();
  const checked = micros(v.checked_at),
    expires = micros(v.expires_at),
    attempt = v.last_attempt_at === null ? null : micros(v.last_attempt_at),
    finished = v.last_finished_at === null ? null : micros(v.last_finished_at),
    success = v.last_success_at === null ? null : micros(v.last_success_at),
    next = v.next_attempt_at === null ? null : micros(v.next_attempt_at);
  if (
    (success === null) !== (v.snapshot_id === null) ||
    (success === null) !== (v.receipt_id === null) ||
    [attempt, finished, success].some((time) => time !== null && time > checked)
  )
    return invalid();
  if (attempt === null) {
    if (
      finished !== null ||
      success !== null ||
      next !== null ||
      v.outcome !== null ||
      v.reason_code !== null ||
      v.consecutive_failures !== 0
    )
      return invalid();
  } else if (v.outcome === 'published' || v.outcome === 'unchanged') {
    if (
      finished === null ||
      finished < attempt ||
      success !== finished ||
      v.consecutive_failures !== 0 ||
      v.snapshot_id === null ||
      v.reason_code !== `FUND_CASH_REFRESH_${v.outcome.toUpperCase()}` ||
      next !== nextDaily(finished)
    )
      return invalid();
  } else if (v.outcome === 'in_progress') {
    if (
      finished !== null ||
      next !== null ||
      v.reason_code !== 'FUND_CASH_REFRESH_IN_PROGRESS' ||
      (success !== null && success > attempt)
    )
      return invalid();
  } else if (v.outcome === 'failed') {
    if (
      finished === null ||
      finished < attempt ||
      v.consecutive_failures === 0 ||
      !failedReasons.includes(String(v.reason_code)) ||
      (success !== null && success > attempt) ||
      next !==
        finished +
          BigInt(Math.min(15 * 2 ** (Number(v.consecutive_failures) - 1), 360)) * 60_000_000n
    )
      return invalid();
  } else return invalid();
  const expected = !v.collection_enabled
    ? 'disabled'
    : attempt === null
      ? 'not_recorded'
      : v.outcome === 'in_progress'
        ? checked < attempt + 90_000_000n
          ? 'in_progress'
          : 'unconfirmed'
        : next !== null && checked >= next
          ? 'overdue'
          : v.outcome === 'failed'
            ? 'retry_wait'
            : 'scheduled';
  if (v.state !== expected) return invalid();
  const recoveryNext = recoveryDeadline(v, attempt, checked);
  let expiry = checked + 60_000_000n;
  if (v.collection_enabled && next !== null && next > checked && next < expiry) expiry = next;
  if (
    v.collection_enabled &&
    v.outcome === 'in_progress' &&
    attempt !== null &&
    attempt + 90_000_000n > checked &&
    attempt + 90_000_000n < expiry
  )
    expiry = attempt + 90_000_000n;
  // Independent recovery transitions still expire when this API's collector is off.
  if (recoveryNext !== null && recoveryNext < expiry) expiry = recoveryNext;
  if (expires !== expiry) return invalid();
  return value as FundCashRefresh;
}
export async function getFundCashRefresh(
  id: string,
  signal?: AbortSignal,
): Promise<FundCashRefreshReading> {
  if (id !== FUND_CASH_YIELD_ID) throw new FundCashRefreshApiError('INVALID_OPTIONS', 422);
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  const started = performance.now();
  const response = await apiFetch(
    `/api/v1/instruments/${encodeURIComponent(id)}/fund-cash-refresh`,
    {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    },
  );
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  if (!response.ok) throw new FundCashRefreshApiError('UNAVAILABLE', response.status);
  let body: unknown;
  try {
    const text = await response.text();
    if (text.length > 16_384) return invalid();
    body = JSON.parse(text);
  } catch {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    return invalid();
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  const parsed = parseFundCashRefresh(body, id),
    checked = micros(parsed.checked_at),
    expires = micros(parsed.expires_at),
    now = BigInt(Date.now()) * 1000n,
    received = performance.now();
  // Date.now has millisecond precision; no future millisecond is admitted.
  if (checked > now + 999n) return invalid();
  return {
    response: parsed,
    expiresAtMonotonic:
      received +
      Math.max(
        0,
        Math.min(
          Number(expires - checked) / 1000 - Math.max(0, received - started),
          Number(expires - now) / 1000,
        ),
      ),
  };
}
