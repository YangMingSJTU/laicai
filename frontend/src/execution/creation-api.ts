import { apiFetch } from '../platform/api-fetch';
import { validStrategyInstrument } from '../strategies/strategy-links';
import type { Release } from '../strategies/api';
import type { AccountScope, FirstDecision, FrozenStrategyRelease } from './accounts-api';

export const EXECUTION_PROFILE = 'daily-next-open-eod/v1';
const LIMIT = 64 * 1024;
export type CreationRequest = {
  scope: AccountScope;
  release_id: string;
  name: string;
  initial_cash: string;
  execution_profile_id: typeof EXECUTION_PROFILE;
};
export type ExecutionRules = Record<
  | 'currency'
  | 'lot_size'
  | 'tick_size'
  | 'buy_fee_rate'
  | 'sell_fee_rate'
  | 'minimum_fee'
  | 'buy_tax_rate'
  | 'sell_tax_rate'
  | 'slippage_bps'
  | 'money_quantum'
  | 'participation'
  | 'cash_buffer',
  string
> & { max_order_quantity: string | null; cutoff_minutes: number };
export type CreationCheck = {
  contract: 'simulation-creation-check/v1';
  request: CreationRequest;
  release: FrozenStrategyRelease;
  instrument: {
    id: string;
    venue: string;
    currency: string;
    timezone: string;
    data_mode: AccountScope;
  };
  checked_at: string;
  status: 'ready' | 'blocked';
  creation_allowed: boolean;
  check_id: string | null;
  valid_until: string | null;
  execution: null | {
    id: typeof EXECUTION_PROFILE;
    matching: 'next_open_eod';
    rules: ExecutionRules;
    benchmark: 'independent_buy_and_hold';
    first_decision: FirstDecision;
  };
  reasons: { category: string; code: string }[];
  limitations: string[];
};
export type CreatedExperiment = {
  contract: 'simulation-created/v1';
  id: string;
  benchmark_account_id: string;
  pair_id: string;
  release_id: string;
  instrument_id: string;
  data_mode: AccountScope;
  name: string;
  currency: string;
  initial_cash: string;
  created_at: string;
  state: 'created';
  revision: 0;
  binding_hash: string;
};
export type CreationCommand = CreationRequest & {
  check_id: string;
  idempotency_key: string;
  confirmed: true;
};
export type CreationCommandResult = {
  contract: 'simulation-creation-command/v1';
  idempotency_key: string;
  scope: AccountScope;
  release_id: string;
} & (
  | { status: 'not_found'; request: null; result: null }
  | { status: 'created'; request: CreationRequest; result: CreatedExperiment }
);
export class CreationApiError extends Error {
  constructor(
    readonly code: string,
    readonly status = 0,
    readonly outcome: 'rejected' | 'unknown' = 'rejected',
  ) {
    super('SIMULATION_CREATION_' + code);
    this.name = 'CreationApiError';
  }
}
type ObjectValue = Record<string, unknown>;
const invalid = (): never => {
  throw new CreationApiError('INVALID_RESPONSE');
};
const closed = (v: unknown, keys: readonly string[]): v is ObjectValue =>
  typeof v === 'object' &&
  v !== null &&
  !Array.isArray(v) &&
  Object.keys(v).length === keys.length &&
  keys.every((k) => Object.hasOwn(v, k));
const uuid = (v: unknown): v is string =>
  typeof v === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(v);
const hash = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const visible = (v: string) =>
  [...v].every((c) => c.codePointAt(0)! >= 32 && c.codePointAt(0)! !== 127);
const text = (v: unknown): v is string =>
  typeof v === 'string' && v.length > 0 && v.length <= 1024 && visible(v);
const decimal = (v: unknown): v is string =>
  typeof v === 'string' && /^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/.test(v);
const positive = (v: unknown): v is string => decimal(v) && !/^0(?:\.0+)?$/.test(v);
const REQUEST = ['scope', 'release_id', 'name', 'initial_cash', 'execution_profile_id'] as const;
export function exactCashEqual(a: string, b: string): boolean {
  if (!decimal(a) || !decimal(b)) return false;
  const normalize = (v: string) => (v.includes('.') ? v.replace(/0+$/, '').replace(/\.$/, '') : v);
  return normalize(a) === normalize(b);
}
export function validCreationRequest(value: unknown): value is CreationRequest {
  if (
    !closed(value, REQUEST) ||
    (value.scope !== 'real' && value.scope !== 'fixture') ||
    !uuid(value.release_id) ||
    typeof value.name !== 'string' ||
    [...value.name].length < 1 ||
    [...value.name].length > 80 ||
    value.name.trim() !== value.name ||
    !visible(value.name) ||
    typeof value.initial_cash !== 'string' ||
    !/^(?:0|[1-9][0-9]{0,18})(?:\.[0-9]{1,12})?$/.test(value.initial_cash) ||
    !positive(value.initial_cash) ||
    value.execution_profile_id !== EXECUTION_PROFILE
  )
    return false;
  const [whole, fraction = ''] = value.initial_cash.split('.');
  return BigInt(whole + fraction) <= 10n ** BigInt(18 + fraction.length);
}
const sameRequest = (value: unknown, expected: CreationRequest): value is CreationRequest =>
  validCreationRequest(value) && REQUEST.every((k) => value[k] === expected[k]);
export function creationMicros(value: unknown): bigint {
  if (
    typeof value !== 'string' ||
    !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) ||
    value.startsWith('0000') ||
    !Number.isFinite(Date.parse(value)) ||
    new Date(value).toISOString().slice(0, 19) !== value.slice(0, 19)
  )
    return invalid();
  return (
    BigInt(Date.parse(value.slice(0, 19) + 'Z')) * 1000n +
    BigInt((/\.(\d+)/.exec(value)?.[1] ?? '').padEnd(6, '0'))
  );
}
function executionRules(value: unknown, currency: string): value is ExecutionRules {
  const decimals = [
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
  ];
  if (
    !closed(value, ['currency', ...decimals, 'max_order_quantity', 'cutoff_minutes']) ||
    value.currency !== currency ||
    !decimals.every((k) => decimal(value[k])) ||
    !['lot_size', 'tick_size', 'money_quantum'].every((k) => positive(value[k])) ||
    typeof value.cutoff_minutes !== 'number' ||
    !Number.isSafeInteger(value.cutoff_minutes) ||
    value.cutoff_minutes <= 0
  )
    return false;
  if (value.max_order_quantity === null) return true;
  if (!positive(value.max_order_quantity)) return false;
  const [qw, qf = ''] = (value.max_order_quantity as string).split('.');
  const [lw, lf = ''] = (value.lot_size as string).split('.');
  const scale = Math.max(qf.length, lf.length);
  return BigInt(qw + qf.padEnd(scale, '0')) % BigInt(lw + lf.padEnd(scale, '0')) === 0n;
}
export function parseCreationCheck(
  value: unknown,
  request: CreationRequest,
  release: Release,
): CreationCheck {
  if (
    !validCreationRequest(request) ||
    !closed(value, [
      'contract',
      'request',
      'release',
      'instrument',
      'checked_at',
      'status',
      'creation_allowed',
      'check_id',
      'valid_until',
      'execution',
      'reasons',
      'limitations',
    ]) ||
    value.contract !== 'simulation-creation-check/v1' ||
    !sameRequest(value.request, request) ||
    release.id !== request.release_id ||
    release.archived ||
    release.config.instrument_ids.length !== 1 ||
    !closed(value.release, [
      'id',
      'version',
      'algorithm_id',
      'published_at',
      'config_hash',
      'code_hash',
    ]) ||
    value.release.id !== release.id ||
    value.release.version !== release.version ||
    value.release.algorithm_id !== release.config.algorithm_id ||
    value.release.config_hash !== release.config_hash ||
    value.release.code_hash !== release.code_hash ||
    creationMicros(value.release.published_at) !== creationMicros(release.published_at) ||
    !closed(value.instrument, ['id', 'venue', 'currency', 'timezone', 'data_mode']) ||
    value.instrument.id !== release.config.instrument_ids[0] ||
    typeof value.instrument.id !== 'string' ||
    !validStrategyInstrument(value.instrument.id) ||
    value.instrument.id.startsWith('TEST:') !== (request.scope === 'fixture') ||
    value.instrument.data_mode !== request.scope ||
    !['venue', 'currency', 'timezone'].every((k) => text((value.instrument as ObjectValue)[k])) ||
    !Array.isArray(value.reasons) ||
    !value.reasons.every(
      (r) =>
        closed(r, ['category', 'code']) &&
        text(r.category) &&
        typeof r.code === 'string' &&
        /^[A-Z][A-Z0-9_]{0,95}$/.test(r.code),
    ) ||
    !Array.isArray(value.limitations) ||
    !value.limitations.every(text)
  )
    return invalid();
  const checked = creationMicros(value.checked_at);
  if (checked < creationMicros(release.published_at)) return invalid();
  if (value.status === 'blocked') {
    if (
      value.creation_allowed !== false ||
      value.check_id !== null ||
      value.valid_until !== null ||
      value.execution !== null ||
      !value.reasons.length
    )
      return invalid();
  } else if (value.status === 'ready') {
    const e = value.execution;
    if (
      value.creation_allowed !== true ||
      !hash(value.check_id) ||
      creationMicros(value.valid_until) <= checked ||
      value.reasons.length ||
      !closed(e, ['id', 'matching', 'rules', 'benchmark', 'first_decision']) ||
      e.id !== EXECUTION_PROFILE ||
      e.matching !== 'next_open_eod' ||
      e.benchmark !== 'independent_buy_and_hold' ||
      !executionRules(e.rules, value.instrument.currency as string) ||
      !closed(e.first_decision, [
        'closes_at',
        'window_start',
        'window_end',
        'opens_at',
        'execution_closes_at',
      ])
    )
      return invalid();
    const f = e.first_decision;
    if (
      !(
        checked < creationMicros(f.closes_at) &&
        creationMicros(f.closes_at) <= creationMicros(f.window_start) &&
        creationMicros(f.window_start) < creationMicros(f.window_end) &&
        creationMicros(f.window_end) < creationMicros(f.opens_at) &&
        creationMicros(f.opens_at) < creationMicros(f.execution_closes_at) &&
        creationMicros(value.valid_until) <= creationMicros(f.closes_at)
      )
    )
      return invalid();
  } else return invalid();
  return structuredClone(value) as unknown as CreationCheck;
}
export function parseCreatedExperiment(
  value: unknown,
  request: CreationRequest,
  check: CreationCheck,
): CreatedExperiment {
  if (
    !closed(value, [
      'contract',
      'id',
      'benchmark_account_id',
      'pair_id',
      'release_id',
      'instrument_id',
      'data_mode',
      'name',
      'currency',
      'initial_cash',
      'created_at',
      'state',
      'revision',
      'binding_hash',
    ]) ||
    value.contract !== 'simulation-created/v1' ||
    !uuid(value.id) ||
    !uuid(value.benchmark_account_id) ||
    value.id === value.benchmark_account_id ||
    !hash(value.pair_id) ||
    !hash(value.binding_hash) ||
    value.release_id !== request.release_id ||
    value.instrument_id !== check.instrument.id ||
    value.data_mode !== request.scope ||
    value.name !== request.name ||
    value.currency !== check.instrument.currency ||
    !positive(value.initial_cash) ||
    !exactCashEqual(value.initial_cash, request.initial_cash) ||
    value.state !== 'created' ||
    value.revision !== 0 ||
    creationMicros(value.created_at) < creationMicros(check.checked_at)
  )
    return invalid();
  return structuredClone(value) as CreatedExperiment;
}
export function parseCreationCommand(
  value: unknown,
  command: CreationCommand,
  check: CreationCheck,
): CreationCommandResult {
  if (
    !closed(value, [
      'contract',
      'idempotency_key',
      'scope',
      'release_id',
      'status',
      'request',
      'result',
    ]) ||
    value.contract !== 'simulation-creation-command/v1' ||
    value.idempotency_key !== command.idempotency_key ||
    value.scope !== command.scope ||
    value.release_id !== command.release_id
  )
    return invalid();
  if (value.status === 'not_found') {
    if (value.request !== null || value.result !== null) return invalid();
  } else if (value.status === 'created') {
    const request = Object.fromEntries(REQUEST.map((k) => [k, command[k]])) as CreationRequest;
    if (!sameRequest(value.request, request)) return invalid();
    parseCreatedExperiment(value.result, request, check);
  } else return invalid();
  return structuredClone(value) as CreationCommandResult;
}

function strictJson(raw: string): unknown {
  const value: unknown = JSON.parse(raw);
  const stack: { object: boolean; keys: Set<string>; key: boolean }[] = [];
  for (let i = 0; i < raw.length; i++) {
    const token = raw[i];
    if (token === '"') {
      const start = i++;
      for (; i < raw.length; i++) {
        if (raw[i] === '\\') i++;
        else if (raw[i] === '"') break;
      }
      const current = stack.at(-1);
      if (current?.object && current.key) {
        const key = JSON.parse(raw.slice(start, i + 1)) as string;
        if (current.keys.has(key)) return invalid();
        current.keys.add(key);
        current.key = false;
      }
    } else if (token === '{' || token === '[')
      stack.push({ object: token === '{', keys: new Set(), key: token === '{' });
    else if (token === '}' || token === ']') stack.pop();
    else if (token === ',' && stack.at(-1)?.object) stack.at(-1)!.key = true;
    else if (/[0-9-]/.test(token)) {
      const number = /^[0-9eE+.-]+/.exec(raw.slice(i))![0];
      if (!/^(?:0|[1-9][0-9]*)$/.test(number) || !Number.isSafeInteger(Number(number)))
        return invalid();
      i += number.length - 1;
    }
  }
  return value;
}
async function jsonBody(response: Response): Promise<unknown> {
  const length = response.headers.get('Content-Length');
  if (
    response.redirected ||
    response.headers.get('Cache-Control') !== 'no-store' ||
    response.headers.get('X-Content-Type-Options') !== 'nosniff' ||
    !/^application\/json(?:;\s*charset=utf-8)?$/i.test(
      response.headers.get('Content-Type') ?? '',
    ) ||
    (length !== null && (!/^(?:0|[1-9][0-9]*)$/.test(length) || Number(length) > LIMIT))
  )
    return invalid();
  // The bounded clone limits wire size; original.text() retains apiFetch's
  // session lease checks before and after body completion, including logout.
  const reader = response.clone().body?.getReader();
  if (!reader) return invalid();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const item = await reader.read();
      if (item.done) break;
      size += item.value.byteLength;
      if (size > LIMIT) {
        void reader.cancel().catch(() => {});
        return invalid();
      }
      chunks.push(item.value);
    }
  } finally {
    reader.releaseLock();
  }
  if (length !== null && size !== Number(length)) return invalid();
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const c of chunks) {
    bytes.set(c, offset);
    offset += c.length;
  }
  const decoded = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
  if ((await response.text()) !== decoded) return invalid();
  return strictJson(decoded);
}
async function request(
  path: string,
  init: RequestInit,
  write = false,
  expectedStatus = 200,
): Promise<unknown> {
  let status = 0;
  try {
    const response = await apiFetch('/api/v1/simulations' + path, { cache: 'no-store', ...init });
    status = response.status;
    const value = await jsonBody(response);
    if (!response.ok)
      throw new CreationApiError(
        'REQUEST_REJECTED',
        status,
        write && status >= 500 ? 'unknown' : 'rejected',
      );
    if (status !== expectedStatus) return invalid();
    return value;
  } catch (error) {
    if (init.signal?.aborted) throw error;
    if (error instanceof CreationApiError && error.code === 'REQUEST_REJECTED') throw error;
    throw new CreationApiError(
      status ? 'INVALID_RESPONSE' : 'CONNECTION_FAILED',
      status,
      write ? 'unknown' : 'rejected',
    );
  }
}
export async function checkCreation(
  inputs: CreationRequest,
  release: Release,
  signal?: AbortSignal,
): Promise<CreationCheck> {
  if (!validCreationRequest(inputs)) throw new CreationApiError('INVALID_INPUT', 422);
  return parseCreationCheck(
    await request('/creation-check', {
      method: 'POST',
      signal,
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(inputs),
    }),
    inputs,
    release,
  );
}
export async function createExperiment(
  command: CreationCommand,
  check: CreationCheck,
): Promise<CreatedExperiment> {
  if (!validCommand(command, check)) throw new CreationApiError('INVALID_INPUT', 422);
  const value = await request(
    '',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(command),
    },
    true,
    201,
  );
  try {
    return parseCreatedExperiment(value, command, check);
  } catch {
    throw new CreationApiError('INVALID_RESPONSE', 502, 'unknown');
  }
}
function validCommand(command: CreationCommand, check: CreationCheck): boolean {
  return (
    check.status === 'ready' &&
    closed(command, [...REQUEST, 'check_id', 'idempotency_key', 'confirmed']) &&
    validCreationRequest(Object.fromEntries(REQUEST.map((k) => [k, command[k]]))) &&
    sameRequest(check.request, command) &&
    hash(command.check_id) &&
    command.check_id === check.check_id &&
    typeof command.idempotency_key === 'string' &&
    /^[a-zA-Z0-9_.:-]{8,128}$/.test(command.idempotency_key) &&
    command.confirmed === true
  );
}
export async function getCreationCommand(
  command: CreationCommand,
  check: CreationCheck,
  signal?: AbortSignal,
): Promise<CreationCommandResult> {
  if (!validCommand(command, check)) throw new CreationApiError('INVALID_INPUT', 422);
  const params = new URLSearchParams({ scope: command.scope, release_id: command.release_id });
  return parseCreationCommand(
    await request(`/creation-commands/${encodeURIComponent(command.idempotency_key)}?${params}`, {
      signal,
      headers: { Accept: 'application/json' },
    }),
    command,
    check,
  );
}
export function creationError(error: unknown): string {
  if (error instanceof CreationApiError) {
    if (error.outcome === 'unknown')
      return '创建结果尚未确认。原请求和操作标识已保留，请核对本次结果；不要重复创建或刷新页面。';
    if (error.status === 403)
      return '当前权限或数据范围不允许此操作；已撤下原检查结果，不会扩大许可。';
    if (error.status === 409) return '发布、检查条件或操作绑定已变化，请重新核对；未替换原实验。';
    if (error.status === 422 || error.code === 'INVALID_INPUT')
      return '请检查实验名称、资金和所选冻结发布；未提交新的实验。';
    if (error.code === 'INVALID_RESPONSE')
      return '服务端结果未通过完整绑定校验，未显示不可信的创建资格或账户。';
  }
  return '创建服务暂不可用；本地配置仍保留，请重新核对。';
}
