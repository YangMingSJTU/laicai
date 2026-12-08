import { apiFetch } from '../platform/api-fetch';
import type { Release } from './api';
import type { Dataset, DatasetBasis } from './backtest-api';

export const DATASET_REVIEW = 'baostock-510300-retrospective-h1-2026/v1';
export const DATASET_REVIEW_HASH =
  'e4fa43f175852006d5121e3c39dcbd1ab0bbfc019d31c7e95c5daa4305a4b28b';
const LABEL = '沪深300ETF · 2026上半年 · 真实价格受限研究';
const INSTRUMENT = 'XSHG:510300';
const LIMIT = 64 * 1024;
const START = '2026-02-02T10:00:00Z';
const END = '2026-06-30T10:00:00Z';
const COVERAGE_START = '2026-02-01T16:00:00Z';
const COVERAGE_END = '2026-06-30T16:00:00Z';
const SOURCE_REFS = [
  'https://www.baostock.com/mainContent?file=stockKData.md',
  'https://www.sse.com.cn/lawandrules/sselawsrules2025/repeal/rules/c/10824490/files/dcbe58edb194451d93f19b1f7dd8fb4c.docx',
  'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2025-11-24/510300_20251124_ZZ6T.pdf',
  'https://www.sse.com.cn/assortment/fund/etf/question/c/c_20240118_5734755.shtml',
  'https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml',
  'https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-08-29/510300_20260829_2Q86.pdf',
  'docs/baostock-execution-review.md',
] as const;
const RULES = {
  currency: 'CNY',
  lot_size: '100',
  tick_size: '0.001',
  max_order_quantity: '1000000',
  buy_fee_rate: '0.0003',
  sell_fee_rate: '0.0003',
  minimum_fee: '5',
  buy_tax_rate: '0',
  sell_tax_rate: '0',
  slippage_bps: '5',
  money_quantum: '0.01',
  participation: '0.01',
  cash_buffer: '100',
  cutoff_minutes: 15,
} as const;
const BLOCKED = [
  'DATASET_INSTRUMENT_UNSUPPORTED',
  'FROZEN_STRATEGY_UNAVAILABLE',
  'DATASET_TIMING_MISMATCH',
  'DATASET_INTERVAL_MISMATCH',
  'IDENTITY_NOT_VERIFIED',
  'CALENDAR_NOT_APPROVED',
  'SEALED_INPUT_MISMATCH',
  'TRADING_DAY_GAP',
  'EXECUTION_DATA_NOT_APPROVED',
  'REVIEWED_SOURCE_MISMATCH',
] as const;
export type PreparationReason = (typeof BLOCKED)[number] | 'SEALED_INPUT_REQUIRED';
export type DatasetCandidate = {
  snapshot_id: string;
  warmup_start: '2026-01-05';
  label: string;
  data_mode: 'real';
  currency: 'CNY';
  start_at: string;
  end_at: string;
  availability_policy: 'assume_after_close';
  decision_delay_minutes: 180;
  rules: Dataset['rules'];
  corporate_action_coverage: Dataset['corporate_action_coverage'];
  basis: DatasetBasis;
  derived_export_allowed: false;
};
export type DatasetPreparation = {
  contract: 'backtest-dataset-preparation/v1';
  release_id: string;
  instrument_id: string;
  checked_at: string;
  state: 'no_input' | 'blocked' | 'ready' | 'registered';
  reason_code: PreparationReason | null;
  review_id: typeof DATASET_REVIEW;
  review_hash: string;
  view_context_id: string | null;
  dataset_id: string | null;
  candidate: DatasetCandidate | null;
};
export type PreparedDataset = Dataset & { created_at: string; basis: DatasetBasis };
export type DatasetRegistration = {
  contract: 'backtest-dataset-registration/v1';
  release_id: string;
  view_context_id: string;
  dataset: PreparedDataset;
};
export type DatasetRegistrationBody = {
  release_id: string;
  view_context_id: string;
  review_hash: string;
  expected_dataset_id: string;
};
export type DatasetPreparationOwner = Pick<Release, 'id' | 'config_hash' | 'code_hash'> & {
  config: { instrument_ids: string[]; timing: { delay_minutes: number } };
};
export class DatasetPreparationApiError extends Error {
  constructor(
    readonly code: string,
    readonly status = 0,
    readonly outcome: 'rejected' | 'unknown' = 'rejected',
  ) {
    super('DATASET_PREPARATION_' + code);
    this.name = 'DatasetPreparationApiError';
  }
}
type ObjectValue = Record<string, unknown>;
const hash = (v: unknown): v is string =>
  typeof v === 'string' && v.length === 64 && /^[0-9a-f]{64}$/.test(v);
const uuid = (v: unknown): v is string =>
  typeof v === 'string' &&
  v.length === 36 &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(v);
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
function closed(v: unknown, keys: readonly string[]): v is ObjectValue {
  if (
    v === null ||
    typeof v !== 'object' ||
    Array.isArray(v) ||
    ![Object.prototype, null].includes(Object.getPrototypeOf(v)) ||
    Object.getOwnPropertySymbols(v).length
  )
    return false;
  const descriptors = Object.getOwnPropertyDescriptors(v);
  return (
    Object.keys(descriptors).length === keys.length &&
    keys.every(
      (key) =>
        Object.hasOwn(descriptors, key) &&
        descriptors[key].enumerable &&
        Object.hasOwn(descriptors[key], 'value'),
    )
  );
}
function invalid(): never {
  throw new DatasetPreparationApiError('INVALID_RESPONSE', 502);
}
export function preparationMicros(v: unknown): bigint {
  if (
    typeof v !== 'string' ||
    /[\r\n]/.test(v) ||
    !/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)$/.test(v)
  )
    return invalid();
  const ms = Date.parse(v);
  if (
    !Number.isFinite(ms) ||
    Number(v.slice(0, 4)) < 1 ||
    new Date(ms).toISOString().slice(0, 19) !== v.slice(0, 19)
  )
    return invalid();
  const fraction = v.replace(/(?:Z|\+00:00)$/, '').split('.')[1] ?? '';
  return BigInt(Date.parse(v.slice(0, 19) + 'Z')) * 1000n + BigInt(fraction.padEnd(6, '0'));
}
function contextSnapshot(v: unknown): string | null {
  if (typeof v !== 'string') return null;
  const match = /^v1:([0-9a-f]{64}):(none|[0-9a-f]{64}):([1-9][0-9]{0,18})$/.exec(v);
  return match && match[0] === v && BigInt(match[3]) <= 9223372036854775807n ? match[1] : null;
}
function sourceRef(v: unknown): v is string {
  if (typeof v !== 'string' || v.length > 2048 || /\s|\\/.test(v)) return false;
  if (v.startsWith('docs/'))
    return v
      .split('#')[0]
      .split('/')
      .every((p) => p !== '' && p !== '.' && p !== '..');
  try {
    const url = new URL(v);
    return url.protocol === 'https:' && !!url.hostname && !url.username && !url.password;
  } catch {
    return false;
  }
}
function basis(v: unknown, upper: bigint): v is DatasetBasis {
  if (
    !closed(v, [
      'label',
      'price_basis',
      'bar_count',
      'captured_from',
      'captured_through',
      'unknown_publication_count',
      'source_refs',
      'execution_model',
    ]) ||
    v.label !== LABEL ||
    v.price_basis !== 'unadjusted' ||
    v.execution_model !== 'daily_open_proxy' ||
    !count(v.bar_count) ||
    v.bar_count < 1 ||
    v.bar_count > 5000 ||
    v.unknown_publication_count !== v.bar_count ||
    !Array.isArray(v.source_refs) ||
    v.source_refs.length < 1 ||
    v.source_refs.length > 16 ||
    Object.keys(v.source_refs).length !== v.source_refs.length ||
    !v.source_refs.every(sourceRef) ||
    new Set(v.source_refs).size !== v.source_refs.length ||
    JSON.stringify(v.source_refs) !== JSON.stringify(SOURCE_REFS)
  )
    return false;
  return (
    preparationMicros(v.captured_from) <= preparationMicros(v.captured_through) &&
    preparationMicros(v.captured_through) <= upper
  );
}
function rules(v: unknown): boolean {
  return (
    closed(v, Object.keys(RULES)) &&
    Object.entries(RULES).every(([key, expected]) => v[key] === expected)
  );
}
function coverage(v: unknown): boolean {
  return (
    closed(v, ['complete', 'starts_at', 'ends_at', 'evidence_hash']) &&
    v.complete === true &&
    v.evidence_hash === DATASET_REVIEW_HASH &&
    preparationMicros(v.starts_at) === preparationMicros(COVERAGE_START) &&
    preparationMicros(v.ends_at) === preparationMicros(COVERAGE_END)
  );
}
function candidate(v: unknown, checked: bigint): v is DatasetCandidate {
  return (
    closed(v, [
      'snapshot_id',
      'warmup_start',
      'label',
      'data_mode',
      'currency',
      'start_at',
      'end_at',
      'availability_policy',
      'decision_delay_minutes',
      'rules',
      'corporate_action_coverage',
      'basis',
      'derived_export_allowed',
    ]) &&
    hash(v.snapshot_id) &&
    v.warmup_start === '2026-01-05' &&
    v.label === LABEL &&
    v.data_mode === 'real' &&
    v.currency === 'CNY' &&
    v.availability_policy === 'assume_after_close' &&
    v.decision_delay_minutes === 180 &&
    v.derived_export_allowed === false &&
    preparationMicros(v.start_at) === preparationMicros(START) &&
    preparationMicros(v.end_at) === preparationMicros(END) &&
    rules(v.rules) &&
    coverage(v.corporate_action_coverage) &&
    basis(v.basis, checked)
  );
}
function owner(release: DatasetPreparationOwner) {
  try {
    if (
      !uuid(release.id) ||
      !hash(release.config_hash) ||
      !hash(release.code_hash) ||
      !Array.isArray(release.config.instrument_ids) ||
      release.config.instrument_ids.length !== 1 ||
      typeof release.config.instrument_ids[0] !== 'string' ||
      !/^[A-Z][A-Z0-9_]{0,15}:[A-Za-z0-9._-]{1,47}$/.test(release.config.instrument_ids[0]) ||
      !Number.isSafeInteger(release.config.timing.delay_minutes)
    )
      throw new Error();
    return {
      id: release.id,
      instrument: release.config.instrument_ids[0],
      delay: release.config.timing.delay_minutes,
    };
  } catch {
    throw new DatasetPreparationApiError('INVALID_OPTIONS');
  }
}
export function copyDatasetPreparationOwner(
  release: DatasetPreparationOwner,
): DatasetPreparationOwner {
  owner(release);
  return {
    id: release.id,
    config_hash: release.config_hash,
    code_hash: release.code_hash,
    config: {
      instrument_ids: [...release.config.instrument_ids],
      timing: { delay_minutes: release.config.timing.delay_minutes },
    },
  };
}
export function parseDatasetPreparation(
  value: unknown,
  release: DatasetPreparationOwner,
): DatasetPreparation {
  const expected = owner(release);
  try {
    if (
      !closed(value, [
        'contract',
        'release_id',
        'instrument_id',
        'checked_at',
        'state',
        'reason_code',
        'review_id',
        'review_hash',
        'view_context_id',
        'dataset_id',
        'candidate',
      ]) ||
      value.contract !== 'backtest-dataset-preparation/v1' ||
      value.release_id !== expected.id ||
      value.instrument_id !== expected.instrument ||
      value.review_id !== DATASET_REVIEW ||
      value.review_hash !== DATASET_REVIEW_HASH
    )
      return invalid();
    const checked = preparationMicros(value.checked_at);
    const empty = value.candidate === null && value.dataset_id === null;
    const validContext =
      value.view_context_id === null || contextSnapshot(value.view_context_id) !== null;
    if (!validContext) return invalid();
    if (value.state === 'no_input') {
      if (
        !empty ||
        value.view_context_id !== null ||
        value.reason_code !== 'SEALED_INPUT_REQUIRED' ||
        expected.instrument !== INSTRUMENT
      )
        return invalid();
    } else if (value.state === 'blocked') {
      if (
        typeof value.reason_code !== 'string' ||
        !(BLOCKED as readonly string[]).includes(value.reason_code)
      )
        return invalid();
      if (!empty) {
        if (
          expected.instrument !== INSTRUMENT ||
          !candidate(value.candidate, checked) ||
          !hash(value.dataset_id) ||
          contextSnapshot(value.view_context_id) !== value.candidate.snapshot_id ||
          ![
            'FROZEN_STRATEGY_UNAVAILABLE',
            'DATASET_TIMING_MISMATCH',
            'DATASET_INTERVAL_MISMATCH',
          ].includes(value.reason_code)
        )
          return invalid();
      }
    } else if (value.state === 'ready' || value.state === 'registered') {
      if (
        value.reason_code !== null ||
        expected.instrument !== INSTRUMENT ||
        expected.delay !== 180 ||
        !candidate(value.candidate, checked) ||
        !hash(value.dataset_id) ||
        contextSnapshot(value.view_context_id) !== value.candidate.snapshot_id
      )
        return invalid();
    } else return invalid();
    return structuredClone(value) as unknown as DatasetPreparation;
  } catch (error) {
    if (error instanceof DatasetPreparationApiError) throw error;
    return invalid();
  }
}
export function registrationBody(
  release: DatasetPreparationOwner,
  preview: DatasetPreparation,
): DatasetRegistrationBody {
  const checked = parseDatasetPreparation(preview, release);
  if (
    !['ready', 'registered'].includes(checked.state) ||
    !checked.view_context_id ||
    !checked.dataset_id
  )
    throw new DatasetPreparationApiError('INVALID_OPTIONS');
  return {
    release_id: release.id,
    view_context_id: checked.view_context_id,
    review_hash: checked.review_hash,
    expected_dataset_id: checked.dataset_id,
  };
}
function sameBasis(left: DatasetBasis, right: DatasetBasis): boolean {
  return (
    left.label === right.label &&
    left.price_basis === right.price_basis &&
    left.bar_count === right.bar_count &&
    left.unknown_publication_count === right.unknown_publication_count &&
    left.execution_model === right.execution_model &&
    preparationMicros(left.captured_from) === preparationMicros(right.captured_from) &&
    preparationMicros(left.captured_through) === preparationMicros(right.captured_through) &&
    JSON.stringify(left.source_refs) === JSON.stringify(right.source_refs)
  );
}
export function parseDatasetRegistration(
  value: unknown,
  release: DatasetPreparationOwner,
  preview: DatasetPreparation,
): DatasetRegistration {
  const request = registrationBody(release, preview);
  const selected = preview.candidate!;
  try {
    if (
      !closed(value, ['contract', 'release_id', 'view_context_id', 'dataset']) ||
      value.contract !== 'backtest-dataset-registration/v1' ||
      value.release_id !== request.release_id ||
      value.view_context_id !== request.view_context_id ||
      !closed(value.dataset, [
        'id',
        'label',
        'instrument_id',
        'data_mode',
        'currency',
        'start_at',
        'end_at',
        'availability_policy',
        'decision_delay_minutes',
        'rules',
        'corporate_action_coverage',
        'derived_export_allowed',
        'created_at',
        'basis',
      ])
    )
      return invalid();
    const d = value.dataset;
    if (
      d.id !== request.expected_dataset_id ||
      d.label !== selected.label ||
      d.instrument_id !== release.config.instrument_ids[0] ||
      d.data_mode !== 'real' ||
      d.currency !== 'CNY' ||
      d.availability_policy !== selected.availability_policy ||
      d.decision_delay_minutes !== selected.decision_delay_minutes ||
      d.derived_export_allowed !== false ||
      preparationMicros(d.start_at) !== preparationMicros(selected.start_at) ||
      preparationMicros(d.end_at) !== preparationMicros(selected.end_at) ||
      !rules(d.rules) ||
      !coverage(d.corporate_action_coverage) ||
      !basis(d.basis, preparationMicros(d.created_at)) ||
      !sameBasis(d.basis, selected.basis)
    )
      return invalid();
    return structuredClone(value) as unknown as DatasetRegistration;
  } catch (error) {
    if (error instanceof DatasetPreparationApiError) throw error;
    return invalid();
  }
}
function parseJson(text: string): unknown {
  const value: unknown = JSON.parse(text);
  const stack: { object: boolean; keys: Set<string>; key: boolean }[] = [];
  for (let i = 0; i < text.length; i++) {
    const token = text[i];
    if (token === '"') {
      const start = i++;
      for (; i < text.length; i++) {
        if (text[i] === '\\') i++;
        else if (text[i] === '"') break;
      }
      const current = stack.at(-1);
      if (current?.object && current.key) {
        const key = JSON.parse(text.slice(start, i + 1)) as string;
        if (current.keys.has(key)) return invalid();
        current.keys.add(key);
        current.key = false;
      }
    } else if (token === '{' || token === '[')
      stack.push({ object: token === '{', keys: new Set(), key: token === '{' });
    else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)?.object) stack.at(-1)!.key = true;
    else if (/[0-9-]/.test(token)) {
      const number = /^[0-9eE+.-]+/.exec(text.slice(i))![0];
      if (!/^(?:0|[1-9][0-9]*)$/.test(number) || !Number.isSafeInteger(Number(number)))
        return invalid();
      i += number.length - 1;
    }
  }
  return value;
}
async function body(response: Response, signal?: AbortSignal) {
  const checkAbort = () => {
    if (signal?.aborted) throw new DOMException('Cancelled dataset preview', 'AbortError');
  };
  checkAbort();
  const length = response.headers.get('Content-Length');
  if (length !== null && (!/^(?:0|[1-9][0-9]*)$/.test(length) || Number(length) > LIMIT))
    return invalid();
  if (
    response.redirected ||
    response.headers.get('Cache-Control') !== 'no-store' ||
    response.headers.get('X-Content-Type-Options') !== 'nosniff' ||
    !/^application\/json(?:;\s*charset=utf-8)?$/i.test(response.headers.get('Content-Type') ?? '')
  )
    return invalid();
  const reader = response.body?.getReader();
  if (!reader) return invalid();
  let size = 0;
  const chunks: Uint8Array[] = [];
  try {
    while (true) {
      const result = await reader.read();
      checkAbort();
      if (result.done) break;
      size += result.value.byteLength;
      if (size > LIMIT) {
        void reader.cancel().catch(() => {});
        return invalid();
      }
      chunks.push(result.value);
    }
  } finally {
    reader.releaseLock();
  }
  if (length !== null && size !== Number(length)) return invalid();
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  return parseJson(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
}
const HTTP_CODES: Record<string, number> = {
  DATASET_PREPARATION_INVALID_QUERY: 422,
  RELEASE_NOT_FOUND: 404,
  RESEARCH_DISABLED: 403,
  DATASET_PREPARATION_METHOD_NOT_ALLOWED: 405,
  DATASET_PREPARATION_CHANGED: 409,
  DATASET_REVIEW_MISMATCH: 422,
  DATASET_PREPARATION_STORAGE_INVALID: 503,
  DATASET_REGISTRATION_UNCONFIRMED: 503,
  DATASET_INSTRUMENT_UNSUPPORTED: 422,
  FROZEN_STRATEGY_UNAVAILABLE: 409,
  DATASET_TIMING_MISMATCH: 422,
  DATASET_INTERVAL_MISMATCH: 422,
  IDENTITY_NOT_VERIFIED: 422,
  CALENDAR_NOT_APPROVED: 403,
  SEALED_INPUT_MISMATCH: 422,
  SEALED_INPUT_REQUIRED: 422,
  TRADING_DAY_GAP: 422,
  EXECUTION_DATA_NOT_APPROVED: 403,
  REVIEWED_SOURCE_MISMATCH: 422,
  BACKTEST_STORAGE_UNAVAILABLE: 503,
};
async function request(
  path: string,
  post: boolean,
  payload?: DatasetRegistrationBody,
  signal?: AbortSignal,
) {
  try {
    const response = await apiFetch('/api/v1/backtests/' + path, {
      method: post ? 'POST' : 'GET',
      cache: 'no-store',
      credentials: 'same-origin',
      redirect: 'error',
      headers: {
        Accept: 'application/json',
        ...(post ? { 'Content-Type': 'application/json' } : {}),
      },
      ...(post ? { body: JSON.stringify(payload) } : { signal }),
    });
    if (
      response.url &&
      new URL(response.url).href !== new URL('/api/v1/backtests/' + path, window.location.href).href
    )
      return invalid();
    let value: unknown;
    try {
      value = await body(response, signal);
    } catch (error) {
      if (!post && signal?.aborted) throw error;
      return invalid();
    }
    if (response.status !== 200) {
      if (
        !closed(value, ['detail']) ||
        !closed(value.detail, ['code', 'message']) ||
        typeof value.detail.code !== 'string' ||
        typeof value.detail.message !== 'string' ||
        HTTP_CODES[value.detail.code] !== response.status
      )
        return invalid();
      throw new DatasetPreparationApiError(
        value.detail.code,
        response.status,
        post && response.status >= 500 ? 'unknown' : 'rejected',
      );
    }
    return value;
  } catch (error) {
    if (!post && (signal?.aborted || (error instanceof Error && error.name === 'AbortError')))
      throw error;
    if (error instanceof DatasetPreparationApiError)
      throw new DatasetPreparationApiError(
        error.code,
        error.status,
        post && error.code === 'INVALID_RESPONSE' ? 'unknown' : error.outcome,
      );
    throw new DatasetPreparationApiError(
      post ? 'REGISTRATION_UNCONFIRMED' : 'UNAVAILABLE',
      0,
      post ? 'unknown' : 'rejected',
    );
  }
}
export async function getDatasetPreparation(
  release: DatasetPreparationOwner,
  signal?: AbortSignal,
) {
  const frozen = copyDatasetPreparationOwner(release);
  const value = await request(
    'dataset-preparation?' + new URLSearchParams({ release_id: frozen.id }),
    false,
    undefined,
    signal,
  );
  if (signal?.aborted) throw new DOMException('Cancelled dataset preview', 'AbortError');
  return parseDatasetPreparation(value, frozen);
}
export async function registerPreparedDataset(
  release: DatasetPreparationOwner,
  preview: DatasetPreparation,
) {
  const frozen = copyDatasetPreparationOwner(release),
    frozenPreview = structuredClone(preview);
  const payload = registrationBody(frozen, frozenPreview);
  const value = await request('datasets/reviewed-registration', true, payload);
  try {
    return parseDatasetRegistration(value, frozen, frozenPreview);
  } catch {
    throw new DatasetPreparationApiError('INVALID_RESPONSE', 502, 'unknown');
  }
}
export function datasetPreparationError(error: unknown): string {
  const code = error instanceof DatasetPreparationApiError ? error.code : '';
  if (code === 'RESEARCH_DISABLED')
    return '该品种已停用新研究，不能登记数据集；既有报告仍按原权限读取。';
  if (code === 'DATASET_PREPARATION_CHANGED')
    return '原封存输入已不匹配，请保留本次提交目标并核对结果。';
  if (code === 'RELEASE_NOT_FOUND') return '原发布版本暂不可读取，不会改用其他版本。';
  if (error instanceof DatasetPreparationApiError && error.outcome === 'unknown')
    return '本次登记结果尚未确认。保留原发布和封存上下文，可明确重试同一请求；不会自动创建回测。';
  return '当前无法完成数据准备，请核对本次条件后重试；不会使用示例行情或扩大审核范围。';
}
