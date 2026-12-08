import { apiFetch } from '../platform/api-fetch';
import {
  parseMarketCoverage,
  markMarketCoverageReceived,
  type MarketCoverage,
} from './market-coverage-api';
import {
  parseMarketSessionProjection,
  type MarketSessionProjection,
} from './market-session-projection-api';

export type Capability = {
  status: 'not_connected' | 'disabled' | 'available';
  reason_code: string;
  reason: string;
};

export type Instrument = {
  id: string;
  symbol: string;
  venue: string;
  name: string;
  asset_type: 'etf' | 'stock';
  currency: string;
  timezone: string;
  verification_status: 'unverified' | 'verified' | 'fixture';
  capabilities: Record<string, Capability>;
};

export type InstrumentList = {
  items: Instrument[];
  catalog_source: 'configured_candidate' | 'registered_catalog';
};
export type MarketCategory = {
  id: string;
  label: string;
  description: string;
  instrument_ids: string[];
};
export type MarketCategories = { items: MarketCategory[] };
export type WatchlistItem = { instrument: Instrument; added_at: string };
export type Watchlist = { items: WatchlistItem[]; total: number };
type Quality = { status: 'not_connected'; reason_code: string; reason: string };
export type EmptyOverview = {
  instrument: Instrument;
  data_mode: 'unavailable';
  quote: null;
  metrics: [];
  strategy: null;
  quality: Quality;
  view_context: { id: string; instrument_id: string };
};
export type ViewContext = {
  id: string;
  instrument_id: string;
  snapshot_id: string;
  quote_cutoff: string;
  strategy_result_id: string | null;
};
export type PublishedMode = 'real' | 'fixture';
export type PublishedBar = {
  id: string;
  trading_date: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: string;
  turnover: string;
  completed_at: string;
  received_at: string;
  source_published_at: string | null;
  raw_hash: string;
  source_id: string;
  price_basis: 'unadjusted';
  currency: string;
  volume_unit: 'share';
  normalization_version: string;
  revises_id: string | null;
};
export type PublishedObservation = {
  id: string;
  strategy_version_id: string;
  kind: 'formal' | 'initialization' | 'backfill' | 'revision';
  status: 'bullish' | 'neutral' | 'unavailable';
  reason_code: string | null;
  decision_date: string;
  observed_at: string;
  ma5: string | null;
  ma20: string | null;
  snapshot_id: string;
  input_hash: string;
  run_id: string;
  attempt: number;
  revises_id: string | null;
};
export type ObservationEvidence = PublishedObservation & {
  inputs: { calendar_id: string; cutoff: string; sample_count: number; bars: PublishedBar[] };
};
export type PublicEvidence = { evidence_refs: string[] };
export type PublishedOverview = {
  instrument: Instrument;
  data_mode: PublishedMode;
  quote: PublishedBar & {
    previous_close: string | null;
    change: string | null;
    change_ratio: string | null;
    as_of: string;
  };
  strategy: PublishedObservation | null;
  strategy_lagging: boolean;
  strategy_inputs_changed: boolean;
  metrics: {
    key: string;
    label: string;
    value: string | null;
    unit: string;
    as_of: string;
    status: string;
  }[];
  quality: { status: 'valid' | 'stale'; reason_code: string | null; reason: string };
  view_context: ViewContext;
  provenance?: {
    source_evidence?: PublicEvidence;
    calendar_evidence?: PublicEvidence;
    calendar_id: string;
    calendar_covered_start: string;
    calendar_covered_end: string;
    calendar_as_of: string;
    input_hash: string;
  };
};
export type Overview = EmptyOverview | PublishedOverview;
export type PublishedBars = {
  coverage: MarketCoverage;
  session_projection: MarketSessionProjection | null;
  instrument_id: string;
  data_mode: PublishedMode;
  items: (PublishedBar & { ma5: string | null; ma20: string | null })[];
  view_context: ViewContext;
  as_of: string;
  next_cursor: null;
};
export type PublishedObservations = {
  instrument_id: string;
  data_mode: PublishedMode;
  items: ObservationEvidence[];
  view_context: ViewContext;
  as_of: string;
  next_cursor: string | null;
};
export type Section = {
  instrument_id: string;
  data_mode: 'unavailable';
  quality: Quality;
  items: [];
  summary: null;
  next_cursor: null;
  as_of: null;
};
export type SectionName = 'bars' | 'profile' | 'distributions' | 'observations';

export class MarketApiError extends Error {
  constructor(
    public readonly code: string,
    public readonly status = 0,
  ) {
    super(code);
  }
}

// Only supported contracts are rendered. A future quote schema must be integrated explicitly.
function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function text(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0;
}
function instrument(value: unknown): value is Instrument {
  return (
    object(value) &&
    ['id', 'symbol', 'venue', 'name', 'currency', 'timezone'].every((key) => text(value[key])) &&
    value.id === `${value.venue}:${value.symbol}` &&
    (value.asset_type === 'etf' || value.asset_type === 'stock') &&
    ['unverified', 'verified', 'fixture'].includes(String(value.verification_status)) &&
    object(value.capabilities) &&
    Object.values(value.capabilities).every(
      (item) =>
        object(item) &&
        ['not_connected', 'disabled', 'available'].includes(String(item.status)) &&
        text(item.reason_code) &&
        text(item.reason),
    )
  );
}
function quality(value: unknown): value is Quality {
  return (
    object(value) &&
    value.status === 'not_connected' &&
    text(value.reason_code) &&
    text(value.reason)
  );
}
function watchItem(value: unknown): value is WatchlistItem {
  return (
    object(value) &&
    instrument(value.instrument) &&
    typeof value.added_at === 'string' &&
    Number.isFinite(Date.parse(value.added_at))
  );
}
function checked<T>(value: unknown, valid: (value: unknown) => boolean): T {
  if (!valid(value)) throw new MarketApiError('INVALID_RESPONSE');
  return value as T;
}

async function request(path: string, options: RequestInit = {}): Promise<unknown> {
  let response: Response;
  try {
    response = await apiFetch(`/api/v1${path}`, {
      ...options,
      headers: { Accept: 'application/json', ...options.headers },
      cache: 'no-store',
    });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new MarketApiError('CONNECTION_FAILED');
  }
  if (!response.ok) {
    let code = 'REQUEST_FAILED';
    try {
      const body: unknown = await response.json();
      if (object(body) && object(body.detail) && text(body.detail.code)) code = body.detail.code;
    } catch {
      // Proxies can return HTML; never expose their body, credentials, or internal diagnostics.
    }
    throw new MarketApiError(code, response.status);
  }
  if (response.status === 204) return undefined;
  try {
    return await response.json();
  } catch {
    throw new MarketApiError('INVALID_RESPONSE', response.status);
  }
}

export function apiErrorMessage(error: unknown): string {
  if (!(error instanceof MarketApiError)) return '请求未完成，请重试。';
  if (error.code === 'INVALID_RESPONSE') return '服务响应与当前页面不兼容，请刷新后重试。';
  if (error.code === 'INSTRUMENT_NOT_FOUND' || error.status === 404)
    return '该品种不在当前目录中，请重新选择。';
  if (error.status === 409) return '资料版本已变化，请刷新当前品种。';
  if (error.status === 503) return '服务暂不可用，数据库或相关能力尚未就绪，请稍后重试。';
  if (error.status === 403) return '当前服务不允许此操作，请检查访问配置。';
  if (error.status === 422) return '查询条件不符合要求，请调整后重试。';
  return '服务连接失败，请确认本地服务已启动后重试。';
}

export async function getInstruments(q = '', signal?: AbortSignal): Promise<InstrumentList> {
  const params = new URLSearchParams();
  if (q.trim()) params.set('q', q.trim().slice(0, 80));
  const value = await request(`/instruments${params.size ? `?${params}` : ''}`, { signal });
  return checked(
    value,
    (v) =>
      object(v) &&
      (v.catalog_source === 'configured_candidate' || v.catalog_source === 'registered_catalog') &&
      Array.isArray(v.items) &&
      v.items.every(instrument),
  );
}

export async function getMarketCategories(signal?: AbortSignal): Promise<MarketCategories> {
  const value = await request('/market-categories', { signal });
  return checked(value, (v) => {
    if (!object(v) || !Array.isArray(v.items)) return false;
    const items = v.items;
    return (
      items.every(
        (item) =>
          object(item) &&
          typeof item.id === 'string' &&
          item.id.length <= 64 &&
          /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/.test(item.id) &&
          typeof item.label === 'string' &&
          item.label.trim().length > 0 &&
          typeof item.description === 'string' &&
          item.description.trim().length > 0 &&
          Array.isArray(item.instrument_ids) &&
          item.instrument_ids.every(
            (id) => typeof id === 'string' && /^[A-Z0-9]+:[A-Z0-9._-]+$/.test(id),
          ) &&
          new Set(item.instrument_ids).size === item.instrument_ids.length,
      ) &&
      new Set(items.map((item) => item.id)).size === items.length &&
      ['a-shares', 'hong-kong', 'us', 'metals'].every((id) => items.some((item) => item.id === id))
    );
  });
}

export async function getWatchlist(signal?: AbortSignal): Promise<Watchlist> {
  const value = await request('/watchlist', { signal });
  return checked(
    value,
    (v) =>
      object(v) &&
      Array.isArray(v.items) &&
      v.items.every(watchItem) &&
      Number.isInteger(v.total) &&
      v.total === v.items.length,
  );
}

export async function updateWatchlist(id: string, add: boolean): Promise<void> {
  const value = await request(`/watchlist/${encodeURIComponent(id)}`, {
    method: add ? 'PUT' : 'DELETE',
  });
  if (add) checked(value, (v) => watchItem(v) && v.instrument.id === id);
}

export async function getOverview(id: string, signal?: AbortSignal): Promise<Overview> {
  const value = await request(`/instruments/${encodeURIComponent(id)}/overview`, { signal });
  return checked(
    value,
    (v) =>
      object(v) &&
      instrument(v.instrument) &&
      v.instrument.id === id &&
      object(v.view_context) &&
      text(v.view_context.id) &&
      v.view_context.instrument_id === id &&
      (v.data_mode === 'unavailable'
        ? v.quote === null &&
          v.strategy === null &&
          Array.isArray(v.metrics) &&
          v.metrics.length === 0 &&
          quality(v.quality)
        : publishedOverview(v, id)),
  );
}

export async function getSection(
  id: string,
  section: SectionName,
  viewContext: string | undefined,
  signal?: AbortSignal,
): Promise<Section> {
  const params = new URLSearchParams();
  if ((section === 'bars' || section === 'observations') && viewContext)
    params.set('view_context', viewContext);
  const value = await request(
    `/instruments/${encodeURIComponent(id)}/${section}${params.size ? `?${params}` : ''}`,
    { signal },
  );
  return checked(
    value,
    (v) =>
      object(v) &&
      v.instrument_id === id &&
      v.data_mode === 'unavailable' &&
      (section !== 'bars' ||
        (Object.hasOwn(v, 'session_projection') && v.session_projection === null)) &&
      quality(v.quality) &&
      Array.isArray(v.items) &&
      v.items.length === 0 &&
      v.summary === null &&
      v.next_cursor === null &&
      v.as_of === null,
  );
}

function timestamp(value: unknown): value is string {
  return text(value) && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));
}
function isoDate(value: unknown): value is string {
  return (
    text(value) &&
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString().slice(0, 10) === value
  );
}
function decimal(value: unknown): value is string {
  return text(value) && /^-?\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value));
}
function nullableDecimal(value: unknown): boolean {
  return value === null || decimal(value);
}
function nullableText(value: unknown): boolean {
  return value === null || text(value);
}
function publishedMode(value: unknown, id: string): value is PublishedMode {
  return value === 'fixture' ? id.startsWith('TEST:') : value === 'real' && !id.startsWith('TEST:');
}
function context(value: unknown, id: string): value is ViewContext {
  return (
    object(value) &&
    text(value.id) &&
    value.instrument_id === id &&
    text(value.snapshot_id) &&
    timestamp(value.quote_cutoff) &&
    nullableText(value.strategy_result_id)
  );
}
function bar(value: unknown): value is PublishedBar {
  return (
    object(value) &&
    text(value.id) &&
    isoDate(value.trading_date) &&
    ['open', 'high', 'low', 'close', 'volume', 'turnover'].every((key) => decimal(value[key])) &&
    Number(value.low) > 0 &&
    Number(value.low) <= Number(value.open) &&
    Number(value.low) <= Number(value.close) &&
    Number(value.high) >= Number(value.open) &&
    Number(value.high) >= Number(value.close) &&
    Number(value.volume) >= 0 &&
    Number(value.turnover) >= 0 &&
    timestamp(value.completed_at) &&
    timestamp(value.received_at) &&
    (value.source_published_at === null || timestamp(value.source_published_at)) &&
    ['raw_hash', 'source_id', 'currency', 'normalization_version'].every((key) =>
      text(value[key]),
    ) &&
    value.price_basis === 'unadjusted' &&
    value.volume_unit === 'share' &&
    nullableText(value.revises_id)
  );
}
function observation(value: unknown): value is PublishedObservation {
  return (
    object(value) &&
    ['id', 'strategy_version_id', 'snapshot_id', 'input_hash', 'run_id'].every((key) =>
      text(value[key]),
    ) &&
    ['formal', 'initialization', 'backfill', 'revision'].includes(String(value.kind)) &&
    ['bullish', 'neutral', 'unavailable'].includes(String(value.status)) &&
    isoDate(value.decision_date) &&
    timestamp(value.observed_at) &&
    nullableDecimal(value.ma5) &&
    nullableDecimal(value.ma20) &&
    nullableText(value.reason_code) &&
    Number.isSafeInteger(value.attempt) &&
    Number(value.attempt) >= 1 &&
    nullableText(value.revises_id)
  );
}
function publicEvidence(value: unknown): boolean {
  return object(value) && Array.isArray(value.evidence_refs) && value.evidence_refs.every(text);
}
function publishedOverview(value: Record<string, unknown>, id: string): boolean {
  return (
    publishedMode(value.data_mode, id) &&
    object(value.instrument) &&
    value.instrument.asset_type === 'etf' &&
    value.instrument.verification_status ===
      (value.data_mode === 'fixture' ? 'fixture' : 'verified') &&
    context(value.view_context, id) &&
    bar(value.quote) &&
    value.quote.currency === value.instrument.currency &&
    timestamp((value.quote as Record<string, unknown>).as_of) &&
    ['previous_close', 'change', 'change_ratio'].every((key) =>
      nullableDecimal((value.quote as Record<string, unknown>)[key]),
    ) &&
    (value.strategy === null || observation(value.strategy)) &&
    typeof value.strategy_lagging === 'boolean' &&
    typeof value.strategy_inputs_changed === 'boolean' &&
    (value.provenance === undefined ||
      (object(value.provenance) &&
        (value.provenance.source_evidence === undefined ||
          publicEvidence(value.provenance.source_evidence)) &&
        (value.provenance.calendar_evidence === undefined ||
          publicEvidence(value.provenance.calendar_evidence)) &&
        text(value.provenance.calendar_id) &&
        isoDate(value.provenance.calendar_covered_start) &&
        isoDate(value.provenance.calendar_covered_end) &&
        timestamp(value.provenance.calendar_as_of) &&
        text(value.provenance.input_hash))) &&
    value.view_context.strategy_result_id ===
      (value.strategy === null ? null : (value.strategy as PublishedObservation).id) &&
    object(value.quality) &&
    ['valid', 'stale'].includes(String(value.quality.status)) &&
    text(value.quality.reason)
  );
}
function orderedBars(value: unknown): boolean {
  return (
    Array.isArray(value) &&
    value.every(
      (item, index) =>
        bar(item) &&
        nullableDecimal((item as Record<string, unknown>).ma5) &&
        nullableDecimal((item as Record<string, unknown>).ma20) &&
        (index === 0 || item.trading_date > value[index - 1].trading_date),
    )
  );
}
function observationEvidence(value: unknown): value is ObservationEvidence {
  return (
    object(value) &&
    object(value.inputs) &&
    text(value.inputs.calendar_id) &&
    timestamp(value.inputs.cutoff) &&
    Number.isSafeInteger(value.inputs.sample_count) &&
    Number(value.inputs.sample_count) >= 1 &&
    Array.isArray(value.inputs.bars) &&
    value.inputs.bars.length <= Math.min(20, Number(value.inputs.sample_count)) &&
    value.inputs.bars.every(bar) &&
    observation(value)
  );
}

export async function getPublishedBars(
  id: string,
  mode: PublishedMode,
  viewContext: string,
  range: '1m' | '3m' | '6m' | '1y' | 'all',
  signal?: AbortSignal,
): Promise<PublishedBars> {
  // Type assertions do not admit an unknown wire range at runtime.
  if (typeof range !== 'string' || !['1m', '3m', '6m', '1y', 'all'].includes(range))
    throw new MarketApiError('INVALID_RESPONSE');
  const params = new URLSearchParams({ view_context: viewContext, interval: range });
  const started = performance.now();
  const value = await request(`/instruments/${encodeURIComponent(id)}/bars?${params}`, { signal });
  const result = checked<PublishedBars>(
    value,
    (v) =>
      object(v) &&
      v.instrument_id === id &&
      v.data_mode === mode &&
      publishedMode(v.data_mode, id) &&
      context(v.view_context, id) &&
      v.view_context.id === viewContext &&
      orderedBars(v.items) &&
      v.next_cursor === null &&
      isoDate(v.as_of),
  );
  try {
    const coverage = parseMarketCoverage(result.coverage, {
      kind: 'etf',
      mode,
      view_context: result.view_context,
      as_of: result.as_of,
      range,
      items: result.items,
    });
    parseMarketSessionProjection(result.session_projection, coverage);
    markMarketCoverageReceived(result.coverage, started);
  } catch {
    throw new MarketApiError('INVALID_RESPONSE');
  }
  return result;
}

export async function getPublishedObservations(
  id: string,
  mode: PublishedMode,
  viewContext: string,
  cursor: string | undefined,
  signal?: AbortSignal,
  limit: 3 | 20 = 20,
): Promise<PublishedObservations> {
  const params = new URLSearchParams({ view_context: viewContext, limit: String(limit) });
  if (cursor) params.set('cursor', cursor);
  const value = await request(`/instruments/${encodeURIComponent(id)}/observations?${params}`, {
    signal,
  });
  return checked(
    value,
    (v) =>
      object(v) &&
      v.instrument_id === id &&
      v.data_mode === mode &&
      publishedMode(v.data_mode, id) &&
      context(v.view_context, id) &&
      v.view_context.id === viewContext &&
      Array.isArray(v.items) &&
      v.items.length <= limit &&
      v.items.every(observationEvidence) &&
      new Set(v.items.map((item) => item.id)).size === v.items.length &&
      nullableText(v.next_cursor) &&
      (v.items.length > 0 || v.next_cursor === null) &&
      v.next_cursor !== cursor &&
      timestamp(v.as_of),
  );
}

/** Validate the loaded prefix without inventing a total or equating historical snapshots. */
export function validatePublishedObservationPages(
  pages: readonly PublishedObservations[],
  expectedContext: ViewContext,
  mode: PublishedMode,
): void {
  if (
    !Array.isArray(pages) ||
    !object(expectedContext) ||
    !text(expectedContext.instrument_id) ||
    !context(expectedContext, expectedContext.instrument_id) ||
    !publishedMode(mode, expectedContext.instrument_id)
  )
    throw new MarketApiError('INVALID_RESPONSE');
  const contextFields = [
    'id',
    'instrument_id',
    'snapshot_id',
    'quote_cutoff',
    'strategy_result_id',
  ] as const;
  const ids = new Set<string>();
  const cursors = new Set<string>();
  for (const [index, page] of pages.entries()) {
    if (
      !object(page) ||
      page.instrument_id !== expectedContext.instrument_id ||
      page.data_mode !== mode ||
      !context(page.view_context, expectedContext.instrument_id) ||
      page.as_of !== expectedContext.quote_cutoff ||
      !Array.isArray(page.items) ||
      page.items.length > 20 ||
      !page.items.every(observationEvidence)
    )
      throw new MarketApiError('INVALID_RESPONSE');
    const pageContext = page.view_context;
    const nextCursor = page.next_cursor;
    if (
      contextFields.some((field) => pageContext[field] !== expectedContext[field]) ||
      !(nextCursor === null || text(nextCursor)) ||
      (page.items.length === 0 && nextCursor !== null) ||
      (index > 0 && pages[index - 1].next_cursor === null) ||
      (nextCursor !== null && cursors.has(nextCursor))
    )
      throw new MarketApiError('INVALID_RESPONSE');
    for (const item of page.items) {
      if (ids.has(item.id)) throw new MarketApiError('INVALID_RESPONSE');
      ids.add(item.id);
    }
    if (nextCursor !== null) cursors.add(nextCursor);
  }
}

export type CollectionStatus = {
  status: 'blocked' | 'configured';
  reason_code: string | null;
  metadata_as_of: string | null;
  worker_status: 'online' | 'late' | 'unknown';
  worker_last_scan: string | null;
  worker_reason: string | null;
  scheduler: 'worker_minute_scan';
  window: string;
  retry_minutes: number;
  simulation_enabled: false;
  message: string;
};
export type ResearchRun = {
  id: string;
  instrument_id: string;
  decision_date: string;
  kind: PublishedObservation['kind'];
  data_mode: PublishedMode;
  window_start: string;
  window_end: string;
  status: 'queued' | 'running' | 'retry_wait' | 'succeeded' | 'failed' | 'missed' | 'blocked';
  reason_code: string | null;
  attempt: number;
  observation_id: string | null;
  snapshot_id: string | null;
};
export async function getCollectionStatus(signal?: AbortSignal): Promise<CollectionStatus> {
  return checked(
    await request('/research/collection-status', { signal }),
    (v) =>
      object(v) &&
      (v.status === 'blocked' || v.status === 'configured') &&
      nullableText(v.reason_code) &&
      (v.metadata_as_of === null || timestamp(v.metadata_as_of)) &&
      ['online', 'late', 'unknown'].includes(String(v.worker_status)) &&
      (v.worker_last_scan === null || timestamp(v.worker_last_scan)) &&
      (v.worker_status !== 'online' || timestamp(v.worker_last_scan)) &&
      nullableText(v.worker_reason) &&
      v.scheduler === 'worker_minute_scan' &&
      text(v.window) &&
      Number.isSafeInteger(v.retry_minutes) &&
      Number(v.retry_minutes) > 0 &&
      v.simulation_enabled === false &&
      text(v.message),
  );
}
export async function getResearchRuns(
  id: string,
  signal?: AbortSignal,
): Promise<{ items: ResearchRun[] }> {
  const params = new URLSearchParams({ instrument_id: id, limit: '20' });
  return checked(
    await request(`/research/runs?${params}`, { signal }),
    (v) =>
      object(v) &&
      Array.isArray(v.items) &&
      v.items.length <= 20 &&
      v.items.every(
        (item) =>
          object(item) &&
          text(item.id) &&
          item.instrument_id === id &&
          isoDate(item.decision_date) &&
          ['formal', 'initialization', 'backfill', 'revision'].includes(String(item.kind)) &&
          publishedMode(item.data_mode, id) &&
          timestamp(item.window_start) &&
          timestamp(item.window_end) &&
          ['queued', 'running', 'retry_wait', 'succeeded', 'failed', 'missed', 'blocked'].includes(
            String(item.status),
          ) &&
          nullableText(item.reason_code) &&
          Number.isSafeInteger(item.attempt) &&
          Number(item.attempt) >= 0 &&
          nullableText(item.observation_id) &&
          nullableText(item.snapshot_id),
      ),
  );
}
