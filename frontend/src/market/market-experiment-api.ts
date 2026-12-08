import { apiFetch } from '../platform/api-fetch';
import type { AccountScope, FrozenStrategyRelease } from '../execution/accounts-api';
import {
  parseComparisonReport,
  type ComparisonAccountContext,
  type ComparisonRange,
  type ComparisonReport,
} from '../execution/comparison-api';

export type MarketExperimentChoice = {
  account_id: string;
  name: string;
  instrument_id: string;
  scope: AccountScope;
  currency: string;
  created_at: string;
  archived: boolean;
  release_archived: boolean;
  release: FrozenStrategyRelease;
};
export type MarketExperimentDirectory = {
  contract: 'market-experiment-directory/v1';
  scope: AccountScope;
  instrument_id: string;
  include_archived: boolean;
  checked_at: string;
  simulation_enabled: false;
  items: MarketExperimentChoice[];
  total_count: number;
  context: string;
  next_cursor: string | null;
};
type MissingReason =
  | 'BENCHMARK_NOT_CONFIGURED'
  | 'COMPARISON_WAITING'
  | 'COMPARISON_PENDING'
  | 'COMPARISON_BLOCKED';
type DrawdownReason =
  | 'REPORT_UNAVAILABLE'
  | 'REPORT_POINTS_INCOMPLETE'
  | 'REPORT_INITIAL_NAV_INVALID';
export type MarketExperimentSummary = {
  contract: 'market-experiment-summary/v1';
  scope: AccountScope;
  instrument_id: string;
  checked_at: string;
  account: MarketExperimentChoice & {
    initial_cash: string;
    binding_hash: string;
    revision: number;
    state_hash: string;
  };
  pair_id: string | null;
  current_status: 'not_configured' | 'waiting' | 'pending' | 'blocked' | 'ready' | 'incomplete';
  current_report_id: string | null;
  report_selection: 'current' | 'fixed';
  report: ComparisonReport | null;
  max_drawdown: {
    basis: 'selected_report_points';
    strategy: string | null;
    benchmark: string | null;
    reasons: DrawdownReason[];
  };
  missing_reason: MissingReason | null;
};
export type MarketExperimentReports = {
  contract: 'market-experiment-reports/v1';
  scope: AccountScope;
  instrument_id: string;
  account_id: string;
  release_id: string;
  pair_id: string | null;
  checked_at: string;
  items: Pick<
    ComparisonReport,
    'report_id' | 'start_at' | 'end_at' | 'known_at' | 'published_at' | 'status'
  >[];
  total_count: number;
  context: string;
  next_cursor: string | null;
};
export type MarketExperimentOptions = {
  instrumentId: string;
  scope: AccountScope;
  includeArchived?: boolean;
};
export type MarketExperimentDirectoryOptions = MarketExperimentOptions & {
  limit?: number;
  context?: string;
  cursor?: string;
};
export type MarketExperimentSummaryOptions = MarketExperimentOptions & {
  accountId: string;
  releaseId: string;
  reportId?: string;
  range?: ComparisonRange;
};
export type MarketExperimentReportsOptions = MarketExperimentDirectoryOptions & {
  accountId: string;
  releaseId: string;
};
type ErrorCode =
  | 'MARKET_EXPERIMENT_ACCOUNT_UNAVAILABLE'
  | 'MARKET_EXPERIMENT_RESPONSE_INVALID'
  | 'MARKET_EXPERIMENT_OPTIONS_INVALID'
  | 'MARKET_EXPERIMENT_REQUEST_FAILED';
export class MarketExperimentApiError extends Error {
  constructor(
    public code: ErrorCode,
    public status = 0,
  ) {
    super(code);
  }
}

const root = '/api/v1/market-experiments';
const choiceFields = [
  'account_id',
  'name',
  'instrument_id',
  'scope',
  'currency',
  'created_at',
  'archived',
  'release_archived',
  'release',
];
const summaryAccountFields = ['initial_cash', 'binding_hash', 'revision', 'state_hash'];
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const exact = (value: unknown, fields: string[]): value is Record<string, unknown> =>
  object(value) &&
  Object.keys(value).length === fields.length &&
  fields.every((field) => Object.hasOwn(value, field));
const uuid = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(value);
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const count = (value: unknown, minimum = 0): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= minimum;
const decimal = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value) &&
  value.length <= 512 &&
  Number.isFinite(Number(value));
const zero = (value: string) => /^0(?:\.0+)?$/.test(value);
const drawdownRatio = (value: unknown): value is string =>
  decimal(value) && /^(?:0(?:\.\d+)?|1(?:\.0+)?)$/.test(value);
const token = (value: unknown): value is string =>
  typeof value === 'string' && /^[A-Za-z0-9_-]{1,2048}$/.test(value);
function utc(value: unknown): bigint | null {
  if (typeof value !== 'string' || value.startsWith('0000')) return null;
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);
  if (!match) return null;
  const base = Date.parse(`${match[1]}Z`);
  if (!Number.isFinite(base) || new Date(base).toISOString().slice(0, 19) !== match[1]) return null;
  return BigInt(base) * 1000n + BigInt((match[2] ?? '').padEnd(6, '0'));
}
function invalid(): never {
  throw new MarketExperimentApiError('MARKET_EXPERIMENT_RESPONSE_INVALID', 502);
}
function invalidOptions(): never {
  throw new MarketExperimentApiError('MARKET_EXPERIMENT_OPTIONS_INVALID', 422);
}
function optionsParams(options: MarketExperimentOptions) {
  if (
    !object(options) ||
    !['real', 'fixture'].includes(options.scope) ||
    typeof options.instrumentId !== 'string' ||
    options.instrumentId.length > 64 ||
    !/^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(options.instrumentId) ||
    options.instrumentId.startsWith('TEST:') !== (options.scope === 'fixture') ||
    (options.includeArchived !== undefined && typeof options.includeArchived !== 'boolean')
  )
    invalidOptions();
  return new URLSearchParams({
    instrument_id: options.instrumentId,
    scope: options.scope,
    include_archived: String(options.includeArchived ?? false),
  });
}
function paginationParams(options: MarketExperimentDirectoryOptions, params: URLSearchParams) {
  const limit = options.limit ?? 20;
  if (
    !count(limit, 1) ||
    limit > 20 ||
    (options.context !== undefined && !token(options.context)) ||
    (options.cursor !== undefined && (!token(options.cursor) || options.context === undefined))
  )
    invalidOptions();
  params.set('limit', String(limit));
  if (options.context !== undefined) params.set('context', options.context);
  if (options.cursor !== undefined) params.set('cursor', options.cursor);
}
function accountParams(
  options: MarketExperimentSummaryOptions | MarketExperimentReportsOptions,
  params: URLSearchParams,
) {
  if (!uuid(options.accountId) || !uuid(options.releaseId)) invalidOptions();
  params.set('release_id', options.releaseId);
}
function identity(value: Record<string, unknown>, options: MarketExperimentOptions): bigint {
  const checked = utc(value.checked_at);
  if (
    value.scope !== options.scope ||
    value.instrument_id !== options.instrumentId ||
    checked === null
  )
    invalid();
  return checked;
}
function validChoice(
  value: unknown,
  options: MarketExperimentOptions,
  checked: bigint,
  summary = false,
): value is MarketExperimentChoice & Record<string, unknown> {
  if (
    !exact(value, summary ? [...choiceFields, ...summaryAccountFields] : choiceFields) ||
    !uuid(value.account_id) ||
    typeof value.name !== 'string' ||
    value.name.trim().length === 0 ||
    value.name.length > 80 ||
    value.instrument_id !== options.instrumentId ||
    value.scope !== options.scope ||
    typeof value.currency !== 'string' ||
    !/^[A-Z]{3}$/.test(value.currency) ||
    typeof value.archived !== 'boolean' ||
    typeof value.release_archived !== 'boolean' ||
    ((value.archived || value.release_archived) && !options.includeArchived) ||
    utc(value.created_at) === null ||
    !exact(value.release, [
      'id',
      'version',
      'algorithm_id',
      'published_at',
      'config_hash',
      'code_hash',
    ])
  )
    return false;
  const release = value.release;
  const published = utc(release.published_at);
  const created = utc(value.created_at)!;
  return (
    uuid(release.id) &&
    count(release.version, 1) &&
    ['dual-ma', 'price-momentum'].includes(release.algorithm_id as string) &&
    published !== null &&
    published <= created &&
    created <= checked &&
    hash(release.config_hash) &&
    hash(release.code_hash)
  );
}
function pagination(value: Record<string, unknown>, options: MarketExperimentDirectoryOptions) {
  if (
    !Array.isArray(value.items) ||
    value.items.length > (options.limit ?? 20) ||
    !count(value.total_count) ||
    !token(value.context) ||
    (options.context !== undefined && value.context !== options.context) ||
    !(value.next_cursor === null || token(value.next_cursor)) ||
    (value.next_cursor !== null &&
      (value.items.length !== (options.limit ?? 20) || value.next_cursor === options.cursor)) ||
    value.total_count < value.items.length + (value.next_cursor === null ? 0 : 1) ||
    (value.total_count > 0 && value.items.length === 0) ||
    (options.cursor === undefined &&
      value.next_cursor === null &&
      value.total_count !== value.items.length)
  )
    invalid();
}
type PageReferences = {
  contract: string;
  scope: AccountScope;
  instrument_id: string;
  total_count: number;
  context: string;
  next_cursor: string | null;
  items: unknown[];
};
function validatePages<T extends PageReferences>(
  pages: readonly T[],
  identityFields: (keyof T)[],
  itemId: (item: T['items'][number]) => string,
) {
  if (!Array.isArray(pages)) invalid();
  if (!pages.length) return;
  const first = pages[0];
  const seenIds = new Set<string>();
  const seenCursors = new Set<string>();
  let loaded = 0;
  for (let index = 0; index < pages.length; index++) {
    const page = pages[index];
    if (
      page.context !== first.context ||
      page.total_count !== first.total_count ||
      !count(page.total_count) ||
      !Array.isArray(page.items) ||
      page.items.length > 20 ||
      !token(page.context) ||
      !(page.next_cursor === null || token(page.next_cursor)) ||
      identityFields.some((field) => page[field] !== first[field]) ||
      (index > 0 && pages[index - 1].next_cursor === null)
    )
      invalid();
    for (const item of page.items) {
      const id = itemId(item);
      if (seenIds.has(id)) invalid();
      seenIds.add(id);
    }
    loaded += page.items.length;
    if (
      loaded > page.total_count ||
      (page.total_count > 0 && page.items.length === 0) ||
      (page.next_cursor === null ? loaded !== page.total_count : loaded >= page.total_count) ||
      (page.next_cursor !== null && seenCursors.has(page.next_cursor))
    )
      invalid();
    if (page.next_cursor !== null) seenCursors.add(page.next_cursor);
  }
}
/** Validate only reference membership across already parsed fixed directory pages. */
export function validateMarketExperimentDirectoryPages(
  pages: readonly MarketExperimentDirectory[],
): void {
  validatePages(
    pages,
    ['contract', 'scope', 'instrument_id', 'include_archived', 'simulation_enabled'],
    (item) => (item as MarketExperimentChoice).account_id,
  );
  let previous: MarketExperimentChoice | undefined;
  for (const page of pages)
    for (const item of page.items) {
      const currentTime = utc(item.created_at);
      const previousTime = previous && utc(previous.created_at);
      if (
        currentTime === null ||
        (previous &&
          (previousTime === null ||
            previousTime! < currentTime ||
            (previousTime === currentTime && previous.account_id <= item.account_id)))
      )
        invalid();
      previous = item;
    }
}
/** Report sequence order is private; do not invent a published-at ordering rule. */
export function validateMarketExperimentReportPages(
  pages: readonly MarketExperimentReports[],
): void {
  validatePages(
    pages,
    ['contract', 'scope', 'instrument_id', 'account_id', 'release_id', 'pair_id'],
    (item) => (item as MarketExperimentReports['items'][number]).report_id,
  );
}
function closedReport(value: unknown): void {
  if (
    !exact(value, [
      'contract',
      'pair_id',
      'currency',
      'data_mode',
      'report_id',
      'start_at',
      'end_at',
      'known_at',
      'published_at',
      'status',
      'points',
      'summary',
      'reasons',
    ]) ||
    !Array.isArray(value.points) ||
    !exact(value.summary, [
      'start_at',
      'end_at',
      'status',
      'point_count',
      'comparable_points',
      'strategy',
      'benchmark',
      'excess_return',
      'reasons',
    ])
  )
    invalid();
  for (const point of value.points) {
    if (!exact(point, ['kind', 'as_of', 'strategy', 'benchmark', 'comparable', 'reasons']))
      invalid();
    for (const role of ['strategy', 'benchmark'])
      if (
        !exact(point[role], [
          'status',
          'valuation_report_id',
          'account_revision',
          'equity',
          'nav',
          'cumulative_return',
          'fees',
          'dividend_net_paid',
          'dividend_tax_paid',
          'reasons',
        ])
      )
        invalid();
  }
  for (const role of ['strategy', 'benchmark'])
    if (
      !exact(value.summary[role], [
        'start_equity',
        'end_equity',
        'start_nav',
        'end_nav',
        'cumulative_return',
        'period_return',
        'cumulative_fees',
        'period_fees',
        'cumulative_dividend_net_paid',
        'period_dividend_net_paid',
        'cumulative_dividend_tax_paid',
        'period_dividend_tax_paid',
        'reasons',
      ])
    )
      invalid();
}
function accountContext(account: MarketExperimentSummary['account']): ComparisonAccountContext {
  return {
    id: account.account_id,
    data_mode: account.scope,
    instrument_id: account.instrument_id,
    created_at: account.created_at,
    initial_cash: account.initial_cash,
    currency: account.currency,
  };
}
function aborted(signal?: AbortSignal) {
  if (signal?.aborted) throw new DOMException('The read was aborted', 'AbortError');
}
async function request(
  path: string,
  params: URLSearchParams,
  signal?: AbortSignal,
): Promise<unknown> {
  aborted(signal);
  try {
    const response = await apiFetch(`${root}${path}?${params}`, { cache: 'no-store', signal });
    aborted(signal);
    if (!response.ok)
      throw new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED', response.status);
    let value: unknown;
    try {
      value = await response.json();
    } catch {
      aborted(signal);
      invalid();
    }
    aborted(signal);
    return value;
  } catch (error) {
    aborted(signal);
    if (error instanceof MarketExperimentApiError) throw error;
    if (object(error) && error.name === 'AbortError') throw error;
    throw new MarketExperimentApiError('MARKET_EXPERIMENT_REQUEST_FAILED');
  }
}
export async function getMarketExperimentDirectory(
  options: MarketExperimentDirectoryOptions,
  signal?: AbortSignal,
): Promise<MarketExperimentDirectory> {
  const params = optionsParams(options);
  paginationParams(options, params);
  const value = await request('', params, signal);
  if (
    !exact(value, [
      'contract',
      'scope',
      'instrument_id',
      'include_archived',
      'checked_at',
      'simulation_enabled',
      'items',
      'total_count',
      'context',
      'next_cursor',
    ]) ||
    value.contract !== 'market-experiment-directory/v1' ||
    value.include_archived !== (options.includeArchived ?? false) ||
    value.simulation_enabled !== false
  )
    invalid();
  const checked = identity(value, options);
  pagination(value, options);
  const items = value.items as unknown[];
  if (
    !items.every((item) => validChoice(item, options, checked)) ||
    new Set(items.map((item) => (item as MarketExperimentChoice).account_id)).size !== items.length
  )
    invalid();
  for (let index = 1; index < items.length; index++) {
    const previous = items[index - 1] as MarketExperimentChoice;
    const current = items[index] as MarketExperimentChoice;
    if (
      utc(previous.created_at)! < utc(current.created_at)! ||
      (utc(previous.created_at) === utc(current.created_at) &&
        previous.account_id <= current.account_id)
    )
      invalid();
  }
  return value as MarketExperimentDirectory;
}
export async function getMarketExperimentSummary(
  options: MarketExperimentSummaryOptions,
  signal?: AbortSignal,
  fullReport?: ComparisonReport,
): Promise<MarketExperimentSummary> {
  const params = optionsParams(options);
  accountParams(options, params);
  if (options.reportId !== undefined) {
    if (!hash(options.reportId)) invalidOptions();
    params.set('report_id', options.reportId);
  }
  if (options.range !== undefined) {
    const range = options.range;
    try {
      closedReport(fullReport);
    } catch {
      invalidOptions();
    }
    if (
      !exact(range, ['start_at', 'end_at']) ||
      utc(range.start_at) === null ||
      utc(range.end_at) === null ||
      utc(range.start_at)! > utc(range.end_at)! ||
      options.reportId === undefined ||
      fullReport === undefined ||
      fullReport.report_id !== options.reportId ||
      fullReport.data_mode !== options.scope ||
      !Array.isArray(fullReport.points) ||
      !fullReport.points.some((point) => utc(point.as_of) === utc(range.start_at)) ||
      !fullReport.points.some((point) => utc(point.as_of) === utc(range.end_at))
    )
      invalidOptions();
    params.set('start_at', range.start_at);
    params.set('end_at', range.end_at);
  }
  const value = await request(`/${options.accountId}`, params, signal);
  if (
    !exact(value, [
      'contract',
      'scope',
      'instrument_id',
      'checked_at',
      'account',
      'pair_id',
      'current_status',
      'current_report_id',
      'report_selection',
      'report',
      'max_drawdown',
      'missing_reason',
    ]) ||
    value.contract !== 'market-experiment-summary/v1'
  )
    invalid();
  const checked = identity(value, options);
  if (
    !validChoice(value.account, options, checked, true) ||
    !object(value.account) ||
    value.account.account_id !== options.accountId ||
    value.account.release.id !== options.releaseId ||
    !decimal(value.account.initial_cash) ||
    zero(value.account.initial_cash) ||
    !hash(value.account.binding_hash) ||
    !hash(value.account.state_hash) ||
    !count(value.account.revision) ||
    !(value.pair_id === null || hash(value.pair_id)) ||
    !['not_configured', 'waiting', 'pending', 'blocked', 'ready', 'incomplete'].includes(
      value.current_status as string,
    ) ||
    !(value.current_report_id === null || hash(value.current_report_id)) ||
    ['ready', 'incomplete'].includes(value.current_status as string) !==
      (value.current_report_id !== null) ||
    (value.current_status === 'not_configured') !== (value.pair_id === null) ||
    value.report_selection !== (options.reportId === undefined ? 'current' : 'fixed') ||
    !exact(value.max_drawdown, ['basis', 'strategy', 'benchmark', 'reasons']) ||
    value.max_drawdown.basis !== 'selected_report_points' ||
    !Array.isArray(value.max_drawdown.reasons)
  )
    invalid();
  const result = value as MarketExperimentSummary;
  const drawdown = result.max_drawdown;
  if (result.report === null) {
    const reason = {
      not_configured: 'BENCHMARK_NOT_CONFIGURED',
      waiting: 'COMPARISON_WAITING',
      pending: 'COMPARISON_PENDING',
      blocked: 'COMPARISON_BLOCKED',
    }[result.current_status as 'not_configured' | 'waiting' | 'pending' | 'blocked'];
    if (
      result.report_selection !== 'current' ||
      result.current_report_id !== null ||
      reason === undefined ||
      result.missing_reason !== reason ||
      drawdown.strategy !== null ||
      drawdown.benchmark !== null ||
      drawdown.reasons.length !== 1 ||
      drawdown.reasons[0] !== 'REPORT_UNAVAILABLE'
    )
      invalid();
  } else {
    if (result.pair_id === null || result.missing_reason !== null) invalid();
    closedReport(result.report);
    const context = accountContext(result.account);
    try {
      if (options.range !== undefined) {
        closedReport(fullReport);
        parseComparisonReport(fullReport, context, options.scope, result.pair_id, options.reportId);
      }
      parseComparisonReport(
        result.report,
        context,
        options.scope,
        result.pair_id,
        options.reportId ?? result.current_report_id!,
        options.range,
        fullReport,
      );
    } catch {
      invalid();
    }
    if (
      utc(result.report.published_at) === null ||
      utc(result.report.published_at)! > checked ||
      result.report.points.some(
        (point) =>
          point.strategy.account_revision !== null &&
          point.strategy.account_revision > result.account.revision,
      ) ||
      (result.report_selection === 'current' &&
        result.current_report_id !== result.report.report_id) ||
      (result.report.report_id === result.current_report_id &&
        (result.current_status === 'ready' ? 'complete' : 'incomplete') !==
          (options.range === undefined ? result.report.status : fullReport!.status))
    )
      invalid();
    const incomplete =
      result.report.status !== 'complete' ||
      result.report.points.some(
        (point) => !point.comparable || point.strategy.nav === null || point.benchmark.nav === null,
      );
    const badInitial = (['strategy', 'benchmark'] as const).some((role) =>
      zero(result.report!.points[0][role].nav ?? '0'),
    );
    const expectedReason = incomplete
      ? 'REPORT_POINTS_INCOMPLETE'
      : badInitial
        ? 'REPORT_INITIAL_NAV_INVALID'
        : null;
    if (expectedReason === null) {
      if (
        !drawdownRatio(drawdown.strategy) ||
        !drawdownRatio(drawdown.benchmark) ||
        drawdown.reasons.length !== 0
      )
        invalid();
    } else if (
      drawdown.strategy !== null ||
      drawdown.benchmark !== null ||
      drawdown.reasons.length !== 1 ||
      drawdown.reasons[0] !== expectedReason
    )
      invalid();
  }
  return result;
}
export async function getMarketExperimentReports(
  options: MarketExperimentReportsOptions,
  signal?: AbortSignal,
): Promise<MarketExperimentReports> {
  const params = optionsParams(options);
  accountParams(options, params);
  paginationParams(options, params);
  const value = await request(`/${options.accountId}/reports`, params, signal);
  if (
    !exact(value, [
      'contract',
      'scope',
      'instrument_id',
      'account_id',
      'release_id',
      'pair_id',
      'checked_at',
      'items',
      'total_count',
      'context',
      'next_cursor',
    ]) ||
    value.contract !== 'market-experiment-reports/v1' ||
    value.account_id !== options.accountId ||
    value.release_id !== options.releaseId ||
    !(value.pair_id === null || hash(value.pair_id))
  )
    invalid();
  const checked = identity(value, options);
  pagination(value, options);
  const items = value.items as unknown[];
  if (value.pair_id === null && (value.total_count !== 0 || items.length !== 0)) invalid();
  const ids = new Set<string>();
  for (const item of items) {
    if (
      !exact(item, ['report_id', 'start_at', 'end_at', 'known_at', 'published_at', 'status']) ||
      !hash(item.report_id) ||
      ids.has(item.report_id) ||
      !['complete', 'incomplete'].includes(item.status as string)
    )
      invalid();
    const start = utc(item.start_at),
      end = utc(item.end_at),
      known = utc(item.known_at),
      published = utc(item.published_at);
    if (
      start === null ||
      end === null ||
      known === null ||
      published === null ||
      start > end ||
      end > known ||
      known > published ||
      published > checked
    )
      invalid();
    ids.add(item.report_id);
  }
  return value as MarketExperimentReports;
}
