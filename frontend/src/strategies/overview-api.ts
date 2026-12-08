import { apiFetch } from '../platform/api-fetch';
import { isStrategyRelease, type Algorithm, type DesiredState, type Release } from './api';
import { isObservationRuntime, type ObservationRuntime } from './observation-api';
import { parseFocusedRelease } from './release-focus-api';

export type OverviewScope = 'real' | 'fixture';
export type OverviewFilters = {
  q: string;
  category_id: string | null;
  asset_type: 'etf' | 'stock' | null;
  algorithm_id: Algorithm | null;
  desired_state: DesiredState | null;
  actual_state: DesiredState | 'blocked' | null;
  include_archived: boolean;
  sort: 'published' | 'name';
};
export type OverviewOptions = Partial<OverviewFilters> & { scope?: OverviewScope };
export type OverviewItem = {
  release: Release;
  instrument: {
    id: string;
    name: string;
    symbol: string;
    venue: string;
    asset_type: 'etf' | 'stock';
    currency: string;
    timezone: string;
  };
  category_ids: string[];
  runtime: ObservationRuntime;
  visible_account_count: number;
};
export type StrategyOverviewResponse = {
  contract: 'strategy-overview/v1';
  scope: OverviewScope;
  checked_at: string;
  expires_at: string;
  filters: OverviewFilters;
  categories: { id: string; label: string }[];
  capacity: 200;
  total: number;
  items: OverviewItem[];
};
export type OverviewReading = { response: StrategyOverviewResponse; expiresAtMonotonic: number };
export const OVERVIEW_DEFAULTS: OverviewFilters = {
  q: '',
  category_id: null,
  asset_type: null,
  algorithm_id: null,
  desired_state: null,
  actual_state: null,
  include_archived: false,
  sort: 'published',
};
export class OverviewApiError extends Error {
  constructor(
    public code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE' | 'CAPACITY_EXCEEDED',
    public status = 0,
  ) {
    super(code);
  }
}
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: unknown, keys: string[]): v is Record<string, unknown> =>
  object(v) && Object.keys(v).length === keys.length && keys.every((key) => Object.hasOwn(v, key));
const text = (v: unknown, max = 4096): v is string =>
  typeof v === 'string' && v.trim().length > 0 && v.length <= max;
const uuid = (v: unknown) =>
  typeof v === 'string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const hash = (v: unknown) => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const states = ['disabled', 'running', 'paused', 'stopped'];
const filterKeys = Object.keys(OVERVIEW_DEFAULTS);
const invalid = () => new OverviewApiError('INVALID_RESPONSE');
export function overviewMicros(v: unknown): bigint | null {
  if (typeof v !== 'string') return null;
  const match =
    /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(v);
  if (!match || v.startsWith('0000')) return null;
  const time = Date.parse(match[1] + 'Z');
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 19) === match[1]
    ? BigInt(time) * 1000n + BigInt((match[2] ?? '').padEnd(6, '0'))
    : null;
}
export function normalizeOverviewOptions(options: OverviewOptions = {}) {
  if (
    !object(options) ||
    Object.keys(options).some((key) => ![...filterKeys, 'scope'].includes(key))
  )
    throw new OverviewApiError('INVALID_OPTIONS', 422);
  const scope = options.scope ?? 'real';
  const filters = { ...OVERVIEW_DEFAULTS, ...options } as OverviewFilters & {
    scope?: OverviewScope;
  };
  delete filters.scope;
  if (typeof filters.q !== 'string') throw new OverviewApiError('INVALID_OPTIONS', 422);
  filters.q = filters.q.trim();
  if (
    !['real', 'fixture'].includes(scope) ||
    [...filters.q].length > 80 ||
    [...filters.q].some((character) => character.charCodeAt(0) < 32) ||
    !(filters.category_id === null || text(filters.category_id, 80)) ||
    ![null, 'etf', 'stock'].includes(filters.asset_type) ||
    ![null, 'dual-ma', 'price-momentum'].includes(filters.algorithm_id) ||
    !(filters.desired_state === null || states.includes(filters.desired_state)) ||
    !(filters.actual_state === null || [...states, 'blocked'].includes(filters.actual_state)) ||
    typeof filters.include_archived !== 'boolean' ||
    !['published', 'name'].includes(filters.sort)
  )
    throw new OverviewApiError('INVALID_OPTIONS', 422);
  return { scope, filters };
}
export const overviewFamily = (scope: OverviewScope) => ['strategy-overview', 'v1', scope] as const;
export const overviewKey = (options: OverviewOptions) => {
  const value = normalizeOverviewOptions(options);
  return [...overviewFamily(value.scope), value.filters] as const;
};
function closedItem(
  v: unknown,
  scope: OverviewScope,
  checked: bigint,
  categories: Set<string>,
): v is OverviewItem {
  if (
    !exact(v, ['release', 'instrument', 'category_ids', 'runtime', 'visible_account_count']) ||
    !isStrategyRelease(v.release) ||
    !exact(v.instrument, ['id', 'name', 'symbol', 'venue', 'asset_type', 'currency', 'timezone']) ||
    !Array.isArray(v.category_ids) ||
    !v.category_ids.every((id) => text(id, 80) && categories.has(id)) ||
    new Set(v.category_ids).size !== v.category_ids.length ||
    !Number.isSafeInteger(v.visible_account_count) ||
    Number(v.visible_account_count) < 0
  )
    return false;
  const release = v.release,
    instrument = v.instrument;
  if (
    ![
      instrument.id,
      instrument.name,
      instrument.symbol,
      instrument.venue,
      instrument.currency,
      instrument.timezone,
    ].every((field) => text(field, 256)) ||
    !['etf', 'stock'].includes(instrument.asset_type as string) ||
    instrument.id !== release.config.instrument_ids[0] ||
    instrument.id !== `${instrument.venue}:${instrument.symbol}` ||
    !/^[A-Z]{3}$/.test(instrument.currency as string) ||
    (scope === 'fixture' && (instrument.venue !== 'TEST' || v.category_ids.length !== 0)) ||
    (instrument.id as string).startsWith('TEST:') !== (scope === 'fixture')
  )
    return false;
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: instrument.timezone as string });
  } catch {
    return false;
  }
  const configKeys = [
    'name',
    'hypothesis',
    'algorithm_id',
    'instrument_ids',
    'parameters',
    'minimum_history',
    'timing',
    'risk',
    'output_type',
    'trade_mapping',
    'note',
  ];
  if (Object.hasOwn(release.config, 'prediction_target')) configKeys.push('prediction_target');
  if (
    !exact(release.config, configKeys) ||
    !exact(release.config.timing, [
      'frequency',
      'data_source_type',
      'required_fields',
      'calendar_rule',
      'trigger',
      'completed_data_required',
      'delay_minutes',
      'deadline_minutes',
      'max_data_delay_sessions',
    ]) ||
    !exact(release.config.risk, ['max_position_weight', 'min_cash_weight'])
  )
    return false;
  try {
    parseFocusedRelease(release, {
      releaseId: release.id,
      scope,
      instrumentId: instrument.id as string,
    });
  } catch {
    return false;
  }
  if (
    !exact(release, [
      'id',
      'draft_id',
      'draft_revision',
      'version',
      'strategy_version_id',
      'config',
      'code_hash',
      'config_hash',
      'published_at',
      'instance',
      'archived',
      'lifecycle',
    ]) ||
    !exact(release.instance, [
      'release_id',
      'revision',
      'desired_state',
      'actual_state',
      'reason_code',
      'reason',
      'updated_at',
    ]) ||
    !exact(release.lifecycle, ['release_id', 'revision', 'archived', 'updated_at'])
  )
    return false;
  const runtime = v.runtime;
  if (
    !exact(runtime, [
      'release_id',
      'instrument_id',
      'strategy_version_id',
      'algorithm_id',
      'config_hash',
      'code_hash',
      'data_mode',
      'checked_at',
      'instance',
      'worker_status',
      'worker_last_scan',
      'registered',
      'last_run',
      'next_window',
      'next_retry_at',
      'latest_observation',
    ]) ||
    !isObservationRuntime(runtime, release) ||
    overviewMicros(runtime.checked_at) !== checked ||
    !exact(runtime.instance, Object.keys(release.instance)) ||
    Object.keys(release.instance).some(
      (key) =>
        runtime.instance[key as keyof Release['instance']] !==
        release.instance[key as keyof Release['instance']],
    )
  )
    return false;
  for (const stamp of [
    release.published_at,
    release.instance.updated_at,
    release.lifecycle.updated_at,
    runtime.worker_last_scan,
  ]) {
    if (stamp !== null && (overviewMicros(stamp) === null || overviewMicros(stamp)! > checked))
      return false;
  }
  if (
    runtime.last_run !== null &&
    (!exact(runtime.last_run, [
      'id',
      'status',
      'decision_date',
      'kind',
      'attempt',
      'updated_at',
      'reason_code',
    ]) ||
      !uuid(runtime.last_run.id) ||
      overviewMicros(runtime.last_run.updated_at) === null ||
      overviewMicros(runtime.last_run.updated_at)! > checked)
  )
    return false;
  if (runtime.next_retry_at !== null && overviewMicros(runtime.next_retry_at) === null)
    return false;
  if (
    runtime.next_window !== null &&
    !exact(runtime.next_window, ['decision_date', 'window_start', 'window_end'])
  )
    return false;
  const row = runtime.latest_observation;
  if (
    row !== null &&
    (!exact(row, [
      'release_id',
      'instrument_id',
      'strategy_version_id',
      'algorithm_id',
      'config_hash',
      'code_hash',
      'data_mode',
      'id',
      'kind',
      'status',
      'direction',
      'target_weight',
      'cash_weight',
      'reason_code',
      'decision_date',
      'generated_at',
      'recorded_at',
      'valid_until',
      'explanation',
      'metrics',
      'limitations',
      'inputs',
      'run_id',
      'attempt',
      'instance_revision',
      'contract_hash',
    ]) ||
      !hash(row.id) ||
      !uuid(row.run_id) ||
      !hash(row.inputs.snapshot_id) ||
      row.instance_revision > runtime.instance.revision ||
      !exact(row.inputs, [
        'snapshot_id',
        'input_hash',
        'calendar_id',
        'cutoff',
        'sample_count',
        'source_observation_id',
        'calendar_snapshot_id',
        'calendar_evidence_hash',
        'sources',
      ]) ||
      !row.metrics.every((metric) => exact(metric, ['key', 'label', 'value', 'unit'])) ||
      !row.inputs.sources.every((source) =>
        exact(source, ['source_id', 'evidence_hash', 'evidence_refs']),
      ) ||
      [row.generated_at, row.recorded_at, row.inputs.cutoff].some(
        (stamp) => overviewMicros(stamp) === null || overviewMicros(stamp)! > checked,
      ) ||
      overviewMicros(row.valid_until) === null ||
      (row.status === 'valid' && row.inputs.sample_count < release.config.minimum_history))
  )
    return false;
  return true;
}
export function parseStrategyOverview(
  value: unknown,
  options: OverviewOptions = {},
): StrategyOverviewResponse {
  const { scope, filters } = normalizeOverviewOptions(options);
  if (
    !exact(value, [
      'contract',
      'scope',
      'checked_at',
      'expires_at',
      'filters',
      'categories',
      'capacity',
      'total',
      'items',
    ]) ||
    value.contract !== 'strategy-overview/v1' ||
    value.scope !== scope ||
    value.capacity !== 200 ||
    !exact(value.filters, filterKeys) ||
    filterKeys.some(
      (key) =>
        (value.filters as Record<string, unknown>)[key] !== filters[key as keyof OverviewFilters],
    ) ||
    !Array.isArray(value.categories) ||
    value.categories.length > 200 ||
    !value.categories.every(
      (row) => exact(row, ['id', 'label']) && text(row.id, 80) && text(row.label, 256),
    ) ||
    new Set(value.categories.map((row) => row.id)).size !== value.categories.length ||
    !Number.isSafeInteger(value.total) ||
    Number(value.total) < 0 ||
    Number(value.total) > 200 ||
    !Array.isArray(value.items) ||
    value.total !== value.items.length
  )
    throw invalid();
  const checked = overviewMicros(value.checked_at),
    expires = overviewMicros(value.expires_at);
  if (checked === null || expires === null || expires < checked || expires - checked > 60_000_000n)
    throw invalid();
  const categories = new Set(value.categories.map((row) => row.id));
  if (!value.items.every((row) => closedItem(row, scope, checked, categories))) throw invalid();
  const items = value.items as OverviewItem[];
  for (const { runtime } of items) {
    if (
      runtime.worker_status === 'online' &&
      expires > overviewMicros(runtime.worker_last_scan)! + 180_000_000n
    )
      throw invalid();
    const until =
      runtime.latest_observation === null
        ? null
        : overviewMicros(runtime.latest_observation.valid_until);
    if (until !== null && until >= checked && expires > until) throw invalid();
  }
  if (
    new Set(items.map((row) => row.release.id)).size !== items.length ||
    items.some(
      ({ release, instrument, category_ids, runtime }) =>
        (!filters.include_archived && release.archived) ||
        (filters.category_id !== null && !category_ids.includes(filters.category_id)) ||
        (filters.asset_type !== null && instrument.asset_type !== filters.asset_type) ||
        (filters.algorithm_id !== null && release.config.algorithm_id !== filters.algorithm_id) ||
        (filters.desired_state !== null &&
          runtime.instance.desired_state !== filters.desired_state) ||
        (filters.actual_state !== null && runtime.instance.actual_state !== filters.actual_state),
    )
  )
    throw invalid();
  if (filters.sort === 'published')
    for (let i = 1; i < items.length; i++) {
      const previous = items[i - 1].release,
        current = items[i].release;
      if (
        overviewMicros(previous.published_at)! < overviewMicros(current.published_at)! ||
        (overviewMicros(previous.published_at) === overviewMicros(current.published_at) &&
          previous.id >= current.id)
      )
        throw invalid();
    }
  return value as StrategyOverviewResponse;
}
export async function getStrategyOverview(
  options: OverviewOptions = {},
  signal?: AbortSignal,
): Promise<OverviewReading> {
  const { scope, filters } = normalizeOverviewOptions(options),
    query = new URLSearchParams({ scope });
  for (const [key, value] of Object.entries(filters))
    if (value !== null && value !== '') query.set(key, String(value));
  signal?.throwIfAborted();
  const started = performance.now();
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/strategies/overview?${query}`, {
      method: 'GET',
      signal,
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json' },
    });
  } catch {
    signal?.throwIfAborted();
    throw new OverviewApiError('UNAVAILABLE');
  }
  signal?.throwIfAborted();
  if (response.status !== 200) {
    let failed: unknown;
    try {
      failed = await response.json();
    } catch {
      failed = null;
    }
    signal?.throwIfAborted();
    const capacity =
      response.status === 422 &&
      object(failed) &&
      object(failed.detail) &&
      failed.detail.code === 'OVERVIEW_CAPACITY_EXCEEDED';
    throw new OverviewApiError(capacity ? 'CAPACITY_EXCEEDED' : 'UNAVAILABLE', response.status);
  }
  if (
    response.headers.get('cache-control') !== 'no-store' ||
    response.headers.get('content-type')?.split(';')[0].trim() !== 'application/json'
  )
    throw invalid();
  let raw: unknown;
  try {
    raw = await response.json();
  } catch {
    signal?.throwIfAborted();
    throw invalid();
  }
  signal?.throwIfAborted();
  const result = parseStrategyOverview(raw, options),
    checked = overviewMicros(result.checked_at)!,
    expires = overviewMicros(result.expires_at)!;
  if (checked > BigInt(Date.now()) * 1000n + 999n) throw invalid();
  const remaining = Math.max(0, Number(expires - BigInt(Date.now()) * 1000n) / 1000);
  return {
    response: result,
    expiresAtMonotonic: started + Math.min(remaining, Number(expires - checked) / 1000),
  };
}
