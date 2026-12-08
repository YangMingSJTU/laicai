import { apiFetch } from '../platform/api-fetch';
import { MarketApiError, type Instrument } from '../market/api';

export const CATEGORIES = ['market', 'calendar', 'actions', 'rules'] as const;
export type Category = (typeof CATEGORIES)[number];
export type Readiness = {
  instrument_id: string;
  venue: string;
  currency: string;
  timezone: string;
  verification_status: 'unverified' | 'verified';
  status: 'blocked' | 'data_ready';
  data_mode: 'unavailable' | 'real';
  formal_data_ready: boolean;
  fixture_data_ready: false;
  simulation_enabled: false;
  checked_at: string;
  valid_until: string | null;
  next_session: { opens_at: string; closes_at: string } | null;
  capabilities: {
    category: Category;
    status: 'ready' | 'blocked';
    evidence_id: string | null;
    valid_until: string | null;
  }[];
  reasons: { category: string; code: string; evidence_id: string | null }[];
  limits: string[];
  execution_code_hash: string;
};
function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
const text = (value: unknown): value is string =>
  typeof value === 'string' && value.length > 0 && value.length <= 256;
const nullableText = (value: unknown) => value === null || text(value);
const time = (value: unknown): value is string =>
  typeof value === 'string' &&
  /(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
  Number.isFinite(Date.parse(value));
const nullableTime = (value: unknown) => value === null || time(value);

export function validReadiness(value: unknown, instrument: Instrument): value is Readiness {
  if (
    !object(value) ||
    instrument.id.startsWith('TEST:') ||
    instrument.verification_status === 'fixture' ||
    value.instrument_id !== instrument.id ||
    value.venue !== instrument.venue ||
    value.currency !== instrument.currency ||
    value.timezone !== instrument.timezone ||
    value.verification_status !== instrument.verification_status ||
    typeof value.status !== 'string' ||
    !['blocked', 'data_ready'].includes(value.status) ||
    typeof value.data_mode !== 'string' ||
    !['unavailable', 'real'].includes(value.data_mode) ||
    value.formal_data_ready !== (value.status === 'data_ready') ||
    value.fixture_data_ready !== false ||
    value.simulation_enabled !== false ||
    !time(value.checked_at) ||
    !nullableTime(value.valid_until) ||
    !Array.isArray(value.limits) ||
    !value.limits.every(text) ||
    typeof value.execution_code_hash !== 'string' ||
    !/^[0-9a-f]{64}$/.test(value.execution_code_hash) ||
    !Array.isArray(value.capabilities) ||
    value.capabilities.length !== 4 ||
    !value.capabilities.every(
      (item) =>
        object(item) &&
        CATEGORIES.includes(item.category as Category) &&
        typeof item.status === 'string' &&
        ['ready', 'blocked'].includes(item.status) &&
        nullableText(item.evidence_id) &&
        nullableTime(item.valid_until) &&
        (item.status !== 'ready' || (text(item.evidence_id) && time(item.valid_until))),
    ) ||
    new Set(value.capabilities.map((item) => item.category)).size !== 4 ||
    !Array.isArray(value.reasons) ||
    !value.reasons.every(
      (item) =>
        object(item) && text(item.category) && text(item.code) && nullableText(item.evidence_id),
    )
  )
    return false;
  const checkedAt = Date.parse(value.checked_at);
  for (const item of value.capabilities) {
    if (
      item.status === 'ready' &&
      (Date.parse(item.valid_until) <= checkedAt ||
        value.reasons.some((reason) => reason.category === item.category))
    )
      return false;
  }
  const session = value.next_session;
  if (
    session !== null &&
    (!object(session) ||
      !time(session.opens_at) ||
      !time(session.closes_at) ||
      Date.parse(session.opens_at) >= Date.parse(session.closes_at))
  )
    return false;
  if (value.status === 'data_ready')
    return (
      value.data_mode === 'real' &&
      value.verification_status === 'verified' &&
      value.reasons.length === 0 &&
      value.capabilities.every((item) => item.status === 'ready') &&
      time(value.valid_until) &&
      Date.parse(value.valid_until) > Date.parse(value.checked_at) &&
      value.capabilities.every(
        (item) => Date.parse(item.valid_until) >= Date.parse(value.valid_until as string),
      ) &&
      object(session) &&
      time(session.opens_at) &&
      Date.parse(session.opens_at) > Date.parse(value.checked_at)
    );
  return (
    value.reasons.length > 0 &&
    value.valid_until === null &&
    session === null &&
    (value.data_mode !== 'unavailable' ||
      value.capabilities.every((item) => item.status === 'blocked'))
  );
}

export async function getReadiness(instrument: Instrument, signal?: AbortSignal) {
  let response: Response;
  try {
    response = await apiFetch(
      `/api/v1/simulations/readiness?${new URLSearchParams({ instrument_id: instrument.id })}`,
      { signal, cache: 'no-store', headers: { Accept: 'application/json' } },
    );
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new MarketApiError('CONNECTION_FAILED');
  }
  if (!response.ok) throw new MarketApiError('READINESS_UNAVAILABLE', response.status);
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new MarketApiError('INVALID_RESPONSE');
  }
  if (!validReadiness(value, instrument)) throw new MarketApiError('INVALID_RESPONSE');
  return value;
}
