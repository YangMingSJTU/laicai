import { apiFetch } from '../platform/api-fetch';
import { attachHostJournalRegistration } from '../platform/host-journal-export-registration';
import { validStrategyInstrument } from '../strategies/strategy-links';
export type AccountScope = 'real' | 'fixture';
export type AccountState = 'created' | 'running' | 'paused' | 'stopped';
export type AccountItem = {
  id: string;
  release_id: string;
  instrument_id: string;
  name: string;
  currency: string;
  data_mode: AccountScope;
  desired_state: AccountState | null;
  archived: boolean;
  health: 'ready' | 'incompatible' | 'invalid';
  reason_code: string | null;
  revision: number | null;
  cash: string | null;
  frozen_cash: string | null;
  available_cash: string | null;
  order_count: number | null;
};
export type Order = {
  id: string;
  intent_id: string;
  instrument_id: string;
  side: 'buy' | 'sell';
  quantity: string;
  cash_budget: string;
  status: 'accepted' | 'pending' | 'filled' | 'partial_cancelled' | 'cancelled';
  decision_at: string;
  submitted_at: string;
  cutoff_at: string;
  opens_at: string;
  confirmation_due_at: string;
  filled_quantity: string;
  cancelled_quantity: string;
  reason: string | null;
  execution_price: string | null;
  confirmed_at: string | null;
  commission: string;
  tax: string;
  liquidity_cap: string;
  can_cancel: boolean;
  confirmation: {
    status: string;
    reason_code: string | null;
    attempt: number;
    next_attempt_at: string | null;
    updated_at: string;
  } | null;
};
export type LedgerEvent = {
  event_id: string;
  kind: string;
  effective_at: string;
  booked_at: string;
  instrument_id: string;
  cash: string;
  frozen: string;
  quantity: string;
  cost: string;
  commission: string;
  tax: string;
  reason: string;
  [key: string]: unknown;
};
export type FrozenStrategyRelease = {
  id: string;
  version: number;
  algorithm_id: 'dual-ma' | 'price-momentum';
  published_at: string;
  config_hash: string;
  code_hash: string;
};
export type RegisteredAccountObservation = {
  id: string;
  run_id: string;
  attempt: number;
  instance_revision: number;
  input_hash: string;
  result_hash: string;
  contract_hash: string;
  generated_at: string;
  recorded_at: string;
  valid_until: string;
};
export type AccountDetail = AccountItem & {
  strategy_release: FrozenStrategyRelease;
  decision_schedule: DecisionSchedule | null;
  initial_cash: string;
  created_at: string;
  processed_at: string;
  checked_at: string;
  binding_hash: string;
  state_hash: string;
  fees: string;
  valuation: null;
  limitations: string[];
  rules: Record<string, string | number | null>;
  positions: { instrument_id: string; quantity: string; cost: string }[];
  orders: Order[];
  events: LedgerEvent[];
  source_context: {
    order_id: string;
    snapshot_id: string;
    calendar_id: string;
    observation_id: string;
    source_observed_at: string;
    decision_generated_at: string;
    input_cutoff: string;
    target_weight: string;
    registered_observation: RegisteredAccountObservation | null;
  }[];
};
export type DecisionSchedule = {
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
  last_checked_at: string | null;
  next_check_at: string | null;
  order_id: string | null;
};
export type FirstDecision = {
  closes_at: string;
  window_start: string;
  window_end: string;
  opens_at: string;
  execution_closes_at: string;
};
export type ResumeCheck = {
  account_id: string;
  instrument_id: string;
  data_mode: AccountScope;
  revision: number;
  checked_at: string;
  valid_until: string | null;
  status: 'ready' | 'blocked';
  resume_allowed: boolean;
  check_id: string | null;
  reasons: { category: string; code: string; message: string }[];
  first_decision: FirstDecision | null;
};
export type AccountList = {
  data_mode: AccountScope;
  simulation_enabled: false;
  context: string;
  context_id: string;
  next_cursor: string | null;
  membership: 'fixed-current-balances';
  has_more: boolean;
  items: AccountItem[];
};
export type AccountAction =
  | { kind: 'resume'; checkId: string }
  | { kind: 'state'; state: 'paused' | 'stopped' }
  | { kind: 'cancel'; orderId: string }
  | { kind: 'visibility'; archived: boolean };
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const text = (v: unknown): v is string => typeof v === 'string' && v.length > 0;
const nullableText = (v: unknown) => v === null || text(v);
const decimal = (v: unknown): v is string =>
  typeof v === 'string' && /^(?:0|[1-9]\d*)(?:\.\d+)?$/.test(v) && Number.isFinite(Number(v));
function maxOrderQuantity(rules: Record<string, unknown>): boolean {
  const value = rules.max_order_quantity;
  if (!('max_order_quantity' in rules) || value === null) return true;
  const lot = rules.lot_size;
  if (!decimal(value) || !decimal(lot)) return false;
  // Frozen quantities must be exact whole lots, not a floating-point remainder.
  const [quantityWhole, quantityFraction = ''] = value.split('.');
  const [lotWhole, lotFraction = ''] = lot.split('.');
  const scale = Math.max(quantityFraction.length, lotFraction.length);
  const quantityUnits = BigInt(`${quantityWhole}${quantityFraction.padEnd(scale, '0')}`);
  const lotUnits = BigInt(`${lotWhole}${lotFraction.padEnd(scale, '0')}`);
  return quantityUnits > 0n && lotUnits > 0n && quantityUnits % lotUnits === 0n;
}
const signed = (v: unknown) =>
  typeof v === 'string' && /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/.test(v) && Number.isFinite(Number(v));
const instant = (v: unknown) => {
  if (
    typeof v !== 'string' ||
    !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]00:00)$/.test(v) ||
    v.startsWith('0000') ||
    !Number.isFinite(Date.parse(v))
  )
    return false;
  // Date.parse normalizes impossible dates and 24:00; those are not valid source instants.
  return new Date(v).toISOString().slice(0, 19) === v.slice(0, 19);
};
const count = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const choice = (v: unknown, options: string[]) => typeof v === 'string' && options.includes(v);
const identity = (v: unknown, scope: AccountScope) =>
  text(v) && validStrategyInstrument(v) && v.startsWith('TEST:') === (scope === 'fixture');
/** Mode/identity matching is admission, never an approval to create or trade. */
export function accountScopeMatches(
  account: Pick<AccountDetail, 'data_mode' | 'instrument_id'>,
  scope: AccountScope,
): boolean {
  return (
    (scope === 'real' || scope === 'fixture') &&
    account.data_mode === scope &&
    identity(account.instrument_id, scope)
  );
}
const hash = (v: unknown) => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const pageToken = (v: unknown): v is string =>
  typeof v === 'string' && v.length <= 2048 && /^[A-Za-z0-9_-]+$/.test(v);
const exactFields = (value: Record<string, unknown>, fields: string[]) =>
  Object.keys(value).length === fields.length && fields.every((field) => field in value);
function instantNotAfter(left: string, right: string): boolean {
  if (left.slice(0, 19) !== right.slice(0, 19)) return left.slice(0, 19) < right.slice(0, 19);
  const fractions = [left, right].map((value) => value.match(/\.(\d+)/)?.[1] ?? '');
  const precision = Math.max(...fractions.map((value) => value.length));
  return fractions[0].padEnd(precision, '0') <= fractions[1].padEnd(precision, '0');
}
const registeredObservationFields = [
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
];
function registeredObservation(
  value: unknown,
  createdAt: string,
  submittedAt: string,
): value is RegisteredAccountObservation | null {
  if (value === null) return true;
  return (
    object(value) &&
    exactFields(value, registeredObservationFields) &&
    hash(value.id) &&
    typeof value.run_id === 'string' &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value.run_id) &&
    ['attempt', 'instance_revision'].every(
      (field) => count(value[field]) && Number(value[field]) > 0,
    ) &&
    ['input_hash', 'result_hash', 'contract_hash'].every((field) => hash(value[field])) &&
    ['generated_at', 'recorded_at', 'valid_until'].every(
      (field) =>
        typeof value[field] === 'string' &&
        instant(value[field]) &&
        /(?:Z|\+00:00)$/.test(value[field]),
    ) &&
    !instantNotAfter(value.generated_at as string, createdAt) &&
    instantNotAfter(value.generated_at as string, value.recorded_at as string) &&
    instantNotAfter(value.recorded_at as string, submittedAt) &&
    !instantNotAfter(value.valid_until as string, submittedAt)
  );
}
function frozenRelease(value: unknown, releaseId: string, createdAt: unknown): boolean {
  return (
    object(value) &&
    exactFields(value, [
      'id',
      'version',
      'algorithm_id',
      'published_at',
      'config_hash',
      'code_hash',
    ]) &&
    value.id === releaseId &&
    typeof value.version === 'number' &&
    count(value.version) &&
    value.version > 0 &&
    choice(value.algorithm_id, ['dual-ma', 'price-momentum']) &&
    hash(value.config_hash) &&
    hash(value.code_hash) &&
    typeof value.published_at === 'string' &&
    instant(value.published_at) &&
    /(?:Z|\+00:00)$/.test(value.published_at) &&
    typeof createdAt === 'string' &&
    instantNotAfter(value.published_at, createdAt)
  );
}
function decisionWindow(v: Record<string, unknown>, close: string) {
  const fields = [close, 'window_start', 'window_end', 'opens_at'];
  if (!fields.every((k) => instant(v[k]))) return false;
  const [closed, start, end, open] = fields.map((k) => Date.parse(v[k] as string));
  return closed < start && start < end && end < open;
}
function schedule(v: unknown): v is DecisionSchedule | null {
  return (
    v === null ||
    (object(v) &&
      text(v.epoch) &&
      choice(v.status, [
        'waiting',
        'waiting_input',
        'submitted',
        'no_trade',
        'missed',
        'blocked',
        'superseded',
        'coverage_missing',
      ]) &&
      nullableText(v.reason_code) &&
      nullableText(v.successor_reason_code) &&
      decisionWindow(v, 'decision_close') &&
      ['last_checked_at', 'next_check_at'].every((k) => v[k] === null || instant(v[k])) &&
      nullableText(v.order_id))
  );
}
export function parseResumeCheck(
  value: unknown,
  account: AccountDetail,
  scope: AccountScope,
): ResumeCheck {
  if (
    !object(value) ||
    !accountScopeMatches(account, scope) ||
    value.data_mode !== scope ||
    value.account_id !== account.id ||
    value.instrument_id !== account.instrument_id ||
    !identity(value.instrument_id, scope) ||
    !count(value.revision) ||
    value.revision !== account.revision ||
    !instant(value.checked_at) ||
    !Array.isArray(value.reasons) ||
    !value.reasons.every(
      (r) => object(r) && ['category', 'code', 'message'].every((k) => text(r[k])),
    )
  )
    throw new AccountApiError('RESUME_RESPONSE_INVALID');
  if (value.status === 'ready') {
    const first = value.first_decision;
    if (
      value.resume_allowed !== true ||
      !hash(value.check_id) ||
      !instant(value.valid_until) ||
      Date.parse(value.valid_until as string) <= Date.parse(value.checked_at as string) ||
      value.reasons.length !== 0 ||
      !object(first) ||
      !decisionWindow(first, 'closes_at') ||
      !instant(first.execution_closes_at) ||
      Date.parse(first.execution_closes_at as string) <= Date.parse(first.opens_at as string) ||
      Date.parse(value.valid_until as string) > Date.parse(first.closes_at as string)
    )
      throw new AccountApiError('RESUME_RESPONSE_INVALID');
  } else if (
    value.status !== 'blocked' ||
    value.resume_allowed !== false ||
    value.valid_until !== null ||
    value.check_id !== null ||
    value.first_decision !== null ||
    value.reasons.length === 0
  ) {
    throw new AccountApiError('RESUME_RESPONSE_INVALID');
  }
  return value as ResumeCheck;
}
function item(v: unknown, scope: AccountScope): v is AccountItem {
  if (
    !object(v) ||
    !['id', 'release_id', 'name', 'currency'].every((k) => text(v[k])) ||
    !identity(v.instrument_id, scope) ||
    v.data_mode !== scope ||
    typeof v.archived !== 'boolean' ||
    !choice(v.health, ['ready', 'incompatible', 'invalid']) ||
    !nullableText(v.reason_code)
  )
    return false;
  if (v.health === 'ready')
    return (
      choice(v.desired_state, ['created', 'running', 'paused', 'stopped']) &&
      count(v.revision) &&
      count(v.order_count) &&
      (v.desired_state !== 'created' || v.order_count === 0) &&
      ['cash', 'frozen_cash', 'available_cash'].every((k) => decimal(v[k]))
    );
  return [
    'desired_state',
    'revision',
    'cash',
    'frozen_cash',
    'available_cash',
    'order_count',
  ].every((k) => v[k] === null);
}
function order(v: unknown, scope: AccountScope, instrument: string): v is Order {
  return (
    object(v) &&
    ['id', 'intent_id'].every((k) => text(v[k])) &&
    v.instrument_id === instrument &&
    identity(v.instrument_id, scope) &&
    choice(v.side, ['buy', 'sell']) &&
    choice(v.status, ['accepted', 'pending', 'filled', 'partial_cancelled', 'cancelled']) &&
    [
      'quantity',
      'cash_budget',
      'filled_quantity',
      'cancelled_quantity',
      'commission',
      'tax',
      'liquidity_cap',
    ].every((k) => decimal(v[k])) &&
    ['decision_at', 'submitted_at', 'cutoff_at', 'opens_at', 'confirmation_due_at'].every((k) =>
      instant(v[k]),
    ) &&
    nullableText(v.reason) &&
    (v.execution_price === null || decimal(v.execution_price)) &&
    (v.confirmed_at === null || instant(v.confirmed_at)) &&
    typeof v.can_cancel === 'boolean' &&
    (!v.can_cancel || v.status === 'accepted') &&
    (v.confirmation === null ||
      (object(v.confirmation) &&
        choice(v.confirmation.status, [
          'waiting',
          'queued',
          'running',
          'retry_wait',
          'waiting_evidence',
          'succeeded',
          'failed',
        ]) &&
        nullableText(v.confirmation.reason_code) &&
        count(v.confirmation.attempt) &&
        (v.confirmation.next_attempt_at === null || instant(v.confirmation.next_attempt_at)) &&
        instant(v.confirmation.updated_at)))
  );
}
export function parseAccounts(
  value: unknown,
  scope: AccountScope,
  expectedContext?: string,
): AccountList {
  if (
    !object(value) ||
    value.data_mode !== scope ||
    value.simulation_enabled !== false ||
    !pageToken(value.context) ||
    !hash(value.context_id) ||
    (expectedContext !== undefined && value.context !== expectedContext) ||
    value.membership !== 'fixed-current-balances' ||
    typeof value.has_more !== 'boolean' ||
    (value.has_more ? !pageToken(value.next_cursor) : value.next_cursor !== null) ||
    !Array.isArray(value.items) ||
    (value.has_more && value.items.length === 0) ||
    !value.items.every((v) => item(v, scope)) ||
    new Set(value.items.map((v) => v.id)).size !== value.items.length
  )
    throw new AccountApiError('ACCOUNT_RESPONSE_INVALID');
  return value as AccountList;
}
export function parseAccount(value: unknown, scope: AccountScope, id: string): AccountDetail {
  if (!item(value, scope) || value.id !== id || value.health !== 'ready')
    throw new AccountApiError('ACCOUNT_RESPONSE_INVALID');
  const v = value as unknown as Record<string, unknown>;
  if (
    !['initial_cash', 'fees'].every((k) => decimal(v[k])) ||
    !['created_at', 'processed_at', 'checked_at'].every((k) => instant(v[k])) ||
    !frozenRelease(v.strategy_release, value.release_id, v.created_at) ||
    !['binding_hash', 'state_hash'].every(
      (k) => typeof v[k] === 'string' && /^[a-f0-9]{64}$/.test(v[k] as string),
    ) ||
    v.valuation !== null ||
    !schedule(v.decision_schedule) ||
    !Array.isArray(v.limitations) ||
    !v.limitations.every(text) ||
    !object(v.rules) ||
    v.rules.currency !== value.currency ||
    ![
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
    ].every((k) => decimal((v.rules as Record<string, unknown>)[k])) ||
    !maxOrderQuantity(v.rules) ||
    !count(v.rules.cutoff_minutes) ||
    Number(v.rules.cutoff_minutes) <= 0
  )
    throw new AccountApiError('ACCOUNT_RESPONSE_INVALID');
  if (
    !Array.isArray(v.positions) ||
    !v.positions.every(
      (p) =>
        object(p) &&
        p.instrument_id === value.instrument_id &&
        identity(p.instrument_id, scope) &&
        decimal(p.quantity) &&
        decimal(p.cost),
    ) ||
    !Array.isArray(v.orders) ||
    !v.orders.every((o) => order(o, scope, value.instrument_id)) ||
    new Set(v.orders.map((o) => o.id)).size !== v.orders.length ||
    v.orders.length !== value.order_count ||
    !Array.isArray(v.events) ||
    !v.events.every(
      (e) =>
        object(e) &&
        text(e.event_id) &&
        text(e.kind) &&
        instant(e.effective_at) &&
        instant(e.booked_at) &&
        (e.instrument_id === '' || e.instrument_id === value.instrument_id) &&
        ['cash', 'frozen', 'quantity', 'cost'].every((k) => signed(e[k])) &&
        decimal(e.commission) &&
        decimal(e.tax) &&
        typeof e.reason === 'string',
    ) ||
    !Array.isArray(v.source_context) ||
    new Set(v.source_context.map((s) => (object(s) ? s.order_id : null))).size !==
      v.source_context.length ||
    !v.source_context.every(
      (s) =>
        object(s) &&
        exactFields(s, [
          'order_id',
          'snapshot_id',
          'calendar_id',
          'observation_id',
          'source_observed_at',
          'decision_generated_at',
          'input_cutoff',
          'target_weight',
          'registered_observation',
        ]) &&
        ['order_id', 'snapshot_id', 'calendar_id', 'observation_id'].every((k) => text(s[k])) &&
        ['source_observed_at', 'decision_generated_at', 'input_cutoff'].every((k) =>
          instant(s[k]),
        ) &&
        decimal(s.target_weight) &&
        (v.orders as Order[]).some(
          (o) =>
            o.id === s.order_id &&
            registeredObservation(s.registered_observation, v.created_at as string, o.submitted_at),
        ),
    )
  )
    throw new AccountApiError('ACCOUNT_RESPONSE_INVALID');
  if (value.desired_state === 'created' && v.decision_schedule !== null)
    throw new AccountApiError('ACCOUNT_RESPONSE_INVALID');
  return value as AccountDetail;
}
export class AccountApiError extends Error {
  constructor(
    public code: string,
    public status = 0,
  ) {
    super(code);
  }
}
const versionErrorMessages = new Map<string, string>([
  [
    'FROZEN_BINDING_MISMATCH',
    '账户冻结绑定校验未通过，当前服务不会改用新版本计算。请核对账户备份与当前代码环境。',
  ],
  [
    'LOADED_ARTIFACT_MISMATCH',
    '当前服务已加载的代码与本地文件不一致，不能确认运行版本。请重启本地服务后重新检查。',
  ],
  [
    'FROZEN_RELEASE_MISMATCH',
    '账户冻结策略发布版本校验未通过，当前服务不会替换历史策略。请核对已发布策略与账户冻结配置。',
  ],
  [
    'ACCOUNT_REGISTERED_OBSERVATION_MISMATCH',
    '订单冻结的注册观察来源校验未通过，未替换为当前观察或展示未经核验的来源。请核对历史记录。',
  ],
  [
    'ACCOUNT_LIST_CONTEXT_CHANGED',
    '账户列表成员已变化，请刷新列表取得新的固定范围；不会自动重排或跳转账户。',
  ],
  ['INVALID_ACCOUNT_LIST_CONTEXT', '账户列表上下文无效，请刷新列表重新读取。'],
  ['INVALID_ACCOUNT_LIST_CURSOR', '账户分页位置无效，请刷新列表重新读取。'],
]);
export function accountError(error: unknown) {
  if (error instanceof AccountApiError) {
    if (error.code === 'ACCOUNT_FOCUS_MISMATCH')
      return '账户与来源品种或发布版本不一致，未显示其他账户或未经核验的金额。';
    if (error.code === 'ACCOUNT_READ_RECHECK_REQUIRED')
      return '操作可能已经提交，但账户读取资格或依据已变化。请重新读取账户，不会用迟到响应恢复旧金额。';
    if (error.code === 'ACCOUNT_FROZEN_RESPONSE_MISMATCH')
      return '操作响应与账户冻结配置不一致，未显示不可信金额。操作可能已提交，请重新读取确认。';
    if (versionErrorMessages.has(error.code)) return versionErrorMessages.get(error.code)!;
    if (error.status === 409)
      return (
        versionErrorMessages.get(error.code) ??
        '账户状态已变化或操作窗口已结束。请刷新账户后重新确认。'
      );
    if (error.status === 403) return '当前账户不具备此操作资格；真实前瞻模拟尚未开放。';
    if (error.status === 404) return '找不到此账户，或该账户不属于当前数据模式。未切换到其他账户。';
    if (error.code === 'ACCOUNT_RESPONSE_INVALID')
      return '账户数据未通过身份、模式或格式校验，未显示不可信金额。';
    if (error.code === 'RESUME_RESPONSE_INVALID')
      return '恢复检查未通过账户身份、版本或有效期校验，请刷新账户后重新检查。';
  }
  return '暂时无法读取或更新账户，请检查服务后重试。';
}
async function request(path: string, init?: RequestInit) {
  const response = await apiFetch(`/api/v1/simulations/accounts${path}`, {
    cache: 'no-store',
    ...init,
  });
  if (!response.ok) {
    let code = 'ACCOUNT_REQUEST_FAILED';
    if (response.status === 409 || response.status === 422) {
      try {
        const body: unknown = await response.json();
        if (
          object(body) &&
          object(body.detail) &&
          typeof body.detail.code === 'string' &&
          versionErrorMessages.has(body.detail.code)
        )
          code = body.detail.code;
      } catch {
        // Only exact known conflict codes are trusted; proxy bodies/messages stay private.
      }
    }
    throw new AccountApiError(code, response.status);
  }
  return response.json() as Promise<unknown>;
}
export async function getAccounts(
  scope: AccountScope,
  archived: boolean,
  signal?: AbortSignal,
  page?: { context?: string; cursor?: string },
) {
  const params = new URLSearchParams({
    scope,
    include_archived: String(archived),
    limit: '50',
  });
  if (page?.context) params.set('context', page.context);
  if (page?.cursor) params.set('cursor', page.cursor);
  return parseAccounts(await request(`?${params}`, { signal }), scope, page?.context);
}
export async function getAccount(id: string, scope: AccountScope, signal?: AbortSignal) {
  return parseAccount(
    await request(`/${encodeURIComponent(id)}?scope=${scope}`, { signal }),
    scope,
    id,
  );
}
export async function getResumeCheck(
  account: AccountDetail,
  scope: AccountScope,
  signal?: AbortSignal,
) {
  return parseResumeCheck(
    await request(`/${encodeURIComponent(account.id)}/resume-check?scope=${scope}`, { signal }),
    account,
    scope,
  );
}
export async function changeAccount(
  account: AccountDetail,
  scope: AccountScope,
  action: AccountAction,
  key: string,
) {
  const suffix =
    action.kind === 'cancel'
      ? `/orders/${encodeURIComponent(action.orderId)}/cancel`
      : `/${action.kind}`;
  const body = {
    expected_revision: account.revision,
    idempotency_key: key,
    confirmed: true,
    ...(action.kind === 'state'
      ? { state: action.state }
      : action.kind === 'visibility'
        ? { archived: action.archived }
        : action.kind === 'resume'
          ? { check_id: action.checkId }
          : {}),
  };
  const result = parseAccount(
    await request(`/${encodeURIComponent(account.id)}${suffix}?scope=${scope}`, {
      method: action.kind === 'visibility' ? 'PUT' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
    scope,
    account.id,
  );
  const frozen = [
    'id',
    'release_id',
    'instrument_id',
    'name',
    'currency',
    'data_mode',
    'initial_cash',
    'binding_hash',
  ] as const;
  const release = ['id', 'version', 'algorithm_id', 'config_hash', 'code_hash'] as const;
  const sameInstant = (left: string, right: string) =>
    instantNotAfter(left, right) && instantNotAfter(right, left);
  const ruleKeys = Object.keys(account.rules);
  if (
    frozen.some((field) => result[field] !== account[field]) ||
    release.some((field) => result.strategy_release[field] !== account.strategy_release[field]) ||
    !sameInstant(result.created_at, account.created_at) ||
    !sameInstant(result.strategy_release.published_at, account.strategy_release.published_at) ||
    Object.keys(result.rules).length !== ruleKeys.length ||
    ruleKeys.some(
      (field) =>
        !Object.hasOwn(result.rules, field) || result.rules[field] !== account.rules[field],
    )
  )
    throw new AccountApiError('ACCOUNT_FROZEN_RESPONSE_MISMATCH');
  return result;
}

/** Validate statement metadata and exact displayed facts before allowing a download. */
const registeredRefFields: Record<string, keyof RegisteredAccountObservation> = {
  registered_observation_id: 'id',
  registered_run_id: 'run_id',
  registered_attempt: 'attempt',
  registered_instance_revision: 'instance_revision',
  registered_input_hash: 'input_hash',
  registered_result_hash: 'result_hash',
  registered_contract_hash: 'contract_hash',
  registered_generated_at: 'generated_at',
  registered_recorded_at: 'recorded_at',
  registered_valid_until: 'valid_until',
};
function ledgerRegisteredSource(source: Record<string, unknown>, account: AccountDetail) {
  if (source.kind !== 'decision')
    return (
      source.observation_id === null &&
      Object.keys(registeredRefFields).every((field) => source[field] === null)
    );
  return account.source_context.some(
    (context) =>
      source.snapshot_id === context.snapshot_id &&
      source.calendar_id === context.calendar_id &&
      source.observation_id === context.observation_id &&
      Object.entries(registeredRefFields).every(
        ([field, key]) => source[field] === (context.registered_observation?.[key] ?? null),
      ),
  );
}
export function parseLedgerExport(value: unknown, account: AccountDetail, scope: AccountScope) {
  const reject = () => {
    throw new AccountApiError('LEDGER_RESPONSE_INVALID');
  };
  if (
    !object(value) ||
    !exactFields(value, [
      'contract',
      'export_kind',
      'ledger_id',
      'account',
      'balances',
      'orders',
      'events',
      'facts',
      'source_refs',
      'notes',
    ]) ||
    value.contract !== 'account-ledger-export/v1' ||
    value.export_kind !== 'account-ledger-statement' ||
    !hash(value.ledger_id) ||
    !object(value.account) ||
    !exactFields(value.account, [
      'role',
      'id',
      'release_id',
      'instrument_id',
      'name',
      'currency',
      'data_mode',
      'revision',
      'created_at',
      'processed_at',
      'initial_cash',
      'desired_state',
      'archived',
      'state_hash',
      'binding_hash',
    ]) ||
    value.account.role !== 'strategy' ||
    value.account.data_mode !== scope ||
    !identity(value.account.instrument_id, scope) ||
    ![
      'id',
      'release_id',
      'instrument_id',
      'name',
      'currency',
      'revision',
      'created_at',
      'processed_at',
      'initial_cash',
      'desired_state',
      'archived',
      'state_hash',
      'binding_hash',
    ].every(
      (field) =>
        (value.account as Record<string, unknown>)[field] === account[field as keyof AccountDetail],
    ) ||
    !object(value.balances) ||
    !exactFields(value.balances, [
      'cash',
      'frozen_cash',
      'available_cash',
      'trading_fees',
      'realized_pnl',
      'positions',
      'receivables',
      'payables',
    ]) ||
    value.balances.cash !== account.cash ||
    value.balances.frozen_cash !== account.frozen_cash ||
    value.balances.available_cash !== account.available_cash ||
    value.balances.trading_fees !== account.fees ||
    !signed(value.balances.realized_pnl) ||
    !Array.isArray(value.balances.positions) ||
    value.balances.positions.length !== account.positions.length ||
    !value.balances.positions.every(
      (position, index) =>
        object(position) &&
        exactFields(position, ['instrument_id', 'quantity', 'cost']) &&
        ['instrument_id', 'quantity', 'cost'].every(
          (field) =>
            position[field] ===
            account.positions[index][field as keyof (typeof account.positions)[number]],
        ),
    ) ||
    !['receivables', 'payables'].every((field) => {
      const claims = (value.balances as Record<string, unknown>)[field];
      return (
        Array.isArray(claims) &&
        claims.every(
          (claim) =>
            object(claim) &&
            exactFields(claim, ['claim_id', 'amount']) &&
            text(claim.claim_id) &&
            decimal(claim.amount),
        ) &&
        new Set(claims.map((claim) => claim.claim_id)).size === claims.length
      );
    }) ||
    !Array.isArray(value.orders) ||
    value.orders.length !== account.orders.length ||
    !value.orders.every(
      (entry, index) =>
        object(entry) &&
        exactFields(entry, [
          'id',
          'intent_id',
          'instrument_id',
          'side',
          'quantity',
          'cash_budget',
          'status',
          'decision_at',
          'submitted_at',
          'cutoff_at',
          'opens_at',
          'confirmation_due_at',
          'filled_quantity',
          'cancelled_quantity',
          'reason',
          'liquidity_cap',
          'execution_price',
          'confirmed_at',
          'commission',
          'tax',
        ]) &&
        order({ ...entry, can_cancel: false, confirmation: null }, scope, account.instrument_id) &&
        Object.entries(account.orders[index]).every(
          ([field, expected]) =>
            field === 'can_cancel' || field === 'confirmation' || entry[field] === expected,
        ),
    ) ||
    !Array.isArray(value.events) ||
    value.events.length !== account.events.length ||
    !value.events.every(
      (event, index) =>
        object(event) &&
        exactFields(event, [
          'event_id',
          'kind',
          'effective_at',
          'booked_at',
          'instrument_id',
          'claim_id',
          'cash',
          'frozen',
          'quantity',
          'cost',
          'receivable',
          'payable',
          'commission',
          'tax',
          'realized_pnl',
          'reason',
          'sequence',
        ]) &&
        event.sequence === index + 1 &&
        text(event.event_id) &&
        text(event.kind) &&
        instant(event.effective_at) &&
        instant(event.booked_at) &&
        (event.instrument_id === '' || event.instrument_id === account.instrument_id) &&
        typeof event.claim_id === 'string' &&
        ['cash', 'frozen', 'quantity', 'cost', 'receivable', 'payable', 'realized_pnl'].every(
          (field) => signed(event[field]),
        ) &&
        decimal(event.commission) &&
        decimal(event.tax) &&
        typeof event.reason === 'string' &&
        Object.entries(account.events[index]).every(
          ([field, expected]) => event[field] === expected,
        ),
    ) ||
    !Array.isArray(value.facts) ||
    value.facts.length !== account.revision ||
    new Set(value.facts.map((fact) => (object(fact) ? fact.id : null))).size !==
      value.facts.length ||
    (value.facts.length > 0 &&
      (!object(value.facts.at(-1)) || value.facts.at(-1)?.result_hash !== account.state_hash)) ||
    !value.facts.every(
      (fact, index) =>
        object(fact) &&
        exactFields(fact, [
          'id',
          'sequence',
          'operation',
          'processed_at',
          'event_id',
          'payload_hash',
          'previous_hash',
          'result_hash',
        ]) &&
        hash(fact.id) &&
        fact.sequence === index + 1 &&
        text(fact.operation) &&
        instant(fact.processed_at) &&
        nullableText(fact.event_id) &&
        ['payload_hash', 'previous_hash', 'result_hash'].every((field) => hash(fact[field])) &&
        (index === 0 ||
          fact.previous_hash === (value.facts as Record<string, unknown>[])[index - 1].result_hash),
    ) ||
    !Array.isArray(value.source_refs) ||
    new Set(value.source_refs.map((source) => (object(source) ? source.fact_id : null))).size !==
      value.source_refs.length ||
    !value.source_refs.every(
      (source) =>
        object(source) &&
        exactFields(source, [
          'fact_id',
          'sequence',
          'kind',
          'snapshot_id',
          'calendar_id',
          'receipt_id',
          'source_id',
          'input_hash',
          'received_at',
          'observation_id',
          ...Object.keys(registeredRefFields),
        ]) &&
        text(source.fact_id) &&
        count(source.sequence) &&
        Number(source.sequence) > 0 &&
        choice(source.kind, ['decision', 'confirmation', 'company_action', 'resume']) &&
        ['snapshot_id', 'calendar_id', 'receipt_id', 'source_id'].every((field) =>
          nullableText(source[field]),
        ) &&
        (source.input_hash === null || hash(source.input_hash)) &&
        (source.received_at === null || instant(source.received_at)) &&
        (source.kind !== 'decision' || source.received_at === null) &&
        ledgerRegisteredSource(source, account) &&
        (value.facts as Record<string, unknown>[]).some(
          (fact) =>
            fact.id === source.fact_id &&
            fact.sequence === source.sequence &&
            fact.operation ===
              (
                {
                  decision: 'submit',
                  confirmation: 'confirm',
                  company_action: 'action',
                  resume: 'resume',
                } as Record<string, string>
              )[String(source.kind)],
        ),
    ) ||
    !Array.isArray(value.notes) ||
    value.notes.length === 0 ||
    !value.notes.every(text)
  )
    return reject();
  return value;
}

export function ledgerError(error: unknown): string {
  if (error instanceof AccountApiError) {
    if (error.code === 'LEDGER_RESPONSE_INVALID')
      return '账本文件未通过账户、模式或版本校验，未下载不可信数据。';
    if (error.status === 409) return '账户版本已变化，未导出旧版本账本。请刷新账户后重新导出。';
    if (error.status === 403) return '当前账户的衍生账本导出未获允许；读取账户不代表获得下载许可。';
  }
  return '账本导出失败，请检查服务后重试；账户和账本未被修改。';
}

export async function exportLedger(
  account: AccountDetail,
  scope: AccountScope,
  format: 'json' | 'csv',
  signal?: AbortSignal,
): Promise<Blob> {
  const aborted = () => {
    if (signal?.aborted) throw new DOMException('Cancelled ledger export', 'AbortError');
  };
  aborted();
  if (!['json', 'csv'].includes(format)) throw new AccountApiError('LEDGER_RESPONSE_INVALID');
  if (scope !== 'fixture' || account.data_mode !== scope)
    throw new AccountApiError('DERIVED_EXPORT_NOT_ALLOWED', 403);
  if (!count(account.revision) || !hash(account.state_hash) || !hash(account.binding_hash))
    throw new AccountApiError('LEDGER_RESPONSE_INVALID');
  const params = new URLSearchParams({
    scope,
    format,
    expected_revision: String(account.revision),
  });
  const response = await apiFetch(
    `/api/v1/simulations/accounts/${encodeURIComponent(account.id)}/export?${params}`,
    { cache: 'no-store', signal },
  );
  if (!response.ok) throw new AccountApiError('LEDGER_REQUEST_FAILED', response.status);
  aborted();
  const headers: Record<string, string> = {
    'X-Laicai-Account-Id': account.id,
    'X-Laicai-Account-Revision': String(account.revision),
    'X-Laicai-State-Hash': account.state_hash,
    'X-Laicai-Binding-Hash': account.binding_hash,
    'X-Laicai-Data-Mode': scope,
    'X-Laicai-Currency': account.currency,
  };
  if (
    !Object.entries(headers).every(([name, expected]) => response.headers.get(name) === expected) ||
    !hash(response.headers.get('X-Laicai-Ledger-Id')) ||
    !response.headers
      .get('Cache-Control')
      ?.split(',')
      .some((part) => part.trim() === 'no-store') ||
    response.headers.get('X-Content-Type-Options') !== 'nosniff' ||
    !response.headers
      .get('Content-Type')
      ?.toLowerCase()
      .startsWith(format === 'json' ? 'application/json' : 'text/csv')
  )
    throw new AccountApiError('LEDGER_RESPONSE_INVALID');
  const bytes = new Uint8Array(await response.arrayBuffer());
  aborted();
  let body: string;
  try {
    body = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
    if (format === 'json') {
      const statement = parseLedgerExport(JSON.parse(body) as unknown, account, scope);
      if (statement.ledger_id !== response.headers.get('X-Laicai-Ledger-Id'))
        throw new AccountApiError('LEDGER_RESPONSE_INVALID');
    } else if (
      bytes[0] !== 0xef ||
      bytes[1] !== 0xbb ||
      bytes[2] !== 0xbf ||
      !body.slice(1).split(/\r?\n/, 1)[0].split(',').includes('record_type')
    )
      throw new AccountApiError('LEDGER_RESPONSE_INVALID');
  } catch {
    throw new AccountApiError('LEDGER_RESPONSE_INVALID');
  }
  aborted();
  return attachHostJournalRegistration(
    new Blob([bytes], {
      type: format === 'json' ? 'application/json' : 'text/csv;charset=utf-8',
    }),
    response.headers,
  );
}
