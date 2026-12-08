import { apiFetch } from '../platform/api-fetch';
import { StrategyApiError } from './api';

export type DatasetBasis = {
  label: string;
  price_basis: 'unadjusted';
  bar_count: number;
  captured_from: string | null;
  captured_through: string | null;
  unknown_publication_count: number;
  source_refs: string[];
  execution_model: 'daily_open_proxy';
};
export type Dataset = {
  id: string;
  label: string;
  instrument_id: string;
  data_mode: 'real' | 'fixture';
  currency: string;
  start_at: string;
  end_at: string;
  availability_policy: 'strict' | 'assume_after_close';
  decision_delay_minutes: number;
  rules: Record<string, string | number | null>;
  corporate_action_coverage: {
    complete: boolean;
    starts_at: string;
    ends_at: string;
    evidence_hash: string;
  };
  derived_export_allowed: boolean;
  basis?: DatasetBasis | null;
};
export type BacktestRun = {
  id: string;
  release_id: string;
  dataset_id: string;
  kind: 'historical_backtest';
  data_mode: 'real' | 'fixture';
  status: 'queued' | 'running' | 'retry_wait' | 'succeeded' | 'failed' | 'cancelled';
  reason_code: string | null;
  attempt: number;
  created_at: string;
  updated_at: string;
  report_id: string | null;
  instrument_id: string;
  currency: string;
  start_at: string;
  end_at: string;
  initial_cash: string;
};
export type Metrics = {
  complete: boolean;
  as_of: string;
  equity: string | null;
  nav: string | null;
  cumulative_return: string | null;
  interval_return: string | null;
  maximum_drawdown: string | null;
  current_drawdown: string | null;
  fees: string;
  order_count: number;
  fill_count: number;
  turnover: string | null;
};
export type Valuation = {
  complete: boolean;
  nav: string | null;
  equity: string | null;
  as_of: string;
};
export type NavPoint = {
  as_of: string;
  known_at: string;
  strategy: Valuation;
  benchmark: Valuation;
};
export type Trade = {
  order_id: string;
  instrument_id: string;
  side: 'buy' | 'sell';
  quantity: string;
  price: string;
  commission: string;
  tax: string;
  assumed_executed_at: string;
  confirmed_at: string;
};
export type Position = {
  instrument_id: string;
  quantity: string;
  total_cost: string;
  average_cost: string | null;
};
export type LedgerEvent = {
  event_id: string;
  kind: string;
  effective_at: string;
  booked_at: string;
  cash: string;
  quantity: string;
  commission: string;
  tax: string;
};
export type BacktestReport = {
  id: string;
  run_id: string;
  created_at: string;
  kind: 'historical_backtest';
  data_mode: 'real' | 'fixture';
  release_id: string;
  dataset_id: string;
  environment: Record<string, unknown>;
  dataset_basis?: DatasetBasis | null;
  result: {
    report_type: 'historical_backtest';
    input_hash: string;
    report_hash: string;
    data_mode: 'real' | 'fixture';
    research_quality: 'historical' | 'limited';
    status: 'completed' | 'incomplete' | 'cancelled';
    warnings: string[];
    series: NavPoint[];
    strategy_metrics: Metrics;
    benchmark_metrics: Metrics;
    return_difference: string | null;
    strategy_positions: Position[];
    benchmark_positions: Position[];
    strategy_trades: Trade[];
    benchmark_trades: Trade[];
    strategy_account: { events: LedgerEvent[] };
    benchmark_account: { events: LedgerEvent[] };
    manifest: {
      input: {
        instrument_id: string;
        currency: string;
        start_at: string;
        end_at: string;
        initial_cash: string;
        availability_policy: 'strict' | 'assume_after_close';
        rules: Record<string, string | number | null>;
        bars_summary: { count: number; sha256: string };
        [key: string]: unknown;
      };
      [key: string]: unknown;
    };
  };
};
const record = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const text = (v: unknown): v is string => typeof v === 'string' && v.length > 0;
const oneOf = (v: unknown, allowed: readonly string[]) =>
  typeof v === 'string' && allowed.includes(v);
function time(v: unknown): v is string {
  // Backtest service timestamps are UTC, including Python microsecond precision.
  if (
    typeof v !== 'string' ||
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(v)
  )
    return false;
  const parsed = Date.parse(v);
  return Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 19) === v.slice(0, 19);
}
const decimal = (v: unknown) =>
  typeof v === 'string' && /^-?\d+(?:\.\d+)?$/.test(v) && Number.isFinite(Number(v));
function decimalIdentity(value: string): string {
  // Compare frozen cash exactly, without converting financial values to floats.
  const [whole, fraction = ''] = value.split('.');
  const normalizedWhole = whole.replace(/^(-?)0+(?=\d)/, '$1');
  const normalizedFraction = fraction.replace(/0+$/, '');
  const normalized = `${normalizedWhole}${normalizedFraction ? `.${normalizedFraction}` : ''}`;
  return normalized === '-0' ? '0' : normalized;
}
function maxOrderQuantity(rules: Record<string, unknown>): boolean {
  const value = rules.max_order_quantity;
  if (!('max_order_quantity' in rules) || value === null) return true;
  const lot = rules.lot_size;
  if (typeof value !== 'string' || typeof lot !== 'string' || !decimal(value) || !decimal(lot))
    return false;
  // Align decimal places before testing whole lots; floating remainders lose precision.
  const [quantityWhole, quantityFraction = ''] = value.split('.');
  const [lotWhole, lotFraction = ''] = lot.split('.');
  const scale = Math.max(quantityFraction.length, lotFraction.length);
  const quantityUnits = BigInt(`${quantityWhole}${quantityFraction.padEnd(scale, '0')}`);
  const lotUnits = BigInt(`${lotWhole}${lotFraction.padEnd(scale, '0')}`);
  return quantityUnits > 0n && lotUnits > 0n && quantityUnits % lotUnits === 0n;
}
const nullable = (v: unknown) => v === null || decimal(v);
const mode = (v: unknown) => v === 'real' || v === 'fixture';
const count = (v: unknown) => Number.isInteger(v) && Number(v) >= 0;
function sourceRef(v: unknown): boolean {
  if (typeof v !== 'string' || /\s/.test(v)) return false;
  if (v.startsWith('docs/') && !v.includes('\\')) {
    return v
      .split('#')[0]
      .split('/')
      .every((part) => part !== '' && part !== '.' && part !== '..');
  }
  if (!v.startsWith('https://')) return false;
  try {
    const url = new URL(v);
    return url.protocol === 'https:' && url.hostname !== '' && !url.username && !url.password;
  } catch {
    return false;
  }
}
function utcOrderKey(value: string): string {
  const [seconds, fraction = ''] = value.replace(/(?:Z|\+00:00)$/, '').split('.');
  return `${seconds}.${fraction.padEnd(6, '0')}`;
}
function datasetBasis(v: unknown): v is DatasetBasis {
  if (!record(v)) return false;
  const fields = [
    'label',
    'price_basis',
    'bar_count',
    'captured_from',
    'captured_through',
    'unknown_publication_count',
    'source_refs',
    'execution_model',
  ];
  return (
    Object.keys(v).length === fields.length &&
    fields.every((key) => key in v) &&
    text(v.label) &&
    v.label.trim().length > 0 &&
    v.price_basis === 'unadjusted' &&
    count(v.bar_count) &&
    count(v.unknown_publication_count) &&
    Number(v.unknown_publication_count) <= Number(v.bar_count) &&
    Array.isArray(v.source_refs) &&
    v.source_refs.every(sourceRef) &&
    v.execution_model === 'daily_open_proxy' &&
    (v.bar_count === 0
      ? v.captured_from === null && v.captured_through === null
      : time(v.captured_from) &&
        time(v.captured_through) &&
        utcOrderKey(v.captured_from) <= utcOrderKey(v.captured_through))
  );
}
function optionalBasis(v: Record<string, unknown>, key: string): boolean {
  return !(key in v) || v[key] === null || datasetBasis(v[key]);
}
function checked<T>(v: unknown, valid: (v: unknown) => boolean): T {
  if (!valid(v)) throw new StrategyApiError(0, 'INVALID_RESPONSE');
  return v as T;
}
async function response(path: string, init?: RequestInit) {
  let result: Response;
  try {
    result = await apiFetch(`/api/v1/backtests${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...init?.headers },
    });
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error;
    throw new StrategyApiError(0, 'NETWORK_ERROR');
  }
  if (!result.ok) {
    const value: unknown = await result.json().catch(() => null);
    const detail = record(value) && record(value.detail) ? value.detail : null;
    throw new StrategyApiError(result.status, String(detail?.code ?? 'BACKTEST_UNAVAILABLE'));
  }
  return result;
}
async function json(path: string, init?: RequestInit): Promise<unknown> {
  return (await response(path, init)).json().catch(() => {
    throw new StrategyApiError(0, 'INVALID_RESPONSE');
  });
}
function dataset(v: unknown): boolean {
  return (
    record(v) &&
    text(v.id) &&
    text(v.label) &&
    text(v.instrument_id) &&
    mode(v.data_mode) &&
    text(v.currency) &&
    time(v.start_at) &&
    time(v.end_at) &&
    oneOf(v.availability_policy, ['strict', 'assume_after_close']) &&
    count(v.decision_delay_minutes) &&
    record(v.rules) &&
    v.rules.currency === v.currency &&
    [
      'lot_size',
      'tick_size',
      'buy_fee_rate',
      'sell_fee_rate',
      'minimum_fee',
      'buy_tax_rate',
      'sell_tax_rate',
      'slippage_bps',
      'money_quantum',
      'participation',
      'cash_buffer',
    ].every((key) => decimal((v.rules as Record<string, unknown>)[key])) &&
    count(v.rules.cutoff_minutes) &&
    maxOrderQuantity(v.rules) &&
    record(v.corporate_action_coverage) &&
    typeof v.corporate_action_coverage.complete === 'boolean' &&
    time(v.corporate_action_coverage.starts_at) &&
    time(v.corporate_action_coverage.ends_at) &&
    text(v.corporate_action_coverage.evidence_hash) &&
    typeof v.derived_export_allowed === 'boolean' &&
    optionalBasis(v, 'basis')
  );
}
function run(v: unknown): boolean {
  return (
    record(v) &&
    text(v.id) &&
    text(v.release_id) &&
    text(v.dataset_id) &&
    v.kind === 'historical_backtest' &&
    mode(v.data_mode) &&
    oneOf(v.status, ['queued', 'running', 'retry_wait', 'succeeded', 'failed', 'cancelled']) &&
    (v.reason_code === null || text(v.reason_code)) &&
    count(v.attempt) &&
    time(v.created_at) &&
    time(v.updated_at) &&
    (v.report_id === null || text(v.report_id)) &&
    text(v.instrument_id) &&
    text(v.currency) &&
    time(v.start_at) &&
    time(v.end_at) &&
    decimal(v.initial_cash)
  );
}
function metrics(v: unknown): boolean {
  return (
    record(v) &&
    typeof v.complete === 'boolean' &&
    time(v.as_of) &&
    [
      'equity',
      'nav',
      'cumulative_return',
      'interval_return',
      'maximum_drawdown',
      'current_drawdown',
      'turnover',
    ].every((key) => nullable(v[key])) &&
    decimal(v.fees) &&
    count(v.order_count) &&
    count(v.fill_count)
  );
}
function valuation(v: unknown): boolean {
  return (
    record(v) &&
    typeof v.complete === 'boolean' &&
    time(v.as_of) &&
    nullable(v.nav) &&
    nullable(v.equity)
  );
}
function point(v: unknown): boolean {
  return (
    record(v) &&
    time(v.as_of) &&
    time(v.known_at) &&
    valuation(v.strategy) &&
    valuation(v.benchmark)
  );
}
function trade(v: unknown): boolean {
  return (
    record(v) &&
    text(v.order_id) &&
    text(v.instrument_id) &&
    oneOf(v.side, ['buy', 'sell']) &&
    ['quantity', 'price', 'commission', 'tax'].every((key) => decimal(v[key])) &&
    time(v.assumed_executed_at) &&
    time(v.confirmed_at)
  );
}
function position(v: unknown): boolean {
  return (
    record(v) &&
    text(v.instrument_id) &&
    decimal(v.quantity) &&
    decimal(v.total_cost) &&
    nullable(v.average_cost)
  );
}
function account(v: unknown): boolean {
  return (
    record(v) &&
    Array.isArray(v.events) &&
    v.events.every(
      (item) =>
        record(item) &&
        text(item.event_id) &&
        text(item.kind) &&
        time(item.effective_at) &&
        time(item.booked_at) &&
        ['cash', 'quantity', 'commission', 'tax'].every((key) => decimal(item[key])),
    )
  );
}
function report(v: unknown): boolean {
  if (
    !record(v) ||
    !text(v.id) ||
    !text(v.run_id) ||
    !time(v.created_at) ||
    v.kind !== 'historical_backtest' ||
    !mode(v.data_mode) ||
    !text(v.release_id) ||
    !text(v.dataset_id) ||
    !record(v.environment) ||
    !optionalBasis(v, 'dataset_basis') ||
    !record(v.result)
  )
    return false;
  const r = v.result;
  return (
    r.report_type === 'historical_backtest' &&
    r.data_mode === v.data_mode &&
    text(r.input_hash) &&
    text(r.report_hash) &&
    oneOf(r.research_quality, ['historical', 'limited']) &&
    oneOf(r.status, ['completed', 'incomplete', 'cancelled']) &&
    Array.isArray(r.warnings) &&
    r.warnings.every(text) &&
    Array.isArray(r.series) &&
    r.series.every(point) &&
    metrics(r.strategy_metrics) &&
    metrics(r.benchmark_metrics) &&
    nullable(r.return_difference) &&
    [r.strategy_trades, r.benchmark_trades].every(
      (items) => Array.isArray(items) && items.every(trade),
    ) &&
    [r.strategy_positions, r.benchmark_positions].every(
      (items) => Array.isArray(items) && items.every(position),
    ) &&
    account(r.strategy_account) &&
    account(r.benchmark_account) &&
    record(r.manifest) &&
    record(r.manifest.input) &&
    text(r.manifest.input.instrument_id) &&
    text(r.manifest.input.currency) &&
    time(r.manifest.input.start_at) &&
    time(r.manifest.input.end_at) &&
    decimal(r.manifest.input.initial_cash) &&
    oneOf(r.manifest.input.availability_policy, ['strict', 'assume_after_close']) &&
    record(r.manifest.input.rules) &&
    maxOrderQuantity(r.manifest.input.rules) &&
    record(r.manifest.input.bars_summary) &&
    count(r.manifest.input.bars_summary.count) &&
    (v.dataset_basis == null ||
      (v.dataset_basis as DatasetBasis).bar_count === r.manifest.input.bars_summary.count) &&
    !('bars' in r.manifest.input)
  );
}
export async function getDatasets(instrumentId: string, signal?: AbortSignal) {
  const v = await json(`/datasets?${new URLSearchParams({ instrument_id: instrumentId })}`, {
    signal,
  });
  return checked<{ items: Dataset[] }>(
    v,
    (value) =>
      record(value) &&
      Array.isArray(value.items) &&
      value.items.every(
        (item) => dataset(item) && (item as Dataset).instrument_id === instrumentId,
      ),
  );
}
export async function getBacktestRuns(releaseId: string, limit: number, signal?: AbortSignal) {
  const v = await json(
    `/runs?${new URLSearchParams({ release_id: releaseId, limit: String(limit) })}`,
    { signal },
  );
  return checked<{ items: BacktestRun[] }>(
    v,
    (value) =>
      record(value) &&
      Array.isArray(value.items) &&
      value.items.every((item) => run(item) && (item as BacktestRun).release_id === releaseId),
  );
}
export async function createBacktest(
  releaseId: string,
  datasetId: string,
  initialCash: string,
  key: string,
) {
  const v = await json('/runs', {
    method: 'POST',
    body: JSON.stringify({
      release_id: releaseId,
      dataset_id: datasetId,
      initial_cash: initialCash,
      idempotency_key: key,
    }),
  });
  return checked<BacktestRun>(
    v,
    (value) =>
      run(value) &&
      (value as BacktestRun).release_id === releaseId &&
      (value as BacktestRun).dataset_id === datasetId,
  );
}
export async function cancelBacktest(id: string) {
  const v = await json(`/runs/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
  return checked<BacktestRun>(v, (value) => run(value) && (value as BacktestRun).id === id);
}
export async function getBacktestReport(run: BacktestRun, signal?: AbortSignal) {
  const v = await json(`/reports/${encodeURIComponent(run.report_id!)}`, { signal });
  return parseBacktestReport(v, run);
}
/** Pure shared admission; each caller retains its own transport contract. */
export function parseBacktestReport(v: unknown, run: BacktestRun): BacktestReport {
  return checked<BacktestReport>(
    v,
    (value) =>
      report(value) &&
      (value as BacktestReport).id === run.report_id &&
      (value as BacktestReport).run_id === run.id &&
      (value as BacktestReport).release_id === run.release_id &&
      (value as BacktestReport).dataset_id === run.dataset_id &&
      (value as BacktestReport).data_mode === run.data_mode &&
      (value as BacktestReport).result.manifest.input.instrument_id === run.instrument_id &&
      (value as BacktestReport).result.manifest.input.currency === run.currency &&
      (value as BacktestReport).result.manifest.input.start_at === run.start_at &&
      (value as BacktestReport).result.manifest.input.end_at === run.end_at &&
      decimalIdentity((value as BacktestReport).result.manifest.input.initial_cash) ===
        decimalIdentity(run.initial_cash),
  );
}
export function backtestError(error: unknown): string {
  if (error instanceof StrategyApiError) {
    if (error.code === 'DERIVED_EXPORT_NOT_ALLOWED')
      return '该来源暂未允许衍生报告导出，未生成下载文件。';
    if (error.code === 'EXECUTION_DATA_NOT_APPROVED')
      return '执行数据与交易规则尚未核验，不能启动回测。';
    if (error.code === 'INVALID_RESPONSE')
      return '报告身份、数据口径或响应格式不一致，已停止展示。';
    if (error.code === 'FROZEN_STRATEGY_UNAVAILABLE')
      return '当前算法环境与已发布版本不同，不能替换旧版本运行。';
    if (error.code === 'DATASET_TIMING_MISMATCH')
      return '发布版本与数据集的收盘后决策延迟不一致。请选择匹配数据集，或复制/新建草稿、调整延迟并校验发布新版本；不会修改旧发布版本。';
  }
  return '历史回测服务暂不可用，请重试此区块；不会用示例报告替代。';
}
