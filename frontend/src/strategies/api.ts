import { apiFetch } from '../platform/api-fetch';
import { isPredictionTarget, type PredictionTarget } from './prediction-target';

export type Algorithm = 'dual-ma' | 'price-momentum';
export type StrategyConfig = {
  name: string;
  hypothesis: string;
  algorithm_id: Algorithm;
  instrument_ids: string[];
  parameters: Record<string, number | string>;
  minimum_history: number;
  timing: {
    frequency: '1d';
    data_source_type: 'completed_daily_bars';
    required_fields: ['close'];
    calendar_rule: 'instrument_verified_calendar';
    trigger: 'after_session_close';
    completed_data_required: true;
    delay_minutes: number;
    deadline_minutes: number;
    max_data_delay_sessions: number;
  };
  risk: { max_position_weight: string; min_cash_weight: string };
  output_type: 'direction_and_target_weight';
  trade_mapping: 'bullish_long_otherwise_cash_next_open';
  prediction_target?: PredictionTarget | null;
  note: string;
};
export type ValidationIssue = { field: string; code: string; message: string };
export type Draft = {
  id: string;
  revision: number;
  status: 'draft' | 'validated';
  config: StrategyConfig;
  validation: {
    passed: boolean;
    errors: ValidationIssue[];
    warnings?: ValidationIssue[];
    checked_revision: number;
    checked_at: string;
  } | null;
  created_at: string;
  updated_at: string;
  origin_release_id: string | null;
};
export type DesiredState = 'disabled' | 'running' | 'paused' | 'stopped';
export type StrategyInstance = {
  release_id: string;
  revision: number;
  desired_state: DesiredState;
  actual_state: DesiredState | 'blocked';
  reason_code: string | null;
  reason: string;
  updated_at: string;
};
export type Release = {
  id: string;
  draft_id: string;
  draft_revision: number;
  version: number;
  strategy_version_id: string;
  config: StrategyConfig;
  code_hash: string;
  config_hash: string;
  published_at: string;
  instance: StrategyInstance;
  archived: boolean;
  lifecycle: ReleaseLifecycle;
};
export type ReleaseLifecycle = {
  release_id: string;
  revision: number;
  archived: boolean;
  updated_at: string;
};
export type StrategyTemplate = {
  id: Algorithm;
  name: string;
  description: string;
  default_config: StrategyConfig;
  code_hash: string;
  parameter_definitions: {
    name: string;
    label: string;
    type: 'integer' | 'decimal';
    min: number | string;
    max: number | string;
    default: number | string;
    unit: string;
  }[];
};

export class StrategyApiError extends Error {
  status: number;
  code: string;
  currentRevision?: number;
  constructor(status: number, code: string, currentRevision?: number) {
    super(code);
    this.status = status;
    this.code = code;
    this.currentRevision = currentRevision;
  }
}

const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === 'string' && value.length > 0;
const integer = (value: unknown) => Number.isInteger(value) && Number(value) >= 1;
const oneOf = (value: unknown, allowed: readonly string[]) =>
  typeof value === 'string' && allowed.includes(value);
function time(value: unknown): value is string {
  // Strategy service timestamps are UTC, with optional Python microsecond precision.
  if (
    typeof value !== 'string' ||
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value)
  )
    return false;
  const parsed = Date.parse(value);
  return (
    Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 19) === value.slice(0, 19)
  );
}
const decimal = (value: unknown) =>
  typeof value === 'string' && /^-?\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value));
const state = (value: unknown) => oneOf(value, ['disabled', 'running', 'paused', 'stopped']);
function config(value: unknown): boolean {
  return (
    record(value) &&
    text(value.name) &&
    text(value.hypothesis) &&
    oneOf(value.algorithm_id, ['dual-ma', 'price-momentum']) &&
    Array.isArray(value.instrument_ids) &&
    value.instrument_ids.length === 1 &&
    value.instrument_ids.every(text) &&
    record(value.parameters) &&
    Object.values(value.parameters).every(
      (item) => typeof item === 'string' || Number.isInteger(item),
    ) &&
    integer(value.minimum_history) &&
    record(value.timing) &&
    value.timing.frequency === '1d' &&
    value.timing.data_source_type === 'completed_daily_bars' &&
    value.timing.calendar_rule === 'instrument_verified_calendar' &&
    value.timing.trigger === 'after_session_close' &&
    value.timing.completed_data_required === true &&
    Array.isArray(value.timing.required_fields) &&
    value.timing.required_fields.length === 1 &&
    value.timing.required_fields[0] === 'close' &&
    integer(value.timing.delay_minutes) &&
    integer(value.timing.deadline_minutes) &&
    Number.isInteger(value.timing.max_data_delay_sessions) &&
    record(value.risk) &&
    decimal(value.risk.max_position_weight) &&
    decimal(value.risk.min_cash_weight) &&
    value.output_type === 'direction_and_target_weight' &&
    value.trade_mapping === 'bullish_long_otherwise_cash_next_open' &&
    isPredictionTarget(value.prediction_target) &&
    typeof value.note === 'string'
  );
}
function issue(value: unknown): boolean {
  return (
    record(value) && typeof value.field === 'string' && text(value.code) && text(value.message)
  );
}
function draft(value: unknown): boolean {
  return (
    record(value) &&
    text(value.id) &&
    integer(value.revision) &&
    oneOf(value.status, ['draft', 'validated']) &&
    config(value.config) &&
    time(value.created_at) &&
    time(value.updated_at) &&
    (value.origin_release_id === null || text(value.origin_release_id)) &&
    (value.validation === null ||
      (record(value.validation) &&
        typeof value.validation.passed === 'boolean' &&
        Array.isArray(value.validation.errors) &&
        value.validation.errors.every(issue) &&
        (value.validation.warnings === undefined ||
          (Array.isArray(value.validation.warnings) && value.validation.warnings.every(issue))) &&
        value.validation.checked_revision === value.revision &&
        time(value.validation.checked_at)))
  );
}
function instance(value: unknown): boolean {
  return (
    record(value) &&
    text(value.release_id) &&
    integer(value.revision) &&
    state(value.desired_state) &&
    (state(value.actual_state) || value.actual_state === 'blocked') &&
    (value.reason_code === null || text(value.reason_code)) &&
    typeof value.reason === 'string' &&
    time(value.updated_at)
  );
}
export function isStrategyRelease(value: unknown): value is Release {
  return (
    record(value) &&
    text(value.id) &&
    text(value.draft_id) &&
    integer(value.draft_revision) &&
    integer(value.version) &&
    text(value.strategy_version_id) &&
    config(value.config) &&
    text(value.code_hash) &&
    text(value.config_hash) &&
    time(value.published_at) &&
    instance(value.instance) &&
    (value.instance as StrategyInstance).release_id === value.id &&
    typeof value.archived === 'boolean' &&
    lifecycle(value.lifecycle) &&
    (value.lifecycle as ReleaseLifecycle).release_id === value.id &&
    (value.lifecycle as ReleaseLifecycle).archived === value.archived
  );
}
const release = isStrategyRelease;
function lifecycle(value: unknown): boolean {
  return (
    record(value) &&
    text(value.release_id) &&
    integer(value.revision) &&
    typeof value.archived === 'boolean' &&
    time(value.updated_at)
  );
}
function template(value: unknown): boolean {
  return (
    record(value) &&
    oneOf(value.id, ['dual-ma', 'price-momentum']) &&
    text(value.name) &&
    text(value.description) &&
    config(value.default_config) &&
    (value.default_config as StrategyConfig).algorithm_id === value.id &&
    text(value.code_hash) &&
    Array.isArray(value.parameter_definitions) &&
    value.parameter_definitions.every(
      (item) =>
        record(item) &&
        text(item.name) &&
        text(item.label) &&
        oneOf(item.type, ['integer', 'decimal']) &&
        [item.min, item.max, item.default].every((v) => typeof v === 'number' || decimal(v)) &&
        typeof item.unit === 'string',
    )
  );
}
function checked<T>(value: unknown, predicate: (value: unknown) => boolean): T {
  if (!predicate(value)) throw new StrategyApiError(0, 'INVALID_RESPONSE');
  return value as T;
}
function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`;
  if (record(value))
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`)
      .join(',')}}`;
  return JSON.stringify(value);
}
function decimalIdentity(value: string): string {
  // Compare serialized Decimal values without binary rounding. User number
  // inputs can contain exponents; the server returns fixed-point strings.
  const match = /^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(value.trim());
  if (!match || !(match[2] || match[3]) || value.length > 256) return value;
  let digits = `${match[2]}${match[3] ?? ''}`.replace(/^0+/, '');
  if (!digits) return '0';
  const exponent = Number(match[4] ?? 0);
  if (!Number.isSafeInteger(exponent) || Math.abs(exponent) > 1000) return value;
  const zeros = /0*$/.exec(digits)![0].length;
  digits = zeros ? digits.slice(0, -zeros) : digits;
  return `${match[1] === '-' ? '-' : ''}${digits}e${exponent - (match[3]?.length ?? 0) + zeros}`;
}
function savedConfigMatches(saved: StrategyConfig, submitted: StrategyConfig): boolean {
  const normalized = (value: StrategyConfig) => ({
    ...value,
    name: value.name.trim(),
    hypothesis: value.hypothesis.trim(),
    risk: {
      max_position_weight: decimalIdentity(value.risk.max_position_weight),
      min_cash_weight: decimalIdentity(value.risk.min_cash_weight),
    },
    prediction_target: value.prediction_target
      ? {
          ...value.prediction_target,
          up_threshold: decimalIdentity(value.prediction_target.up_threshold),
          down_threshold: decimalIdentity(value.prediction_target.down_threshold),
        }
      : null,
  });
  return canonicalJson(normalized(saved)) === canonicalJson(normalized(submitted));
}
async function request(path: string, init?: RequestInit): Promise<unknown> {
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/strategies${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...init?.headers },
    });
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error;
    throw new StrategyApiError(0, 'NETWORK_ERROR');
  }
  const value: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = record(value) && record(value.detail) ? value.detail : null;
    throw new StrategyApiError(
      response.status,
      String(detail?.code ?? 'REQUEST_FAILED'),
      typeof detail?.current_revision === 'number' ? detail.current_revision : undefined,
    );
  }
  return value;
}
export function strategyError(error: unknown): string {
  if (!(error instanceof StrategyApiError)) return '操作未完成，请重试；本地输入仍保留。';
  if (error.code === 'REVISION_CONFLICT')
    return `服务器草稿已更新${error.currentRevision ? `至修订 ${error.currentRevision}` : ''}。本地输入仍保留；请明确选择载入服务器版本。`;
  if (error.code === 'VALIDATION_REQUIRED') return '保存后的配置需要重新校验，才能发布。';
  if (error.code === 'IDEMPOTENCY_CONFLICT')
    return '操作标识已用于另一份配置，请载入当前服务状态后重试。';
  if (error.code === 'INVALID_RESPONSE')
    return '策略服务响应与当前页面不兼容；未使用示例配置替代。';
  if (error.status === 422) return '配置格式不符合要求，请检查名称、参数范围及输入值。';
  if (error.status === 404) return '策略接口或记录尚未就绪，请刷新后重试。';
  return '策略服务暂不可用，请确认服务和数据库已就绪；本地输入仍保留。';
}
export async function getTemplates(signal?: AbortSignal) {
  const value = await request('/templates', { signal });
  return checked<{ items: StrategyTemplate[] }>(
    value,
    (v) => record(v) && Array.isArray(v.items) && v.items.every(template),
  );
}
export async function getDrafts(signal?: AbortSignal) {
  const value = await request('/drafts', { signal });
  return checked<{ items: Draft[] }>(
    value,
    (v) => record(v) && Array.isArray(v.items) && v.items.every(draft),
  );
}
export async function getDraft(id: string, signal?: AbortSignal) {
  const value = await request(`/drafts/${encodeURIComponent(id)}`, { signal });
  return checked<Draft>(value, (v) => draft(v) && (v as Draft).id === id);
}
export async function getRelease(id: string, signal?: AbortSignal) {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id))
    throw new StrategyApiError(422, 'INVALID_RELEASE_ID');
  const value = await request(`/releases/${encodeURIComponent(id)}`, {
    method: 'GET',
    signal,
    cache: 'no-store',
  });
  return checked<Release>(value, (v) => release(v) && (v as Release).id === id);
}
export async function getReleases(id: string, signal?: AbortSignal, includeArchived = true) {
  const value = await request(
    `/releases?${new URLSearchParams({ draft_id: id, include_archived: String(includeArchived) })}`,
    { signal },
  );
  return checked<{ items: Release[] }>(
    value,
    (v) =>
      record(v) &&
      Array.isArray(v.items) &&
      v.items.every((item) => release(item) && (item as Release).draft_id === id),
  );
}
export type Command =
  | { kind: 'create'; config: StrategyConfig }
  | { kind: 'save'; id: string; revision: number; config: StrategyConfig }
  | { kind: 'validate' | 'publish'; id: string; revision: number }
  | { kind: 'copy'; id: string }
  | { kind: 'visibility'; id: string; revision: number; archived: boolean }
  | { kind: 'instance'; id: string; revision: number; desired: DesiredState };
export type CommandResult =
  | { kind: 'draft'; data: Draft }
  | { kind: 'release'; data: Release }
  | { kind: 'instance'; data: StrategyInstance }
  | { kind: 'lifecycle'; data: ReleaseLifecycle };
export async function executeCommand(command: Command, key: string): Promise<CommandResult> {
  const shared = { idempotency_key: key };
  if (command.kind === 'visibility') {
    const value = await request(`/releases/${encodeURIComponent(command.id)}/visibility`, {
      method: 'PUT',
      body: JSON.stringify({
        ...shared,
        expected_revision: command.revision,
        archived: command.archived,
      }),
    });
    return {
      kind: 'lifecycle',
      data: checked<ReleaseLifecycle>(
        value,
        (v) => lifecycle(v) && (v as ReleaseLifecycle).release_id === command.id,
      ),
    };
  }
  if (command.kind === 'instance') {
    const value = await request(`/instances/${encodeURIComponent(command.id)}`, {
      method: 'PUT',
      body: JSON.stringify({
        ...shared,
        expected_revision: command.revision,
        desired_state: command.desired,
      }),
    });
    return {
      kind: 'instance',
      data: checked<StrategyInstance>(
        value,
        (v) => instance(v) && (v as StrategyInstance).release_id === command.id,
      ),
    };
  }
  const path =
    command.kind === 'create'
      ? '/drafts'
      : command.kind === 'copy'
        ? `/releases/${encodeURIComponent(command.id)}/copy`
        : `/drafts/${encodeURIComponent(command.id)}${command.kind === 'save' ? '' : `/${command.kind}`}`;
  const body = {
    ...shared,
    ...('revision' in command ? { expected_revision: command.revision } : {}),
    ...('config' in command ? { config: command.config } : {}),
  };
  const value = await request(path, {
    method: command.kind === 'save' ? 'PATCH' : 'POST',
    body: JSON.stringify(body),
  });
  if (command.kind === 'publish')
    return {
      kind: 'release',
      data: checked<Release>(value, (v) => release(v) && (v as Release).draft_id === command.id),
    };
  return {
    kind: 'draft',
    data: checked<Draft>(
      value,
      (v) =>
        draft(v) &&
        (!('id' in command) || command.kind === 'copy' || (v as Draft).id === command.id) &&
        (command.kind !== 'save' ||
          ((v as Draft).revision === command.revision + 1 &&
            savedConfigMatches((v as Draft).config, command.config))),
    ),
  };
}
