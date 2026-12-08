import { apiFetch } from '../platform/api-fetch';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountScopeMatches } from './accounts-api';

export type CorporateStage = {
  stage: 'record' | 'accrue' | 'pay' | 'split';
  event_id: string | null;
  effective_at: string;
  booked_at: string | null;
};
export type CorporateAction = {
  action_id: string;
  kind: 'cash_dividend' | 'split';
  terms_hash: string;
  financial_stage: 'scheduled' | 'recorded' | 'accrued' | 'paid' | 'applied' | 'blocked';
  reason_code: string | null;
  source: {
    source_id: string;
    receipt_id: string;
    input_hash: string;
    available_at: string;
    recorded_at: string;
  } | null;
  stages: CorporateStage[];
  dividend: {
    record_at: string;
    ex_at: string;
    pay_at: string;
    entitlement_quantity: string | null;
    gross_per_share: string;
    withholding_rate: string;
    gross_receivable: string | null;
    tax_payable: string | null;
    net_cash_paid: string | null;
    claim_id: string;
  } | null;
  split: {
    ratio: string;
    effective_at: string;
    quantity_before: string | null;
    quantity_after: string | null;
    cost_before: string | null;
    cost_after: string | null;
    fractional_status: 'none' | 'unsupported' | 'unknown';
  } | null;
};
export type CorporateActionsReport = {
  contract: 'account-corporate-actions/v1';
  account_id: string;
  instrument_id: string;
  currency: string;
  data_mode: AccountScope;
  account_revision: number;
  account_state_hash: string;
  checked_at: string | null;
  coverage: {
    status: 'ready' | 'blocked' | 'unknown';
    covered_from: string | null;
    covered_through: string | null;
    reason_code: string | null;
  };
  job: {
    status: 'waiting' | 'ready' | 'blocked';
    reason_code: string | null;
    last_checked_at: string | null;
    next_check_at: string;
  } | null;
  totals: {
    receivables: string;
    payables: string;
    gross_dividend_accrued: string;
    dividend_tax_accrued: string;
    net_dividend_paid: string;
    dividend_tax_paid: string;
  };
  items: CorporateAction[];
};
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const text = (v: unknown): v is string => typeof v === 'string' && v.length > 0;
const nullableText = (v: unknown) => v === null || text(v);
const hash = (v: unknown): v is string => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const decimal = (v: unknown): v is string =>
  typeof v === 'string' && /^(?:0|[1-9]\d*)(?:\.\d+)?$/.test(v) && Number.isFinite(Number(v));
const nullableDecimal = (v: unknown) => v === null || decimal(v);
const zero = (v: string) => /^0(?:\.0+)?$/.test(v);
const instant = (v: unknown): v is string =>
  typeof v === 'string' &&
  /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(v) &&
  Number.isFinite(Date.parse(v)) &&
  new Date(Date.parse(v)).toISOString().slice(0, 19) === v.slice(0, 19);
const nullableTime = (v: unknown) => v === null || instant(v);
const at = (v: unknown) => {
  const value = v as string;
  return (
    BigInt(Date.parse(`${value.slice(0, 19)}Z`)) * 1000n +
    BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0'))
  );
};
const kinds = {
  record: 'dividend_record',
  accrue: 'dividend_receivable',
  pay: 'dividend_payment',
  split: 'split',
};
function validAction(v: unknown, account: AccountDetail): v is CorporateAction {
  if (
    !object(v) ||
    !text(v.action_id) ||
    !hash(v.terms_hash) ||
    !['cash_dividend', 'split'].includes(v.kind as string) ||
    !['scheduled', 'recorded', 'accrued', 'paid', 'applied', 'blocked'].includes(
      v.financial_stage as string,
    ) ||
    !nullableText(v.reason_code) ||
    !(
      v.source === null ||
      (object(v.source) &&
        text(v.source.source_id) &&
        hash(v.source.receipt_id) &&
        hash(v.source.input_hash) &&
        instant(v.source.available_at) &&
        instant(v.source.recorded_at) &&
        at(v.source.available_at) <= at(v.source.recorded_at))
    ) ||
    !Array.isArray(v.stages) ||
    !v.stages.every((stage) => {
      if (
        !object(stage) ||
        !['record', 'accrue', 'pay', 'split'].includes(stage.stage as string) ||
        !nullableText(stage.event_id) ||
        !instant(stage.effective_at) ||
        !nullableTime(stage.booked_at) ||
        (stage.event_id === null) !== (stage.booked_at === null)
      )
        return false;
      if (stage.event_id === null) return true;
      const event = account.events.find((item) => item.event_id === stage.event_id);
      return (
        !!event &&
        event.kind === kinds[stage.stage as keyof typeof kinds] &&
        at(stage.effective_at) <= at(stage.booked_at) &&
        instant(event.effective_at) &&
        instant(event.booked_at) &&
        at(event.effective_at) === at(stage.effective_at) &&
        at(event.booked_at) === at(stage.booked_at)
      );
    }) ||
    new Set(v.stages.map((s) => s.stage)).size !== v.stages.length
  )
    return false;
  if (v.financial_stage === 'blocked' && v.reason_code === null) return false;
  const stages = v.stages as CorporateStage[];
  if (v.kind === 'cash_dividend') {
    const d = v.dividend;
    if (
      v.split !== null ||
      !object(d) ||
      !['record_at', 'ex_at', 'pay_at'].every((k) => instant(d[k])) ||
      !(at(d.record_at) < at(d.ex_at) && at(d.ex_at) <= at(d.pay_at)) ||
      !['entitlement_quantity', 'gross_receivable', 'tax_payable', 'net_cash_paid'].every((k) =>
        nullableDecimal(d[k]),
      ) ||
      !decimal(d.gross_per_share) ||
      !decimal(d.withholding_rate) ||
      !/^(?:0(?:\.\d+)?|1(?:\.0+)?)$/.test(d.withholding_rate) ||
      !text(d.claim_id) ||
      d.claim_id !== `dividend:${v.action_id}` ||
      stages.length !== 3 ||
      !['scheduled', 'recorded', 'accrued', 'paid', 'blocked'].includes(v.financial_stage as string)
    )
      return false;
    const expected = [d.record_at, d.ex_at, d.pay_at];
    if (
      !['record', 'accrue', 'pay'].every(
        (stage, i) => stages[i].stage === stage && at(stages[i].effective_at) === at(expected[i]),
      )
    )
      return false;
    const [record, accrue, pay] = stages.map((s) => s.event_id !== null);
    if ((accrue && !record) || (pay && !accrue)) return false;
    if (
      (d.entitlement_quantity !== null) !== record ||
      (d.gross_receivable !== null) !== accrue ||
      (d.tax_payable !== null) !== accrue ||
      (d.net_cash_paid !== null) !== pay
    )
      return false;
    return (
      v.financial_stage === 'blocked' ||
      v.financial_stage === (pay ? 'paid' : accrue ? 'accrued' : record ? 'recorded' : 'scheduled')
    );
  }
  const s = v.split;
  if (
    v.dividend !== null ||
    !object(s) ||
    !decimal(s.ratio) ||
    zero(s.ratio) ||
    !instant(s.effective_at) ||
    !['quantity_before', 'quantity_after', 'cost_before', 'cost_after'].every((k) =>
      nullableDecimal(s[k]),
    ) ||
    !['none', 'unsupported', 'unknown'].includes(s.fractional_status as string) ||
    stages.length !== 1 ||
    stages[0].stage !== 'split' ||
    at(stages[0].effective_at) !== at(s.effective_at) ||
    !['scheduled', 'applied', 'blocked'].includes(v.financial_stage as string)
  )
    return false;
  const applied = stages[0].event_id !== null;
  if (
    !['quantity_before', 'quantity_after', 'cost_before', 'cost_after'].every(
      (k) => (s[k] !== null) === applied,
    )
  )
    return false;
  return (
    v.financial_stage === 'blocked' || v.financial_stage === (applied ? 'applied' : 'scheduled')
  );
}
export class CorporateApiError extends Error {
  constructor(
    public code: string,
    public status = 0,
  ) {
    super(code);
  }
}
export function parseCorporateActions(
  value: unknown,
  account: AccountDetail,
  scope: AccountScope,
): CorporateActionsReport {
  if (
    !object(value) ||
    value.contract !== 'account-corporate-actions/v1' ||
    !accountScopeMatches(account, scope) ||
    value.data_mode !== scope ||
    account.data_mode !== scope ||
    value.account_id !== account.id ||
    value.instrument_id !== account.instrument_id ||
    value.currency !== account.currency ||
    !Number.isSafeInteger(value.account_revision) ||
    (value.account_revision as number) < 0
  )
    throw new CorporateApiError('CORPORATE_RESPONSE_INVALID');
  if (value.account_revision !== account.revision)
    throw new CorporateApiError('CORPORATE_REVISION_CHANGED');
  if (
    !hash(value.account_state_hash) ||
    value.account_state_hash !== account.state_hash ||
    !nullableTime(value.checked_at) ||
    !object(value.coverage) ||
    !['ready', 'blocked', 'unknown'].includes(value.coverage.status as string) ||
    !nullableTime(value.coverage.covered_from) ||
    !nullableTime(value.coverage.covered_through) ||
    !nullableText(value.coverage.reason_code) ||
    (value.coverage.covered_from === null) !== (value.coverage.covered_through === null) ||
    (value.coverage.covered_from !== null &&
      at(value.coverage.covered_from) > at(value.coverage.covered_through)) ||
    (value.coverage.status === 'ready' && value.coverage.covered_from === null) ||
    !(
      value.job === null ||
      (object(value.job) &&
        ['waiting', 'ready', 'blocked'].includes(value.job.status as string) &&
        nullableText(value.job.reason_code) &&
        nullableTime(value.job.last_checked_at) &&
        instant(value.job.next_check_at))
    ) ||
    !object(value.totals) ||
    ![
      'receivables',
      'payables',
      'gross_dividend_accrued',
      'dividend_tax_accrued',
      'net_dividend_paid',
      'dividend_tax_paid',
    ].every((k) => decimal((value.totals as Record<string, unknown>)[k])) ||
    !Array.isArray(value.items) ||
    !value.items.every((item) => validAction(item, account)) ||
    new Set(value.items.map((item) => item.action_id)).size !== value.items.length
  )
    throw new CorporateApiError('CORPORATE_RESPONSE_INVALID');
  const eventIds = value.items.flatMap((item) =>
    item.stages.flatMap((stage) => (stage.event_id === null ? [] : [stage.event_id])),
  );
  if (new Set(eventIds).size !== eventIds.length)
    throw new CorporateApiError('CORPORATE_RESPONSE_INVALID');
  return value as CorporateActionsReport;
}
export function corporateError(error: unknown) {
  if (error instanceof CorporateApiError) {
    if (error.code === 'CORPORATE_REVISION_CHANGED')
      return '账户版本已变化，请先刷新上方账户，再读取公司行动。';
    if (error.code === 'CORPORATE_RESPONSE_INVALID')
      return '公司行动未通过账户、版本或账本校验，未显示不可信金额。';
    if (error.status === 403) return '此范围尚未开放公司行动读取。';
  }
  return '公司行动暂不可读取；未保留旧金额，也未用零或示例替代。';
}
export async function getCorporateActions(
  account: AccountDetail,
  scope: AccountScope,
  signal?: AbortSignal,
) {
  const response = await apiFetch(
    `/api/v1/simulations/accounts/${encodeURIComponent(account.id)}/corporate-actions?scope=${scope}`,
    { cache: 'no-store', signal },
  );
  if (!response.ok) throw new CorporateApiError('CORPORATE_REQUEST_FAILED', response.status);
  return parseCorporateActions(await response.json(), account, scope);
}
