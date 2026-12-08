import { apiFetch } from '../platform/api-fetch';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountScopeMatches } from './accounts-api';

export type BenchmarkPair = {
  id: string;
  created_at: string;
  policy: {
    kind: 'independent_buy_and_hold';
    residual: 'retain_cash_no_retry';
    dividends: 'cash_no_reinvestment';
    strategy_lifecycle: 'independent';
  };
  plan: null | {
    opens_at: string;
    closes_at: string;
    submitted_at: string;
    quantity: string;
    budget: string;
    reference_close: string;
    history_volume: string;
  };
  account: {
    id: string;
    binding_hash: string;
    revision: number;
    state_hash: string;
    initial_cash: string;
    cash: string;
    available_cash: string;
    frozen_cash: string;
    fees: string;
    positions: { instrument_id: string; quantity: string; cost: string }[];
    orders: {
      id: string;
      status: 'accepted' | 'pending' | 'filled' | 'partial_cancelled' | 'cancelled';
      quantity: string;
      filled_quantity: string;
      fees: string;
      tax: string;
      opens_at: string;
      closes_at: string;
      reason: string | null;
      confirmation: {
        status:
          | 'waiting'
          | 'queued'
          | 'running'
          | 'retry_wait'
          | 'waiting_evidence'
          | 'succeeded'
          | 'failed';
        reason_code: string | null;
        attempt: number;
        next_attempt_at: string | null;
        updated_at: string;
      } | null;
    }[];
    corporate: {
      receivables: string;
      payables: string;
      net_dividend_paid: string;
      dividend_tax_paid: string;
    };
  };
};
export type BenchmarkReport = {
  contract: 'account-benchmark/v1';
  strategy_account_id: string;
  instrument_id: string;
  currency: string;
  data_mode: AccountScope;
  current_revision: number;
  current_state_hash: string;
  checked_at: string;
} & ({ status: 'not_configured'; pair: null } | { status: 'linked'; pair: BenchmarkPair });
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === 'string' && value.length > 0;
const hash = (value: unknown) => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const count = (value: unknown) =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
const decimal = (value: unknown): value is string =>
  typeof value === 'string' && /^(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value);
const positive = (value: unknown): value is string => decimal(value) && !/^0(?:\.0+)?$/.test(value);
const nullableText = (value: unknown) => value === null || text(value);
const instant = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(value) &&
  Number.isFinite(Date.parse(value)) &&
  new Date(Date.parse(value)).toISOString().slice(0, 19) === value.slice(0, 19);
const at = (value: string) =>
  BigInt(Date.parse(`${value.slice(0, 19)}Z`)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0'));
function confirmation(value: unknown, checkedAt: string): boolean {
  return (
    value === null ||
    (object(value) &&
      [
        'waiting',
        'queued',
        'running',
        'retry_wait',
        'waiting_evidence',
        'succeeded',
        'failed',
      ].includes(value.status as string) &&
      nullableText(value.reason_code) &&
      count(value.attempt) &&
      (value.next_attempt_at === null || instant(value.next_attempt_at)) &&
      instant(value.updated_at) &&
      at(value.updated_at) <= at(checkedAt) &&
      (value.next_attempt_at === null ||
        at(value.next_attempt_at as string) >= at(value.updated_at)))
  );
}
// Financial identities use decimal integers, never binary floating-point arithmetic.
const units = (values: string[]) => {
  const digits = Math.max(...values.map((value) => value.split('.')[1]?.length ?? 0));
  return values.map((value) => {
    const [whole, fraction = ''] = value.split('.');
    return BigInt(whole + fraction.padEnd(digits, '0'));
  });
};
function validPair(value: unknown, strategy: AccountDetail, checkedAt: string): boolean {
  if (
    !object(value) ||
    !hash(value.id) ||
    !instant(value.created_at) ||
    !instant(strategy.created_at) ||
    at(value.created_at) !== at(strategy.created_at) ||
    at(value.created_at) > at(checkedAt) ||
    !object(value.policy) ||
    value.policy.kind !== 'independent_buy_and_hold' ||
    value.policy.residual !== 'retain_cash_no_retry' ||
    value.policy.dividends !== 'cash_no_reinvestment' ||
    value.policy.strategy_lifecycle !== 'independent' ||
    !object(value.account)
  )
    return false;
  const account = value.account;
  if (
    !text(account.id) ||
    account.id === strategy.id ||
    !hash(account.binding_hash) ||
    !hash(account.state_hash) ||
    !count(account.revision) ||
    !positive(account.initial_cash) ||
    !positive(strategy.initial_cash) ||
    !['cash', 'available_cash', 'frozen_cash', 'fees'].every((key) => decimal(account[key])) ||
    !Array.isArray(account.positions) ||
    account.positions.length > 1 ||
    !account.positions.every(
      (position) =>
        object(position) &&
        position.instrument_id === strategy.instrument_id &&
        decimal(position.quantity) &&
        decimal(position.cost),
    ) ||
    !Array.isArray(account.orders) ||
    account.orders.length > 1 ||
    !object(account.corporate) ||
    !['receivables', 'payables', 'net_dividend_paid', 'dividend_tax_paid'].every((key) =>
      decimal((account.corporate as Record<string, unknown>)[key]),
    )
  )
    return false;
  const [initial, strategyInitial, cash, available, frozen] = units([
    account.initial_cash,
    strategy.initial_cash,
    account.cash as string,
    account.available_cash as string,
    account.frozen_cash as string,
  ]);
  if (value.plan === null) {
    const zero = (v: string) => /^0(?:\.0+)?$/.test(v);
    return (
      initial === strategyInitial &&
      cash === initial &&
      available === initial &&
      frozen === 0n &&
      account.revision === 0 &&
      account.orders.length === 0 &&
      account.positions.length === 0 &&
      zero(account.fees as string) &&
      ['receivables', 'payables', 'net_dividend_paid', 'dividend_tax_paid'].every((k) =>
        zero((account.corporate as Record<string, string>)[k]),
      )
    );
  }
  if (
    !object(value.plan) ||
    !instant(value.plan.submitted_at) ||
    !instant(value.plan.opens_at) ||
    !instant(value.plan.closes_at) ||
    at(value.created_at) > at(value.plan.submitted_at) ||
    at(value.plan.submitted_at) > at(checkedAt) ||
    at(value.plan.submitted_at) >= at(value.plan.opens_at) ||
    at(value.plan.opens_at) >= at(value.plan.closes_at) ||
    !['quantity', 'budget', 'reference_close'].every((k) =>
      positive((value.plan as Record<string, unknown>)[k]),
    ) ||
    !decimal(value.plan.history_volume) ||
    account.orders.length !== 1 ||
    !object(account.orders[0])
  )
    return false;
  const order = account.orders[0];
  if (
    initial !== strategyInitial ||
    cash !== available + frozen ||
    !text(order.id) ||
    !['accepted', 'pending', 'filled', 'partial_cancelled', 'cancelled'].includes(
      order.status as string,
    ) ||
    !positive(order.quantity) ||
    !['filled_quantity', 'fees', 'tax'].every((key) => decimal(order[key])) ||
    !nullableText(order.reason) ||
    !confirmation(order.confirmation, checkedAt) ||
    !instant(order.opens_at) ||
    !instant(order.closes_at) ||
    at(order.opens_at) !== at(value.plan.opens_at) ||
    at(order.closes_at) !== at(value.plan.closes_at)
  )
    return false;
  const [requested, planned, filled] = units([
    order.quantity,
    value.plan.quantity as string,
    order.filled_quantity as string,
  ]);
  return requested === planned && filled <= requested;
}
export class BenchmarkApiError extends Error {
  constructor(
    public code: string,
    public status = 0,
  ) {
    super(code);
  }
}
export function parseBenchmark(
  value: unknown,
  account: AccountDetail,
  scope: AccountScope,
): BenchmarkReport {
  if (
    !object(value) ||
    value.contract !== 'account-benchmark/v1' ||
    !accountScopeMatches(account, scope) ||
    value.data_mode !== scope ||
    account.data_mode !== scope ||
    value.strategy_account_id !== account.id ||
    value.instrument_id !== account.instrument_id ||
    value.currency !== account.currency ||
    !count(value.current_revision)
  )
    throw new BenchmarkApiError('BENCHMARK_RESPONSE_INVALID');
  if (value.current_revision !== account.revision)
    throw new BenchmarkApiError('BENCHMARK_REVISION_CHANGED');
  if (
    !hash(value.current_state_hash) ||
    value.current_state_hash !== account.state_hash ||
    !instant(value.checked_at) ||
    !instant(account.processed_at) ||
    at(value.checked_at) < at(account.processed_at) ||
    !(
      (value.status === 'not_configured' && value.pair === null) ||
      (value.status === 'linked' && validPair(value.pair, account, value.checked_at))
    )
  )
    throw new BenchmarkApiError('BENCHMARK_RESPONSE_INVALID');
  return value as BenchmarkReport;
}
export function benchmarkError(error: unknown) {
  if (error instanceof BenchmarkApiError) {
    if (error.code === 'BENCHMARK_REVISION_CHANGED')
      return '策略账户版本已变化，请先刷新上方账户，再读取对应独立基准。';
    if (error.code === 'BENCHMARK_RESPONSE_INVALID')
      return '独立基准未通过身份、计划或账本校验，未显示不可信金额。';
    if (error.status === 403) return '此范围尚未开放独立基准读取。';
  }
  return '独立基准暂不可读取；未保留旧金额，也未以示例账户或零值替代。';
}
export async function getBenchmark(
  account: AccountDetail,
  scope: AccountScope,
  signal?: AbortSignal,
) {
  const response = await apiFetch(
    `/api/v1/simulations/accounts/${encodeURIComponent(account.id)}/benchmark?scope=${scope}`,
    { cache: 'no-store', signal },
  );
  if (!response.ok) throw new BenchmarkApiError('BENCHMARK_REQUEST_FAILED', response.status);
  return parseBenchmark(await response.json(), account, scope);
}
