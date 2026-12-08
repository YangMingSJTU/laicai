import { apiFetch } from '../platform/api-fetch';
import { isStrategyRelease, type Algorithm, type Release } from '../strategies/api';
import { parseFocusedRelease } from '../strategies/release-focus-api';
import {
  isObservationRuntime,
  isStrategyObservation,
  type ObservationRuntime,
  type StrategyObservation,
} from '../strategies/observation-api';
import { validStrategyInstrument } from '../strategies/strategy-links';

export type MarketStrategyScope = 'real' | 'fixture';
export type MarketStrategySelection =
  | { kind: 'fixed' }
  | { kind: 'release'; releaseId: string; includeArchived: boolean }
  | null;
export type MarketStrategyOptions = {
  scope: MarketStrategyScope;
  instrumentId: string;
  includeArchived?: boolean;
};
export type MarketStrategyPageOptions = MarketStrategyOptions & {
  context?: string;
  cursor?: string;
  limit?: number;
};
export type MarketStrategySummaryOptions = MarketStrategyOptions & { releaseId: string };
export type MarketStrategyHistoryOptions = MarketStrategyPageOptions & { releaseId: string };
export type MarketStrategyChoice = {
  release_id: string;
  draft_id: string;
  name: string;
  version: number;
  strategy_version_id: string;
  algorithm_id: Algorithm;
  config_hash: string;
  code_hash: string;
  published_at: string;
  archived: boolean;
};
type Base = {
  contract: 'market-strategies/v1';
  scope: MarketStrategyScope;
  instrument_id: string;
  include_archived: boolean;
  as_of: string;
};
export type MarketStrategyDirectory = Base & {
  context: string;
  total_count: number;
  items: MarketStrategyChoice[];
  next_cursor: string | null;
};
export type MarketStrategySummary = Base & {
  release: Release;
  runtime: ObservationRuntime;
  instrument_research_enabled: boolean;
};
export type MarketStrategyHistory = Base & {
  release_id: string;
  config_hash: string;
  code_hash: string;
  strategy_version_id: string;
  context: string;
  total_count: number;
  items: StrategyObservation[];
  next_cursor: string | null;
};
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: unknown, keys: readonly string[]): v is Record<string, unknown> =>
  object(v) && Object.keys(v).length === keys.length && keys.every((key) => key in v);
const text = (v: unknown, maximum = 4096): v is string =>
  typeof v === 'string' && v.trim().length > 0 && v.length <= maximum;
const token = (v: unknown): v is string =>
  typeof v === 'string' && /^[A-Za-z0-9_-]{1,2048}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(v);
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const count = (v: unknown, low = 0): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= low;
function weightUnits(value: string | null): bigint | null {
  if (value === null) return null;
  const match = /^(0|1)(?:\.(\d{1,10}))?$/.exec(value);
  return match
    ? BigInt(match[1]) * 10_000_000_000n + BigInt((match[2] ?? '').padEnd(10, '0'))
    : null;
}
export function strategyMicros(value: unknown): bigint | null {
  if (typeof value !== 'string') return null;
  const match =
    /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(
      value,
    );
  if (!match || value.startsWith('0000')) return null;
  const base = Date.parse(`${match[1]}Z`);
  return Number.isFinite(base) && new Date(base).toISOString().slice(0, 19) === match[1]
    ? BigInt(base) * 1000n + BigInt((match[2] ?? '').padEnd(6, '0'))
    : null;
}
const utc = (value: unknown): value is string => strategyMicros(value) !== null;
const same = (a: unknown, b: unknown): boolean => {
  if (object(a) && object(b)) {
    const keys = Object.keys(a);
    return (
      keys.length === Object.keys(b).length && keys.every((key) => key in b && same(a[key], b[key]))
    );
  }
  if (Array.isArray(a) && Array.isArray(b))
    return a.length === b.length && a.every((v, i) => same(v, b[i]));
  return a === b;
};
export class MarketStrategyApiError extends Error {
  constructor(
    readonly code: 'INVALID_OPTIONS' | 'INVALID_RESPONSE' | 'UNAVAILABLE',
    readonly status = 502,
  ) {
    super(code);
    this.name = 'MarketStrategyApiError';
  }
}
const invalid = () => new MarketStrategyApiError('INVALID_RESPONSE', 502);
const baseKeys = ['contract', 'scope', 'instrument_id', 'include_archived', 'as_of'];
function options(value: MarketStrategyOptions, allowed: readonly string[]) {
  if (
    !object(value) ||
    Object.keys(value).some((key) => !allowed.includes(key)) ||
    !['real', 'fixture'].some((scope) => value.scope === scope) ||
    typeof value.instrumentId !== 'string' ||
    !validStrategyInstrument(value.instrumentId) ||
    value.instrumentId.startsWith('TEST:') !== (value.scope === 'fixture') ||
    !(value.includeArchived === undefined || typeof value.includeArchived === 'boolean')
  )
    throw new MarketStrategyApiError('INVALID_OPTIONS', 422);
}
function params(value: MarketStrategyOptions) {
  return new URLSearchParams({
    scope: value.scope,
    instrument_id: value.instrumentId,
    include_archived: value.includeArchived ? 'true' : 'false',
  });
}
const optionKeys = ['scope', 'instrumentId', 'includeArchived'];
function pageOptions(value: MarketStrategyPageOptions, release = false) {
  options(value, [...optionKeys, 'context', 'cursor', 'limit', ...(release ? ['releaseId'] : [])]);
  if (
    (value.context === undefined) !== (value.cursor === undefined) ||
    (value.context !== undefined && (!token(value.context) || !token(value.cursor))) ||
    (value.limit !== undefined && (!count(value.limit, 1) || value.limit > 20))
  )
    throw new MarketStrategyApiError('INVALID_OPTIONS', 422);
  if (release && !uuid((value as MarketStrategyHistoryOptions).releaseId))
    throw new MarketStrategyApiError('INVALID_OPTIONS', 422);
  const query = params(value);
  query.set('limit', String(value.limit ?? 20));
  if (value.context !== undefined) {
    query.set('context', value.context);
    query.set('cursor', value.cursor!);
  }
  return query;
}
function base(
  value: unknown,
  opt: MarketStrategyOptions,
  extra: readonly string[],
): value is Base & Record<string, unknown> {
  return (
    exact(value, [...baseKeys, ...extra]) &&
    value.contract === 'market-strategies/v1' &&
    value.scope === opt.scope &&
    value.instrument_id === opt.instrumentId &&
    value.include_archived === (opt.includeArchived ?? false) &&
    utc(value.as_of)
  );
}
function pageShape(value: Record<string, unknown>, opt: MarketStrategyPageOptions) {
  if (
    !token(value.context) ||
    !count(value.total_count) ||
    !Array.isArray(value.items) ||
    value.items.length > (opt.limit ?? 20) ||
    value.items.length > value.total_count ||
    !(value.next_cursor === null || token(value.next_cursor)) ||
    (value.next_cursor !== null &&
      (value.items.length === 0 || value.next_cursor === opt.cursor)) ||
    (opt.context !== undefined && value.context !== opt.context)
  )
    throw invalid();
}
function choice(
  value: unknown,
  opt: MarketStrategyOptions,
  asOf: string,
): value is MarketStrategyChoice {
  return (
    exact(value, [
      'release_id',
      'draft_id',
      'name',
      'version',
      'strategy_version_id',
      'algorithm_id',
      'config_hash',
      'code_hash',
      'published_at',
      'archived',
    ]) &&
    uuid(value.release_id) &&
    uuid(value.draft_id) &&
    text(value.name, 80) &&
    count(value.version, 1) &&
    value.strategy_version_id === `strategy:${value.draft_id}:v${value.version}` &&
    (value.algorithm_id === 'dual-ma' || value.algorithm_id === 'price-momentum') &&
    hash(value.config_hash) &&
    hash(value.code_hash) &&
    utc(value.published_at) &&
    strategyMicros(value.published_at)! <= strategyMicros(asOf)! &&
    typeof value.archived === 'boolean' &&
    (opt.includeArchived === true || !value.archived)
  );
}
export function parseMarketStrategyDirectory(
  value: unknown,
  opt: MarketStrategyPageOptions,
): MarketStrategyDirectory {
  pageOptions(opt);
  if (!base(value, opt, ['context', 'total_count', 'items', 'next_cursor'])) throw invalid();
  pageShape(value, opt);
  if (!(value.items as unknown[]).every((item) => choice(item, opt, value.as_of))) throw invalid();
  const result = value as MarketStrategyDirectory;
  validateMarketStrategyDirectoryPages([result], opt.cursor !== undefined);
  return result;
}
const releaseKeys = [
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
];
function closedRelease(
  value: unknown,
  opt: MarketStrategySummaryOptions,
  asOf: string,
): value is Release {
  if (!exact(value, releaseKeys) || !isStrategyRelease(value)) return false;
  const config = value.config;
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
  if (
    !exact(config, [
      ...configKeys,
      ...('prediction_target' in config ? ['prediction_target'] : []),
    ]) ||
    !exact(config.risk, ['max_position_weight', 'min_cash_weight']) ||
    !exact(config.timing, [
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
    !exact(value.instance, [
      'release_id',
      'revision',
      'desired_state',
      'actual_state',
      'reason_code',
      'reason',
      'updated_at',
    ]) ||
    !exact(value.lifecycle, ['release_id', 'revision', 'archived', 'updated_at']) ||
    (!opt.includeArchived && value.archived) ||
    [value.published_at, value.instance.updated_at, value.lifecycle.updated_at].some(
      (stamp) => !utc(stamp) || strategyMicros(stamp)! > strategyMicros(asOf)!,
    )
  )
    return false;
  try {
    parseFocusedRelease(value, opt);
    return true;
  } catch {
    return false;
  }
}
const identityKeys = [
  'release_id',
  'instrument_id',
  'strategy_version_id',
  'algorithm_id',
  'config_hash',
  'code_hash',
  'data_mode',
];
function closedObservation(
  value: unknown,
  release: Release,
  asOf: string,
): value is StrategyObservation {
  if (
    !exact(value, [
      ...identityKeys,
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
    !isStrategyObservation(value, release) ||
    !hash(value.id) ||
    !hash(value.contract_hash) ||
    !uuid(value.run_id) ||
    !hash(value.inputs.snapshot_id) ||
    !hash(value.inputs.input_hash) ||
    !hash(value.inputs.source_observation_id) ||
    !exact(value.inputs, [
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
    !value.metrics.every((metric) => exact(metric, ['key', 'label', 'value', 'unit'])) ||
    !value.inputs.sources.every((source) =>
      exact(source, ['source_id', 'evidence_hash', 'evidence_refs']),
    ) ||
    [value.generated_at, value.recorded_at, value.inputs.cutoff].some(
      (stamp) => !utc(stamp) || strategyMicros(stamp)! > strategyMicros(asOf)!,
    ) ||
    !utc(value.valid_until) ||
    strategyMicros(value.generated_at)! < strategyMicros(value.inputs.cutoff)! ||
    strategyMicros(value.generated_at)! > strategyMicros(value.recorded_at)! ||
    strategyMicros(value.recorded_at)! >= strategyMicros(value.valid_until)!
  )
    return false;
  if (!utc(`${value.decision_date}T00:00:00Z`)) return false;
  if (value.status === 'valid') {
    if (value.inputs.sample_count < release.config.minimum_history) return false;
    const target = weightUnits(value.target_weight),
      cash = weightUnits(value.cash_weight),
      maximum = weightUnits(release.config.risk.max_position_weight),
      reserve = weightUnits(release.config.risk.min_cash_weight);
    if (
      target === null ||
      cash === null ||
      maximum === null ||
      reserve === null ||
      target > maximum ||
      cash < reserve ||
      target + cash !== 10_000_000_000n ||
      (value.direction !== 'bullish' && target !== 0n)
    )
      return false;
  }
  return true;
}
export function parseMarketStrategySummary(
  value: unknown,
  opt: MarketStrategySummaryOptions,
): MarketStrategySummary {
  options(opt, [...optionKeys, 'releaseId']);
  if (!uuid(opt.releaseId)) throw new MarketStrategyApiError('INVALID_OPTIONS', 422);
  if (
    !base(value, opt, ['release', 'runtime', 'instrument_research_enabled']) ||
    typeof value.instrument_research_enabled !== 'boolean' ||
    !closedRelease(value.release, opt, value.as_of)
  )
    throw invalid();
  const runtime = value.runtime,
    release = value.release;
  if (
    !exact(runtime, [
      ...identityKeys,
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
    strategyMicros(runtime.checked_at) !== strategyMicros(value.as_of) ||
    !same(runtime.instance, release.instance) ||
    (runtime.latest_observation !== null &&
      (!closedObservation(runtime.latest_observation, release, value.as_of) ||
        runtime.latest_observation.instance_revision > runtime.instance.revision)) ||
    (runtime.worker_last_scan !== null &&
      (!utc(runtime.worker_last_scan) ||
        strategyMicros(runtime.worker_last_scan)! > strategyMicros(value.as_of)!)) ||
    (runtime.last_run !== null &&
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
        !utc(runtime.last_run.updated_at) ||
        strategyMicros(runtime.last_run.updated_at)! > strategyMicros(value.as_of)!)) ||
    (runtime.next_retry_at !== null && !utc(runtime.next_retry_at)) ||
    (runtime.next_window !== null &&
      (!exact(runtime.next_window, ['decision_date', 'window_start', 'window_end']) ||
        !utc(runtime.next_window.window_start) ||
        !utc(runtime.next_window.window_end) ||
        !utc(`${runtime.next_window.decision_date}T00:00:00Z`)))
  )
    throw invalid();
  return value as MarketStrategySummary;
}
export function parseMarketStrategyHistory(
  value: unknown,
  opt: MarketStrategyHistoryOptions,
  release: Release,
): MarketStrategyHistory {
  pageOptions(opt, true);
  if (
    !base(value, opt, [
      'release_id',
      'config_hash',
      'code_hash',
      'strategy_version_id',
      'context',
      'total_count',
      'items',
      'next_cursor',
    ]) ||
    value.release_id !== opt.releaseId ||
    value.release_id !== release.id ||
    value.config_hash !== release.config_hash ||
    value.code_hash !== release.code_hash ||
    value.strategy_version_id !== release.strategy_version_id ||
    release.config.instrument_ids[0] !== opt.instrumentId
  )
    throw invalid();
  pageShape(value, opt);
  if (!(value.items as unknown[]).every((item) => closedObservation(item, release, value.as_of)))
    throw invalid();
  const result = value as MarketStrategyHistory;
  validateMarketStrategyHistoryPages([result], opt.cursor !== undefined);
  return result;
}
function aggregate(
  pages: readonly (MarketStrategyDirectory | MarketStrategyHistory)[],
  ids: (row: unknown) => string,
  partial = false,
) {
  if (!pages.length) return;
  const first = pages[0],
    seen = new Set<string>(),
    cursors = new Set<string>();
  let loaded = 0;
  for (const [index, page] of pages.entries()) {
    if (
      page.context !== first.context ||
      page.total_count !== first.total_count ||
      page.as_of !== first.as_of ||
      page.scope !== first.scope ||
      page.instrument_id !== first.instrument_id ||
      page.include_archived !== first.include_archived
    )
      throw invalid();
    for (const row of page.items) {
      const id = ids(row);
      if (seen.has(id)) throw invalid();
      seen.add(id);
    }
    loaded += page.items.length;
    if (
      (!partial && loaded > page.total_count) ||
      (page.next_cursor !== null &&
        ((!partial && loaded >= page.total_count) || cursors.has(page.next_cursor))) ||
      (index < pages.length - 1 && page.next_cursor === null) ||
      (!partial && page.next_cursor === null && loaded !== page.total_count)
    )
      throw invalid();
    if (page.next_cursor !== null) cursors.add(page.next_cursor);
  }
}
export function validateMarketStrategyDirectoryPages(
  pages: readonly MarketStrategyDirectory[],
  partial = false,
) {
  aggregate(pages, (row) => (row as MarketStrategyChoice).release_id, partial);
  const rows = pages.flatMap((page) => page.items);
  for (let index = 1; index < rows.length; index++) {
    const previous = rows[index - 1],
      current = rows[index];
    if (
      strategyMicros(previous.published_at)! < strategyMicros(current.published_at)! ||
      (strategyMicros(previous.published_at) === strategyMicros(current.published_at) &&
        previous.release_id <= current.release_id)
    )
      throw invalid();
  }
}
export function validateMarketStrategyHistoryPages(
  pages: readonly MarketStrategyHistory[],
  partial = false,
) {
  aggregate(pages, (row) => (row as StrategyObservation).id, partial);
  const first = pages[0];
  if (
    pages.some(
      (page) =>
        page.release_id !== first.release_id ||
        page.config_hash !== first.config_hash ||
        page.code_hash !== first.code_hash ||
        page.strategy_version_id !== first.strategy_version_id,
    )
  )
    throw invalid();
}
const aborted = (signal?: AbortSignal) => {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
};
async function read(path: string, query: URLSearchParams, signal?: AbortSignal): Promise<unknown> {
  aborted(signal);
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/market-strategies${path}?${query}`, {
      method: 'GET',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch (error) {
    aborted(signal);
    if (error instanceof Error && error.name === 'AbortError') throw error;
    throw new MarketStrategyApiError('UNAVAILABLE', 0);
  }
  aborted(signal);
  if (!response.ok) throw new MarketStrategyApiError('UNAVAILABLE', response.status);
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    aborted(signal);
    throw invalid();
  }
  aborted(signal);
  return value;
}
export async function getMarketStrategyDirectory(
  opt: MarketStrategyPageOptions,
  signal?: AbortSignal,
) {
  const query = pageOptions(opt);
  return parseMarketStrategyDirectory(await read('', query, signal), opt);
}
export async function getMarketStrategySummary(
  opt: MarketStrategySummaryOptions,
  signal?: AbortSignal,
) {
  options(opt, [...optionKeys, 'releaseId']);
  if (!uuid(opt.releaseId)) throw new MarketStrategyApiError('INVALID_OPTIONS', 422);
  return parseMarketStrategySummary(
    await read(`/${encodeURIComponent(opt.releaseId)}`, params(opt), signal),
    opt,
  );
}
export async function getMarketStrategyHistory(
  opt: MarketStrategyHistoryOptions,
  release: Release,
  signal?: AbortSignal,
) {
  const query = pageOptions(opt, true);
  return parseMarketStrategyHistory(
    await read(`/${encodeURIComponent(opt.releaseId)}/observations`, query, signal),
    opt,
    release,
  );
}
