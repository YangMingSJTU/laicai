import { apiFetch } from '../platform/api-fetch';
import { attachHostJournalRegistration } from '../platform/host-journal-export-registration';
import { predictionExportCanonical, validatePredictionExport } from './prediction-export-format';
import { StrategyApiError, type Release } from './api';
import { isPredictionTarget, type PredictionTarget } from './prediction-target';
import { isOriginalPredictionUseReview, type PredictionUseReview } from './prediction-use-review';

export type PredictionScope = 'formal' | 'backfill';
export type PredictionDirection = 'bullish' | 'bearish' | 'neutral';
export type PredictionIssuance = {
  status: 'blocked' | 'not_checked';
  reason_code: string;
  checked_at: string;
};
export type PredictionSourceRef = {
  source_id: string;
  evidence_hash: string;
  reviewed_at: string;
  covered_start: string;
  covered_end: string;
  evidence_refs: string[];
  role: 'input' | 'maturity';
};
export type PredictionEvaluation = {
  id: string;
  version: number;
  evaluated_at: string;
  status: 'pending' | 'evaluated' | 'missing' | 'anomalous';
  actual_direction: PredictionDirection | null;
  realized_return: string | null;
  hit: boolean | null;
  reason_code: string | null;
  revises_id: string | null;
  revision_reason: string | null;
};
export type PredictionRow = {
  id: string;
  release_id: string;
  instrument_id: string;
  data_mode: 'real' | 'fixture';
  use_review: PredictionUseReview | null;
  kind: PredictionScope;
  decision_date: string;
  start_date: string;
  end_date: string;
  start_close_at: string;
  matures_at: string;
  generated_at: string;
  recorded_at: string;
  data_as_of: string;
  information_available_at: string;
  valid_until: string;
  action_not_before: string;
  action_condition: string;
  direction: PredictionDirection;
  target_weight: string;
  cash_weight: string;
  input_hash: string;
  snapshot_id: string;
  calendar_id: string;
  strategy_code_hash: string;
  evaluation_code_hash: string;
  schema_code_hash: string;
  config_hash: string;
  source_refs: PredictionSourceRef[];
  export_permission: {
    allowed: boolean;
    reason_code: 'DERIVED_EXPORT_NOT_ALLOWED' | null;
  };
  target: PredictionTarget;
  explanation: string;
  limitations: string[];
  status: 'pending' | 'awaiting_evaluation' | 'evaluated' | 'missing' | 'anomalous';
  evaluation: PredictionEvaluation | null;
};
export type PredictionPage = {
  release_id: string;
  instrument_id: string;
  data_mode: 'real' | 'fixture';
  scope: PredictionScope;
  target: PredictionTarget | null;
  context: string;
  as_of: string;
  issuance: PredictionIssuance;
  reason_code: 'PREDICTION_TARGET_REQUIRED' | 'NO_PREDICTIONS' | null;
  summary: {
    total: number;
    matured: number;
    valid: number;
    unassessable: number;
    pending: number;
    awaiting_evaluation: number;
    missing: number;
    anomalous: number;
    hits: number;
    hit_rate: string | null;
    small_sample: boolean;
    decision_date_groups: number;
    overlapping_horizons: boolean;
  };
  items: PredictionRow[];
  next_cursor: string | null;
};
export type EvaluationPage = {
  prediction_id: string;
  context: string;
  items: PredictionEvaluation[];
  next_cursor: string | null;
};
const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string =>
  typeof value === 'string' && value.trim().length > 0;
const nullableText = (value: unknown) => value === null || text(value);
const hash = (value: unknown) => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const oneOf = (value: unknown, allowed: readonly string[]) =>
  typeof value === 'string' && allowed.includes(value);
const decimal = (value: unknown) =>
  typeof value === 'string' && /^-?\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value));
const count = (value: unknown) => Number.isSafeInteger(value) && Number(value) >= 0;
function day(value: unknown): value is string {
  if (typeof value !== 'string' || !/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}
function instant(value: unknown): value is string {
  // Frozen historical inputs may retain a valid offset. Rendering always uses UTC.
  if (typeof value !== 'string') return false;
  const parts =
    /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$/.exec(value);
  return (
    parts !== null &&
    day(parts[1]) &&
    Number(parts[2]) < 24 &&
    Number(parts[3]) < 60 &&
    Number(parts[4]) < 60 &&
    (parts[5] === 'Z' ||
      (Number(parts[5].slice(1, 3)) < 24 && Number(parts[5].slice(4, 6)) < 60)) &&
    Number.isFinite(Date.parse(value))
  );
}
function micros(value: string): bigint {
  // Date retains milliseconds; append the remaining original Python microseconds.
  return (
    BigInt(Date.parse(value)) * 1000n +
    BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3))
  );
}
function validUseReview(value: Record<string, unknown>): boolean {
  if (value.data_mode === 'fixture')
    return (
      typeof value.instrument_id === 'string' &&
      value.instrument_id.startsWith('TEST:') &&
      value.use_review === null
    );
  if (!isOriginalPredictionUseReview(value.use_review) || !instant(value.generated_at))
    return false;
  const review = value.use_review.payload;
  return (
    value.instrument_id === review.instrument_id &&
    [value.start_date, value.end_date].every(
      (value) => typeof value === 'string' && value.slice(0, 4) === String(review.calendar_year),
    ) &&
    micros(review.reviewed_at) <= micros(value.generated_at) &&
    Array.isArray(value.source_refs) &&
    value.source_refs.every(
      (source) =>
        record(source) &&
        source.source_id === review.source_id &&
        source.evidence_hash === review.source_evidence_hash,
    )
  );
}
const direction = (value: unknown) => oneOf(value, ['bullish', 'bearish', 'neutral']);
const weightScale = 10_000_000_000n;
function weight(value: unknown): bigint | null {
  if (typeof value !== 'string' || !/^-?\d+(?:\.\d{1,10})?$/.test(value)) return null;
  const [whole, fraction = ''] = value.replace(/^-/, '').split('.');
  const integer = whole.replace(/^0+/, '') || '0';
  if (integer.length > 1 || integer > '1') return null;
  const units = BigInt(integer + fraction.padEnd(10, '0')) * (value.startsWith('-') ? -1n : 1n);
  return units >= 0n && units <= weightScale ? units : null;
}
function weights(value: Record<string, unknown>): boolean {
  const target = weight(value.target_weight);
  const cash = weight(value.cash_weight);
  return (
    target !== null &&
    cash !== null &&
    target + cash === weightScale &&
    (value.direction === 'bullish' || target === 0n)
  );
}
function source(value: unknown): boolean {
  return (
    record(value) &&
    text(value.source_id) &&
    hash(value.evidence_hash) &&
    instant(value.reviewed_at) &&
    day(value.covered_start) &&
    day(value.covered_end) &&
    value.covered_start <= value.covered_end &&
    Array.isArray(value.evidence_refs) &&
    value.evidence_refs.length > 0 &&
    value.evidence_refs.every((ref) => text(ref) && ref === ref.trim()) &&
    oneOf(value.role, ['input', 'maturity'])
  );
}
function issuance(value: unknown): boolean {
  return (
    record(value) &&
    oneOf(value.status, ['blocked', 'not_checked']) &&
    text(value.reason_code) &&
    instant(value.checked_at)
  );
}
const sameTarget = (
  a: PredictionTarget | null | undefined,
  b: PredictionTarget | null | undefined,
) =>
  a == null
    ? b == null
    : b != null && (Object.keys(a) as (keyof PredictionTarget)[]).every((key) => a[key] === b[key]);
function evaluation(value: unknown): boolean {
  return (
    record(value) &&
    text(value.id) &&
    count(value.version) &&
    Number(value.version) > 0 &&
    instant(value.evaluated_at) &&
    oneOf(value.status, ['pending', 'evaluated', 'missing', 'anomalous']) &&
    (value.actual_direction === null || direction(value.actual_direction)) &&
    (value.realized_return === null || decimal(value.realized_return)) &&
    (value.hit === null || typeof value.hit === 'boolean') &&
    nullableText(value.reason_code) &&
    nullableText(value.revises_id) &&
    nullableText(value.revision_reason) &&
    (value.status === 'evaluated'
      ? direction(value.actual_direction) &&
        decimal(value.realized_return) &&
        typeof value.hit === 'boolean'
      : value.hit === null)
  );
}
function row(value: unknown, release: Release, scope: PredictionScope, mode: string): boolean {
  return (
    record(value) &&
    text(value.id) &&
    value.release_id === release.id &&
    value.instrument_id === release.config.instrument_ids[0] &&
    value.kind === scope &&
    value.data_mode === mode &&
    ['decision_date', 'start_date', 'end_date'].every((key) => day(value[key])) &&
    [
      'start_close_at',
      'matures_at',
      'generated_at',
      'recorded_at',
      'data_as_of',
      'information_available_at',
      'valid_until',
      'action_not_before',
    ].every((key) => instant(value[key])) &&
    text(value.action_condition) &&
    direction(value.direction) &&
    weights(value) &&
    ['input_hash', 'snapshot_id', 'calendar_id', 'explanation'].every((key) => text(value[key])) &&
    hash(value.strategy_code_hash) &&
    value.strategy_code_hash === release.code_hash &&
    hash(value.config_hash) &&
    value.config_hash === release.config_hash &&
    hash(value.evaluation_code_hash) &&
    hash(value.schema_code_hash) &&
    Array.isArray(value.source_refs) &&
    value.source_refs.every(source) &&
    validUseReview(value) &&
    record(value.export_permission) &&
    typeof value.export_permission.allowed === 'boolean' &&
    (value.export_permission.allowed
      ? value.export_permission.reason_code === null && value.source_refs.length > 0
      : value.export_permission.reason_code === 'DERIVED_EXPORT_NOT_ALLOWED') &&
    value.target != null &&
    isPredictionTarget(value.target) &&
    sameTarget(value.target as PredictionTarget, release.config.prediction_target) &&
    Array.isArray(value.limitations) &&
    value.limitations.every(text) &&
    oneOf(value.status, ['pending', 'awaiting_evaluation', 'evaluated', 'missing', 'anomalous']) &&
    (value.evaluation === null || evaluation(value.evaluation)) &&
    (value.status !== 'evaluated' ||
      (record(value.evaluation) && value.evaluation.status === 'evaluated'))
  );
}
function page(value: unknown, release: Release, scope: PredictionScope, context?: string): boolean {
  if (
    !record(value) ||
    value.release_id !== release.id ||
    value.instrument_id !== release.config.instrument_ids[0] ||
    value.data_mode !==
      (release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real') ||
    value.scope !== scope ||
    !text(value.context) ||
    (context !== undefined && value.context !== context) ||
    !instant(value.as_of) ||
    !issuance(value.issuance) ||
    !isPredictionTarget(value.target) ||
    !sameTarget(value.target as PredictionTarget | null, release.config.prediction_target) ||
    ![null, 'PREDICTION_TARGET_REQUIRED', 'NO_PREDICTIONS'].includes(
      value.reason_code as string | null,
    ) ||
    !record(value.summary) ||
    !Array.isArray(value.items) ||
    !value.items.every((item) => row(item, release, scope, value.data_mode as string)) ||
    !nullableText(value.next_cursor)
  )
    return false;
  const summary = value.summary;
  return (
    [
      'total',
      'matured',
      'valid',
      'unassessable',
      'pending',
      'awaiting_evaluation',
      'missing',
      'anomalous',
      'hits',
      'decision_date_groups',
    ].every((key) => count(summary[key])) &&
    typeof summary.small_sample === 'boolean' &&
    typeof summary.overlapping_horizons === 'boolean' &&
    (summary.hit_rate === null ||
      (decimal(summary.hit_rate) &&
        Number(summary.hit_rate) >= 0 &&
        Number(summary.hit_rate) <= 1)) &&
    (summary.valid !== 0 || summary.hit_rate === null)
  );
}
function checked<T>(value: unknown, valid: boolean): T {
  if (!valid) throw new StrategyApiError(0, 'INVALID_RESPONSE');
  return value as T;
}
async function response(path: string, signal?: AbortSignal) {
  let result: Response;
  try {
    result = await apiFetch(`/api/v1/predictions${path}`, { signal });
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error;
    throw new StrategyApiError(0, 'NETWORK_ERROR');
  }
  if (!result.ok) {
    const value: unknown = await result.json().catch(() => null);
    const detail = record(value) && record(value.detail) ? value.detail : null;
    throw new StrategyApiError(
      result.status,
      text(detail?.code) ? detail.code : 'PREDICTIONS_UNAVAILABLE',
    );
  }
  return result;
}
const readJson = async (result: Response): Promise<unknown> =>
  result.json().catch(() => {
    throw new StrategyApiError(0, 'INVALID_RESPONSE');
  });
export async function getPredictionPage(
  release: Release,
  scope: PredictionScope,
  request?: { context: string; cursor: string },
  signal?: AbortSignal,
) {
  const query = new URLSearchParams({ scope, limit: '20', ...(request ?? {}) });
  const value = await readJson(
    await response(`/releases/${encodeURIComponent(release.id)}?${query}`, signal),
  );
  return checked<PredictionPage>(value, page(value, release, scope, request?.context));
}
export async function getEvaluationPage(
  predictionId: string,
  context: string,
  cursor?: string,
  signal?: AbortSignal,
) {
  const query = new URLSearchParams({ context, limit: '20', ...(cursor ? { cursor } : {}) });
  const value = await readJson(
    await response(`/${encodeURIComponent(predictionId)}/evaluations?${query}`, signal),
  );
  return checked<EvaluationPage>(
    value,
    record(value) &&
      value.prediction_id === predictionId &&
      value.context === context &&
      Array.isArray(value.items) &&
      value.items.every(evaluation) &&
      nullableText(value.next_cursor),
  );
}
export async function exportPrediction(
  release: Release,
  selected: PredictionRow,
  context: string,
  asOf: string,
  format: 'json' | 'csv',
  signal?: AbortSignal,
): Promise<Blob> {
  const abort = () => {
    if (signal?.aborted) throw new DOMException('Cancelled prediction export', 'AbortError');
  };
  abort();
  let frozen: PredictionRow;
  try {
    frozen = JSON.parse(predictionExportCanonical(selected)) as PredictionRow;
    if (
      !hash(frozen.id) ||
      !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(frozen.release_id) ||
      !text(context) ||
      context.length > 2048 ||
      !instant(asOf) ||
      !oneOf(format, ['json', 'csv']) ||
      !oneOf(frozen.kind, ['formal', 'backfill']) ||
      !oneOf(frozen.data_mode, ['fixture', 'real']) ||
      !hash(frozen.config_hash) ||
      !row(
        frozen,
        release,
        frozen.kind,
        release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
      ) ||
      (frozen.evaluation !== null &&
        (!hash(frozen.evaluation.id) ||
          (frozen.evaluation.revises_id !== null && !hash(frozen.evaluation.revises_id))))
    )
      throw new Error();
  } catch {
    throw new StrategyApiError(0, 'INVALID_RESPONSE');
  }
  if (frozen.export_permission?.allowed !== true)
    throw new StrategyApiError(403, 'DERIVED_EXPORT_NOT_ALLOWED');
  let result: Response;
  try {
    result = await apiFetch(
      `/api/v1/predictions/${encodeURIComponent(frozen.id)}/export?${new URLSearchParams({ context, format })}`,
      {
        method: 'GET',
        cache: 'no-store',
        redirect: 'error',
        headers: { Accept: format === 'json' ? 'application/json' : 'text/csv' },
        signal,
      },
    );
  } catch {
    abort();
    throw new StrategyApiError(0, 'NETWORK_ERROR');
  }
  abort();
  if (result.status !== 200) {
    const body: unknown = await result.json().catch(() => null);
    abort();
    const detail = record(body) && record(body.detail) ? body.detail : null;
    throw new StrategyApiError(
      result.status,
      text(detail?.code) ? detail.code : 'PREDICTIONS_UNAVAILABLE',
    );
  }
  try {
    const length = result.headers.get('content-length');
    const mime =
      format === 'json'
        ? /^application\/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i
        : /^text\/csv(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i;
    if (
      result.redirected ||
      !mime.test(result.headers.get('content-type') ?? '') ||
      !/(?:^|,)\s*no-store\s*(?:,|$)/i.test(result.headers.get('cache-control') ?? '') ||
      result.headers.get('x-content-type-options')?.toLowerCase() !== 'nosniff' ||
      result.headers.get('content-disposition') !==
        `attachment; filename="prediction-${frozen.id}.${format}"` ||
      (length !== null && (!/^(?:0|[1-9][0-9]*)$/.test(length) || Number(length) > 8 * 1024 * 1024))
    )
      throw new Error();
    const bytes = await result.arrayBuffer();
    abort();
    if (length !== null && Number(length) !== bytes.byteLength) throw new Error();
    validatePredictionExport(new Uint8Array(bytes), frozen, context, asOf, format);
    abort();
    return attachHostJournalRegistration(
      new Blob([bytes], { type: result.headers.get('content-type')! }),
      result.headers,
    );
  } catch {
    abort();
    throw new StrategyApiError(0, 'INVALID_RESPONSE');
  }
}
export function predictionError(error: unknown): string {
  if (error instanceof StrategyApiError) {
    if (error.code === 'DERIVED_EXPORT_NOT_ALLOWED')
      return '当前来源尚未允许衍生记录导出；没有生成下载文件。';
    if (error.code === 'RESEARCH_DISABLED')
      return '该品种仅开放行情，新的预测发行已受限；已有预测与到期评价仍可读取。';
    if (error.code === 'REAL_PREDICTION_NOT_APPROVED')
      return '真实来源尚未取得独立正式预测许可；普通日线或受限回测许可不能替代。';
    if (['SOURCE_NOT_VERIFIED', 'CALENDAR_NOT_APPROVED'].includes(error.code))
      return '预测所需的来源或日历尚未通过核验；不会以未知许可作为通过。';
    if (error.status === 403) return '此请求尚未获准；没有生成下载文件或替代记录。';
    if (error.code === 'INVALID_RESPONSE')
      return '记录身份、评价口径或快照上下文不一致，已停止展示此响应。';
    if (error.status === 410 || /CONTEXT|CURSOR/.test(error.code))
      return '此评价快照或分页位置已失效，请刷新整个记录区；不会拼接不同快照。';
  }
  return '预测记录服务暂不可用，请重试此区块；不会用样例结果或零命中率替代。';
}
