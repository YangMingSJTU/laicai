import { apiFetch } from '../platform/api-fetch';
import type { AccountDetail, AccountScope, RegisteredAccountObservation } from './accounts-api';
import { accountScopeMatches } from './accounts-api';

export type DecisionReason = 'TARGET_ALREADY_MET' | 'CASH_RESERVE_LIMIT' | 'BELOW_LOT_SIZE';
export type DecisionRecord = {
  id: string;
  kind: 'submitted' | 'no_trade';
  decision_close: string;
  processed_at: string;
  window_id: string | null;
  order_id: string | null;
  reason_code: DecisionReason | null;
  account_revision: number;
  source: {
    snapshot_id: string;
    calendar_id: string;
    observation_id: string;
    source_observed_at: string;
    decision_generated_at: string;
    input_cutoff: string;
    target_weight: string;
    registered_observation: RegisteredAccountObservation | null;
  };
};
export type CurrentDecisionSchedule = {
  id: string;
  epoch: string;
  status:
    | 'waiting'
    | 'waiting_input'
    | 'submitted'
    | 'no_trade'
    | 'missed'
    | 'blocked'
    | 'superseded'
    | 'coverage_missing';
  reason_code: string | null;
  successor_reason_code: string | null;
  decision_close: string;
  window_start: string;
  window_end: string;
  opens_at: string;
  execution_closes_at: string;
  last_checked_at: string | null;
  next_check_at: string | null;
  order_id: string | null;
};
export type DecisionHistory = {
  account_id: string;
  data_mode: AccountScope;
  currency: string;
  binding_hash: string;
  checked_at: string;
  context: string;
  watermarks: {
    account_revision: number;
    last_fact_id: string | null;
    state_hash: string;
    receipt_sequence: number;
  };
  current_schedule: CurrentDecisionSchedule | null;
  items: DecisionRecord[];
  next_cursor: string | null;
  limitations: string[];
};
export type DecisionPageRequest = {
  cursor: string;
  first: DecisionHistory;
  last: DecisionRecord;
  seenIds: string[];
};
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const exact = (v: Record<string, unknown>, fields: string[]) =>
  Object.keys(v).length === fields.length && fields.every((field) => field in v);
const text = (v: unknown): v is string => typeof v === 'string' && v.length > 0 && v.length <= 256;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const token = (v: unknown): v is string =>
  typeof v === 'string' && /^[A-Za-z0-9_-]{1,2048}$/.test(v);
const code = (v: unknown): v is string | null =>
  v === null || (typeof v === 'string' && /^[A-Z0-9_]{1,64}$/.test(v));
const instant = (v: unknown): v is string =>
  typeof v === 'string' &&
  /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(v) &&
  !v.startsWith('0000') &&
  Number.isFinite(Date.parse(v)) &&
  new Date(`${v.slice(0, 19)}Z`).toISOString().slice(0, 19) === v.slice(0, 19) &&
  (v.endsWith('Z') || /[+-](?:[01]\d|2[0-3]):[0-5]\d$/.test(v));
const micros = (v: string) =>
  BigInt(Date.parse(v)) * 1000n + BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0').slice(3));
const before = (left: string, right: string) => micros(left) <= micros(right);
const nullableTime = (v: unknown) => v === null || instant(v);
function registered(v: unknown, consumed: string): v is RegisteredAccountObservation | null {
  if (v === null) return true;
  return (
    object(v) &&
    exact(v, [
      'id',
      'run_id',
      'attempt',
      'instance_revision',
      'input_hash',
      'result_hash',
      'contract_hash',
      'generated_at',
      'recorded_at',
      'valid_until',
    ]) &&
    hash(v.id) &&
    typeof v.run_id === 'string' &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(v.run_id) &&
    count(v.attempt) &&
    v.attempt > 0 &&
    count(v.instance_revision) &&
    v.instance_revision > 0 &&
    ['input_hash', 'result_hash', 'contract_hash'].every((key) => hash(v[key])) &&
    instant(v.generated_at) &&
    instant(v.recorded_at) &&
    instant(v.valid_until) &&
    before(v.generated_at, v.recorded_at) &&
    before(v.recorded_at, consumed) &&
    micros(consumed) < micros(v.valid_until)
  );
}
function record(v: unknown, checkedAt: string, revision: number): v is DecisionRecord {
  if (
    !object(v) ||
    !exact(v, [
      'id',
      'kind',
      'decision_close',
      'processed_at',
      'window_id',
      'order_id',
      'reason_code',
      'account_revision',
      'source',
    ]) ||
    !hash(v.id) ||
    !['submitted', 'no_trade'].includes(v.kind as string) ||
    !instant(v.decision_close) ||
    !instant(v.processed_at) ||
    !before(v.decision_close, v.processed_at) ||
    !before(v.processed_at, checkedAt) ||
    !count(v.account_revision) ||
    v.account_revision > revision ||
    !(v.window_id === null || hash(v.window_id)) ||
    !(v.order_id === null || text(v.order_id)) ||
    !object(v.source)
  )
    return false;
  const s = v.source;
  if (
    !exact(s, [
      'snapshot_id',
      'calendar_id',
      'observation_id',
      'source_observed_at',
      'decision_generated_at',
      'input_cutoff',
      'target_weight',
      'registered_observation',
    ]) ||
    !hash(s.snapshot_id) ||
    !hash(s.calendar_id) ||
    !hash(s.observation_id) ||
    !instant(s.source_observed_at) ||
    !instant(s.decision_generated_at) ||
    !instant(s.input_cutoff) ||
    !before(s.source_observed_at, s.decision_generated_at) ||
    !before(s.input_cutoff, s.decision_generated_at) ||
    !before(s.decision_generated_at, v.processed_at) ||
    typeof s.target_weight !== 'string' ||
    !/^(?:0(?:\.\d+)?|1(?:\.0+)?)$/.test(s.target_weight) ||
    !registered(s.registered_observation, v.processed_at)
  )
    return false;
  if (v.kind === 'submitted') return v.reason_code === null && text(v.order_id);
  return (
    hash(v.window_id) &&
    v.order_id === null &&
    s.registered_observation !== null &&
    ['TARGET_ALREADY_MET', 'CASH_RESERVE_LIMIT', 'BELOW_LOT_SIZE'].includes(v.reason_code as string)
  );
}
function schedule(v: unknown, checkedAt: string): v is CurrentDecisionSchedule | null {
  if (v === null) return true;
  if (
    !object(v) ||
    !exact(v, [
      'id',
      'epoch',
      'status',
      'reason_code',
      'successor_reason_code',
      'decision_close',
      'window_start',
      'window_end',
      'opens_at',
      'execution_closes_at',
      'last_checked_at',
      'next_check_at',
      'order_id',
    ]) ||
    !hash(v.id) ||
    !hash(v.epoch) ||
    ![
      'waiting',
      'waiting_input',
      'submitted',
      'no_trade',
      'missed',
      'blocked',
      'superseded',
      'coverage_missing',
    ].includes(v.status as string) ||
    !code(v.reason_code) ||
    !code(v.successor_reason_code) ||
    !['decision_close', 'window_start', 'window_end', 'opens_at', 'execution_closes_at'].every(
      (key) => instant(v[key]),
    ) ||
    !nullableTime(v.last_checked_at) ||
    !nullableTime(v.next_check_at) ||
    !(v.order_id === null || text(v.order_id))
  )
    return false;
  if (
    !(
      before(v.decision_close as string, v.window_start as string) &&
      micros(v.window_start as string) < micros(v.window_end as string) &&
      before(v.window_end as string, v.opens_at as string) &&
      micros(v.opens_at as string) < micros(v.execution_closes_at as string)
    )
  )
    return false;
  if (v.last_checked_at !== null && !before(v.last_checked_at as string, checkedAt)) return false;
  return v.status === 'submitted' ? text(v.order_id) : v.order_id === null;
}
export function compareDecisions(a: DecisionRecord, b: DecisionRecord): number {
  for (const key of ['decision_close', 'processed_at'] as const) {
    if (micros(a[key]) !== micros(b[key])) return micros(a[key]) > micros(b[key]) ? -1 : 1;
  }
  for (const key of ['kind', 'id'] as const) {
    if (a[key] !== b[key]) return a[key] > b[key] ? -1 : 1;
  }
  return 0;
}
export class DecisionApiError extends Error {
  constructor(
    readonly code: string,
    readonly status = 0,
  ) {
    super(code);
    this.name = 'DecisionApiError';
  }
}
export function parseDecisions(
  v: unknown,
  account: AccountDetail,
  scope: AccountScope,
  page?: DecisionPageRequest,
): DecisionHistory {
  if (
    !accountScopeMatches(account, scope) ||
    !object(v) ||
    !exact(v, [
      'account_id',
      'data_mode',
      'currency',
      'binding_hash',
      'checked_at',
      'context',
      'watermarks',
      'current_schedule',
      'items',
      'next_cursor',
      'limitations',
    ]) ||
    v.account_id !== account.id ||
    v.data_mode !== scope ||
    v.currency !== account.currency ||
    v.binding_hash !== account.binding_hash ||
    !hash(v.binding_hash) ||
    !instant(v.checked_at) ||
    !token(v.context) ||
    !object(v.watermarks) ||
    !exact(v.watermarks, ['account_revision', 'last_fact_id', 'state_hash', 'receipt_sequence']) ||
    !count(v.watermarks.account_revision) ||
    !hash(v.watermarks.state_hash) ||
    !count(v.watermarks.receipt_sequence) ||
    !(v.watermarks.last_fact_id === null || hash(v.watermarks.last_fact_id)) ||
    (v.watermarks.last_fact_id === null) !== (v.watermarks.account_revision === 0) ||
    !schedule(v.current_schedule, v.checked_at) ||
    !Array.isArray(v.items) ||
    v.items.length > 10 ||
    !v.items.every((item) =>
      record(
        item,
        v.checked_at as string,
        (v.watermarks as DecisionHistory['watermarks']).account_revision,
      ),
    ) ||
    new Set(v.items.map((item) => item.id)).size !== v.items.length ||
    !(v.next_cursor === null || token(v.next_cursor)) ||
    (v.next_cursor !== null && v.items.length === 0) ||
    !Array.isArray(v.limitations) ||
    !v.limitations.every(
      (item) => typeof item === 'string' && item.length > 0 && item.length <= 1000,
    )
  )
    throw new DecisionApiError('DECISION_RESPONSE_INVALID');
  const value = v as DecisionHistory;
  if (
    value.items.some(
      (item, index) => index > 0 && compareDecisions(value.items[index - 1], item) >= 0,
    )
  )
    throw new DecisionApiError('DECISION_RESPONSE_INVALID');
  if (
    page &&
    (value.context !== page.first.context ||
      Object.keys(value.watermarks).some(
        (key) =>
          value.watermarks[key as keyof DecisionHistory['watermarks']] !==
          page.first.watermarks[key as keyof DecisionHistory['watermarks']],
      ) ||
      !before(page.first.checked_at, value.checked_at) ||
      value.next_cursor === page.cursor ||
      value.items.some((item) => page.seenIds.includes(item.id)) ||
      value.items.some((item) => !before(item.processed_at, page.first.checked_at)) ||
      (value.items[0] && compareDecisions(page.last, value.items[0]) >= 0))
  )
    throw new DecisionApiError('DECISION_HISTORY_CONTEXT_MISMATCH');
  return value;
}
export async function getDecisions(
  account: AccountDetail,
  scope: AccountScope,
  signal?: AbortSignal,
  page?: DecisionPageRequest,
): Promise<DecisionHistory> {
  if (!accountScopeMatches(account, scope))
    throw new DecisionApiError('DECISION_SCOPE_MISMATCH', 403);
  const params = new URLSearchParams({ scope, limit: '10' });
  if (page) params.set('cursor', page.cursor);
  const response = await apiFetch(
    `/api/v1/simulations/accounts/${encodeURIComponent(account.id)}/decisions?${params}`,
    {
      signal,
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    },
  );
  if (!response.ok) {
    let reason = 'DECISION_REQUEST_FAILED';
    if ([409, 422].includes(response.status)) {
      try {
        const body: unknown = await response.json();
        if (
          object(body) &&
          object(body.detail) &&
          [
            'INVALID_DECISION_CURSOR',
            'DECISION_HISTORY_CONTEXT_MISMATCH',
            'DECISION_RECEIPT_INVALID',
          ].includes(body.detail.code as string)
        )
          reason = body.detail.code as string;
      } catch {
        /* Proxy bodies and diagnostics are never displayed. */
      }
    }
    throw new DecisionApiError(reason, response.status);
  }
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new DecisionApiError('DECISION_RESPONSE_INVALID');
  }
  return parseDecisions(payload, account, scope, page);
}
export function decisionError(error: unknown): string {
  if (error instanceof DecisionApiError) {
    if (error.status === 403) return '当前模式不允许展示此账户的决策记录；未切换范围或扩大许可。';
    if (error.status === 404) return '找不到当前账户的决策记录，未切换到其他账户。';
    if (
      error.code === 'DECISION_HISTORY_CONTEXT_MISMATCH' ||
      error.code === 'INVALID_DECISION_CURSOR'
    )
      return '决策历史的固定水位已变化或游标无效，请刷新此区块后重读；未混入其他批次。';
    if (error.code === 'DECISION_RESPONSE_INVALID' || error.code === 'DECISION_RECEIPT_INVALID')
      return '决策记录未通过身份、时间或消费证据校验，未展示不可信结果。';
  }
  return '暂时无法更新决策记录，请稍后重试。';
}
