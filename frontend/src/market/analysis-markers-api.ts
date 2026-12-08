import { apiFetch } from '../platform/api-fetch';
import { MARKET_SUMMARY_IDS, summaryMicros } from './market-summaries-api';

export type FixedMaObservation = {
  id: string;
  kind: 'formal' | 'initialization' | 'backfill' | 'revision';
  status: 'bullish' | 'neutral' | 'unavailable';
  reason_code: null | 'INSUFFICIENT_SAMPLES';
  decision_date: string;
  observed_at: string;
  snapshot_id: string;
  input_hash: string;
  strategy_version_id: 'ma-5-20/v1';
};
export type FixedMaQuality = {
  status: 'latest_completed' | 'older_snapshot';
  reason_code: 'LATEST_COMPLETED_SESSION' | 'LATER_COMPLETED_SESSION' | 'CALENDAR_COVERAGE_ENDED';
};
export type FixedMaMarker =
  | { state: 'recorded'; observation: FixedMaObservation; quality: FixedMaQuality }
  | {
      state: 'not_collected' | 'not_applicable' | 'not_permitted';
      observation: null;
      quality: null;
    };
export type MarketAnalysisMarkerItem = {
  instrument: {
    id: (typeof MARKET_SUMMARY_IDS)[number];
    symbol: string;
    venue: 'XSHG';
    name: string;
    asset_type: 'etf' | 'stock';
    currency: 'CNY';
    timezone: 'Asia/Shanghai';
  };
  registered_release_count: number;
  fixed_ma: FixedMaMarker;
};
export type MarketAnalysisMarkers = {
  contract: 'market-analysis-markers/v1';
  scope: 'real';
  checked_at: string;
  expires_at: string;
  capacity: 200;
  items: MarketAnalysisMarkerItem[];
};
export class MarketAnalysisMarkersApiError extends Error {
  constructor(
    readonly code: 'INVALID_RESPONSE' | 'UNAVAILABLE' | 'CAPACITY_EXCEEDED',
    readonly status = 0,
  ) {
    super(code);
    this.name = 'MarketAnalysisMarkersApiError';
  }
}
export const marketAnalysisMarkersKey = ['service', 'market-analysis-markers', 'v1'] as const;
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const exact = (value: unknown, keys: string[]): value is Record<string, unknown> =>
  object(value) &&
  Object.keys(value).length === keys.length &&
  keys.every((key) => Object.hasOwn(value, key));
const hash = (value: unknown): value is string =>
  typeof value === 'string' && value.length === 64 && /^[0-9a-f]{64}$/.test(value);
const day = (value: unknown): value is string =>
  typeof value === 'string' &&
  value.length === 10 &&
  /^\d{4}-\d\d-\d\d$/.test(value) &&
  !value.startsWith('0000') &&
  Number.isFinite(Date.parse(`${value}T00:00:00Z`)) &&
  new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value;
const invalid = () => new MarketAnalysisMarkersApiError('INVALID_RESPONSE', 502);
function item(value: unknown, index: number, checked: bigint) {
  if (!exact(value, ['instrument', 'registered_release_count', 'fixed_ma'])) return false;
  const identity = value.instrument,
    marker = value.fixed_ma,
    stock = index === 1;
  if (
    !exact(identity, ['id', 'symbol', 'venue', 'name', 'asset_type', 'currency', 'timezone']) ||
    identity.id !== MARKET_SUMMARY_IDS[index] ||
    identity.symbol !== MARKET_SUMMARY_IDS[index].slice(5) ||
    identity.venue !== 'XSHG' ||
    identity.asset_type !== (stock ? 'stock' : 'etf') ||
    identity.currency !== 'CNY' ||
    identity.timezone !== 'Asia/Shanghai' ||
    typeof identity.name !== 'string' ||
    identity.name.trim() !== identity.name ||
    identity.name.length < 1 ||
    identity.name.length > 200 ||
    Array.from(identity.name).some(
      (character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127,
    ) ||
    !Number.isSafeInteger(value.registered_release_count) ||
    Number(value.registered_release_count) < 0 ||
    Number(value.registered_release_count) > 200 ||
    !exact(marker, ['state', 'observation', 'quality'])
  )
    return false;
  if (stock)
    return (
      marker.state === 'not_applicable' && marker.observation === null && marker.quality === null
    );
  if (marker.state !== 'recorded')
    return (
      ['not_collected', 'not_permitted'].includes(String(marker.state)) &&
      marker.observation === null &&
      marker.quality === null
    );
  const observation = marker.observation,
    quality = marker.quality;
  if (
    !exact(observation, [
      'id',
      'kind',
      'status',
      'reason_code',
      'decision_date',
      'observed_at',
      'snapshot_id',
      'input_hash',
      'strategy_version_id',
    ]) ||
    !hash(observation.id) ||
    !hash(observation.snapshot_id) ||
    !hash(observation.input_hash) ||
    observation.strategy_version_id !== 'ma-5-20/v1' ||
    !['formal', 'initialization', 'backfill', 'revision'].includes(String(observation.kind)) ||
    !day(observation.decision_date) ||
    !exact(quality, ['status', 'reason_code'])
  )
    return false;
  const observed = summaryMicros(observation.observed_at);
  if (observed === null || observed > checked) return false;
  const observedDay = new Date(Number(observed / 1000n) + 8 * 60 * 60 * 1000)
    .toISOString()
    .slice(0, 10);
  if (observation.decision_date > observedDay) return false;
  const validStatus =
    observation.status === 'unavailable'
      ? observation.reason_code === 'INSUFFICIENT_SAMPLES' &&
        ['backfill', 'revision'].includes(String(observation.kind))
      : ['bullish', 'neutral'].includes(String(observation.status)) &&
        observation.reason_code === null;
  return (
    validStatus &&
    ((quality.status === 'latest_completed' &&
      quality.reason_code === 'LATEST_COMPLETED_SESSION') ||
      (quality.status === 'older_snapshot' &&
        ['LATER_COMPLETED_SESSION', 'CALENDAR_COVERAGE_ENDED'].includes(
          String(quality.reason_code),
        )))
  );
}
export function parseMarketAnalysisMarkers(value: unknown): MarketAnalysisMarkers {
  if (
    !exact(value, ['contract', 'scope', 'checked_at', 'expires_at', 'capacity', 'items']) ||
    value.contract !== 'market-analysis-markers/v1' ||
    value.scope !== 'real' ||
    value.capacity !== 200
  )
    throw invalid();
  const checked = summaryMicros(value.checked_at),
    expires = summaryMicros(value.expires_at);
  if (
    checked === null ||
    expires === null ||
    expires <= checked ||
    expires - checked > 60_000_000n ||
    !Array.isArray(value.items) ||
    value.items.length !== 2 ||
    !value.items.every((entry, index) => item(entry, index, checked)) ||
    value.items.reduce((sum, entry) => sum + Number(entry.registered_release_count), 0) > 200
  )
    throw invalid();
  return value as MarketAnalysisMarkers;
}
export async function getMarketAnalysisMarkers(signal?: AbortSignal) {
  signal?.throwIfAborted();
  const started = performance.now();
  let response: Response;
  try {
    response = await apiFetch('/api/v1/market-analysis-markers', {
      method: 'GET',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch {
    signal?.throwIfAborted();
    throw new MarketAnalysisMarkersApiError('UNAVAILABLE');
  }
  signal?.throwIfAborted();
  if (response.status !== 200) {
    let capacity = false;
    if (response.status === 422) {
      try {
        const body = await response.text();
        signal?.throwIfAborted();
        const value: unknown = body.length <= 8192 ? JSON.parse(body) : null;
        capacity =
          object(value) &&
          object(value.detail) &&
          value.detail.code === 'MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED';
      } catch {
        signal?.throwIfAborted();
      }
    }
    throw new MarketAnalysisMarkersApiError(
      capacity ? 'CAPACITY_EXCEEDED' : 'UNAVAILABLE',
      response.status,
    );
  }
  if (
    response.redirected ||
    !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '') ||
    !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(response.headers.get('cache-control') ?? '')
  )
    throw invalid();
  let raw: unknown;
  try {
    const body = await response.text();
    signal?.throwIfAborted();
    if (body.length > 262_144) throw invalid();
    raw = JSON.parse(body);
  } catch {
    signal?.throwIfAborted();
    throw invalid();
  }
  signal?.throwIfAborted();
  const result = parseMarketAnalysisMarkers(raw),
    checked = summaryMicros(result.checked_at)!,
    expires = summaryMicros(result.expires_at)!,
    now = BigInt(Date.now()) * 1000n;
  if (checked > now + 999n) throw invalid();
  const expiresAtMonotonic =
    started + Math.max(0, Math.min(Number(expires - now), Number(expires - checked)) / 1000);
  return {
    response: result,
    expiresAtMonotonic,
    freshForMs: Math.max(0, expiresAtMonotonic - performance.now()),
  };
}
