import { apiFetch } from '../platform/api-fetch';
import { FUND_PROFILE_ID } from './fund-profile-api';

export type FundProfileRefresh = {
  contract: 'fund-profile-refresh/v1';
  instrument_id: typeof FUND_PROFILE_ID;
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
    | 'PROFILE_REFRESH_IN_PROGRESS'
    | 'PROFILE_REFRESH_PUBLISHED'
    | 'PROFILE_REFRESH_UNCHANGED'
    | 'PROFILE_SOURCE_REJECTED'
    | 'PROFILE_ACCESS_WITHDRAWN'
    | 'PROFILE_REFRESH_FAILED'
    | null;
  snapshot_id: string | null;
};
export type FundProfileRefreshReading = {
  response: FundProfileRefresh;
  expiresAtMonotonic: number;
};
export class FundProfileRefreshApiError extends Error {
  constructor(
    readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    readonly status: number,
  ) {
    super(code);
  }
}
export const fundProfileRefreshKey = (id: string) =>
  ['service', 'fund-profile-refresh', id] as const;
const invalid = () => new FundProfileRefreshApiError('INVALID_RESPONSE', 502);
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
];
function utc(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value.slice(0, 10) >= '1970-01-01' &&
    /^(?!0000)\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(
      value,
    ) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(`${value.slice(0, 19)}Z`).toISOString().slice(0, 19) === value.slice(0, 19)
  );
}
const micros = (value: string) =>
  BigInt(Date.parse(value)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
export function parseFundProfileRefresh(value: unknown, id: string): FundProfileRefresh {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw invalid();
  const v = value as Record<string, unknown>;
  if (
    id !== FUND_PROFILE_ID ||
    Object.keys(v).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(v, key)) ||
    v.contract !== 'fund-profile-refresh/v1' ||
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
      'PROFILE_REFRESH_IN_PROGRESS',
      'PROFILE_REFRESH_PUBLISHED',
      'PROFILE_REFRESH_UNCHANGED',
      'PROFILE_SOURCE_REJECTED',
      'PROFILE_ACCESS_WITHDRAWN',
      'PROFILE_REFRESH_FAILED',
    ].includes(v.reason_code as string | null) ||
    !(
      v.snapshot_id === null ||
      (typeof v.snapshot_id === 'string' && /^[a-f0-9]{64}$/.test(v.snapshot_id))
    )
  )
    throw invalid();
  for (const field of ['last_attempt_at', 'last_finished_at', 'last_success_at', 'next_attempt_at'])
    if (v[field] !== null && !utc(v[field])) throw invalid();
  const result = value as FundProfileRefresh;
  const checked = micros(result.checked_at),
    attempt = result.last_attempt_at === null ? null : micros(result.last_attempt_at),
    finished = result.last_finished_at === null ? null : micros(result.last_finished_at),
    success = result.last_success_at === null ? null : micros(result.last_success_at),
    next = result.next_attempt_at === null ? null : micros(result.next_attempt_at);
  if (
    (success === null) !== (result.snapshot_id === null) ||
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
    } else if (finished === null || next !== finished + 43_200_000_000n) throw invalid();
    if (result.outcome === 'in_progress') {
      if (finished !== null || result.reason_code !== 'PROFILE_REFRESH_IN_PROGRESS')
        throw invalid();
    } else {
      if (finished === null || finished < attempt) throw invalid();
      if (result.outcome === 'failed') {
        if (
          result.consecutive_failures === 0 ||
          ![
            'PROFILE_SOURCE_REJECTED',
            'PROFILE_ACCESS_WITHDRAWN',
            'PROFILE_REFRESH_FAILED',
          ].includes(String(result.reason_code))
        )
          throw invalid();
      } else if (
        result.consecutive_failures !== 0 ||
        success !== finished ||
        result.snapshot_id === null ||
        result.reason_code !==
          (result.outcome === 'published'
            ? 'PROFILE_REFRESH_PUBLISHED'
            : 'PROFILE_REFRESH_UNCHANGED')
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
export async function getFundProfileRefresh(
  id: string,
  signal?: AbortSignal,
): Promise<FundProfileRefreshReading> {
  if (id !== FUND_PROFILE_ID) throw new FundProfileRefreshApiError('INVALID_OPTIONS', 422);
  const started = performance.now();
  const response = await apiFetch(`/api/v1/instruments/${encodeURIComponent(id)}/profile-refresh`, {
    method: 'GET',
    cache: 'no-store',
    headers: { Accept: 'application/json' },
    signal,
  });
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  if (!response.ok) throw new FundProfileRefreshApiError('UNAVAILABLE', response.status);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw invalid();
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  const parsed = parseFundProfileRefresh(body, id);
  return {
    response: parsed,
    expiresAtMonotonic:
      started + Number(micros(parsed.expires_at) - micros(parsed.checked_at)) / 1000,
  };
}
