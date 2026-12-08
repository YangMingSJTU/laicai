import { apiFetch } from '../platform/api-fetch';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountScopeMatches } from './accounts-api';

export type ValuationReport = {
  report_id: string;
  contract: 'account-valuation/v1';
  account_id: string;
  instrument_id: string;
  currency: string;
  data_mode: AccountScope;
  account_revision: number;
  account_state_hash: string;
  binding_hash: string;
  as_of: string;
  known_at: string;
  published_at: string;
  status: 'complete' | 'incomplete';
  components: {
    cash: string;
    frozen_cash: string;
    available_cash: string;
    fees: string;
    held_market_value: string | null;
    receivables: string;
    payables: string;
    equity: string | null;
  };
  positions: {
    instrument_id: string;
    quantity: string;
    cost: string;
    unit_price: string | null;
    market_value: string | null;
    source_ref: string | null;
  }[];
  sources: {
    instrument_id: string;
    source_id: string;
    snapshot_id: string;
    bar_id: string;
    price_as_of: string;
    available_at: string;
    recorded_at: string;
    input_hash: string;
  }[];
  reasons: { code: string; message: string; instrument_id: string | null }[];
};
export type ValuationReports = {
  account_id: string;
  instrument_id: string;
  data_mode: AccountScope;
  currency: string;
  current_revision: number;
  latest_report_id: string | null;
  has_more: boolean;
  next_cursor: string | null;
  items: ValuationReport[];
  job: {
    status: 'waiting' | 'ready' | 'incomplete' | 'blocked';
    reason_code: string | null;
    last_checked_at: string | null;
    next_check_at: string | null;
  } | null;
};
export type ValuationPage = {
  cursor: string | null;
  latest: string | null;
  reports: string[];
  cursors: string[];
};
export const initialValuationPage: ValuationPage = {
  cursor: null,
  latest: null,
  reports: [],
  cursors: [],
};
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const text = (v: unknown): v is string => typeof v === 'string' && v.length > 0;
const hash = (v: unknown): v is string => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v);
const count = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const decimal = (v: unknown): v is string =>
  typeof v === 'string' && /^(?:0|[1-9]\d*)(?:\.\d+)?$/.test(v) && Number.isFinite(Number(v));
const signed = (v: unknown): v is string =>
  typeof v === 'string' && /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/.test(v) && Number.isFinite(Number(v));
const instant = (v: unknown): v is string =>
  typeof v === 'string' &&
  /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(v) &&
  Number.isFinite(Date.parse(v)) &&
  new Date(Date.parse(v)).toISOString().slice(0, 19) === v.slice(0, 19);
// Compare receipt microseconds exactly, not Date's truncated milliseconds.
const at = (value: unknown) => {
  const v = value as string;
  return (
    BigInt(Date.parse(`${v.slice(0, 19)}Z`)) * 1000n +
    BigInt((v.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0'))
  );
};
const nullableText = (v: unknown) => v === null || text(v);
const nullableTime = (v: unknown) => v === null || instant(v);
const nullableDecimal = (v: unknown) => v === null || decimal(v);
function validReport(
  v: unknown,
  account: AccountDetail,
  scope: AccountScope,
  revision: number,
): v is ValuationReport {
  if (
    !object(v) ||
    !hash(v.report_id) ||
    v.contract !== 'account-valuation/v1' ||
    v.account_id !== account.id ||
    v.instrument_id !== account.instrument_id ||
    v.currency !== account.currency ||
    !accountScopeMatches(account, scope) ||
    v.data_mode !== scope ||
    !count(v.account_revision) ||
    v.account_revision > revision ||
    !hash(v.account_state_hash) ||
    !hash(v.binding_hash) ||
    v.binding_hash !== account.binding_hash ||
    !['as_of', 'known_at', 'published_at'].every((k) => instant(v[k])) ||
    at(v.as_of) > at(v.known_at) ||
    at(v.known_at) > at(v.published_at) ||
    !object(v.components) ||
    !['cash', 'frozen_cash', 'available_cash', 'fees', 'receivables', 'payables'].every((k) =>
      decimal((v.components as Record<string, unknown>)[k]),
    ) ||
    !nullableDecimal(v.components.held_market_value) ||
    !(v.components.equity === null || signed(v.components.equity)) ||
    !Array.isArray(v.reasons) ||
    !v.reasons.every(
      (r) =>
        object(r) &&
        text(r.code) &&
        text(r.message) &&
        (r.instrument_id === null || r.instrument_id === account.instrument_id),
    ) ||
    !Array.isArray(v.sources) ||
    !v.sources.every(
      (s) =>
        object(s) &&
        s.instrument_id === account.instrument_id &&
        text(s.source_id) &&
        ['snapshot_id', 'bar_id', 'input_hash'].every((k) => hash(s[k])) &&
        ['price_as_of', 'available_at', 'recorded_at'].every((k) => instant(s[k])) &&
        at(s.price_as_of) <= at(v.as_of) &&
        at(s.price_as_of) <= at(s.available_at) &&
        at(s.available_at) <= at(s.recorded_at) &&
        at(s.recorded_at) <= at(v.known_at),
    ) ||
    new Set(v.sources.map((s) => (s as { bar_id: string }).bar_id)).size !== v.sources.length ||
    !Array.isArray(v.positions) ||
    !v.positions.every(
      (p) =>
        object(p) &&
        p.instrument_id === account.instrument_id &&
        decimal(p.quantity) &&
        decimal(p.cost) &&
        nullableDecimal(p.unit_price) &&
        nullableDecimal(p.market_value) &&
        nullableText(p.source_ref) &&
        (p.unit_price === null || p.source_ref !== null) &&
        (p.market_value === null || p.unit_price !== null) &&
        (p.source_ref === null ||
          (v.sources as ValuationReport['sources']).some(
            (s) => s.bar_id === p.source_ref && s.instrument_id === p.instrument_id,
          )),
    ) ||
    new Set(v.positions.map((p) => (p as { instrument_id: string }).instrument_id)).size !==
      v.positions.length
  )
    return false;
  if (v.account_revision === account.revision && v.account_state_hash !== account.state_hash)
    return false;
  if (v.status === 'complete')
    return (
      v.reasons.length === 0 &&
      v.components.held_market_value !== null &&
      v.components.equity !== null &&
      v.positions.every(
        (p) =>
          /^0(?:\.0+)?$/.test(p.quantity as string) ||
          (p.unit_price !== null && p.market_value !== null),
      )
    );
  return (
    v.status === 'incomplete' &&
    v.reasons.length > 0 &&
    v.components.held_market_value === null &&
    v.components.equity === null
  );
}
export class ValuationApiError extends Error {
  constructor(
    public code: string,
    public status = 0,
  ) {
    super(code);
  }
}
export function valuationError(error: unknown) {
  if (error instanceof ValuationApiError) {
    if (error.code === 'VALUATION_ACCOUNT_NEWER')
      return '账户已有更新版本，请先刷新上方账户，再读取对应估值报告。';
    if (error.code === 'VALUATION_RESPONSE_INVALID')
      return '估值报告未通过账户、来源或版本校验，未显示不可信金额。';
    if (error.status === 403) return '此账户不具备读取该范围估值报告的资格。';
  }
  return '估值报告暂不可读取；未保留上次金额，也未用示例或零值替代。';
}
export function parseValuationReports(
  value: unknown,
  account: AccountDetail,
  scope: AccountScope,
  page: ValuationPage = initialValuationPage,
): ValuationReports {
  if (
    !object(value) ||
    value.account_id !== account.id ||
    value.instrument_id !== account.instrument_id ||
    value.currency !== account.currency ||
    value.data_mode !== scope ||
    account.data_mode !== scope ||
    account.instrument_id.startsWith('TEST:') !== (scope === 'fixture') ||
    !count(value.current_revision)
  )
    throw new ValuationApiError('VALUATION_RESPONSE_INVALID');
  if (account.revision === null || value.current_revision > account.revision)
    throw new ValuationApiError('VALUATION_ACCOUNT_NEWER');
  if (
    !(value.latest_report_id === null || hash(value.latest_report_id)) ||
    typeof value.has_more !== 'boolean' ||
    !nullableText(value.next_cursor) ||
    value.has_more !== (value.next_cursor !== null) ||
    !Array.isArray(value.items) ||
    !value.items.every((r) => validReport(r, account, scope, value.current_revision as number)) ||
    new Set(value.items.map((r) => r.report_id)).size !== value.items.length ||
    value.items.some((r) => page.reports.includes(r.report_id)) ||
    (value.has_more && value.items.length === 0) ||
    (value.next_cursor !== null &&
      (value.next_cursor === page.cursor || page.cursors.includes(value.next_cursor as string))) ||
    (page.cursor !== null && value.latest_report_id !== page.latest) ||
    (page.cursor === null &&
      (value.items.length === 0
        ? value.latest_report_id !== null
        : !value.items.some((r) => r.report_id === value.latest_report_id))) ||
    !(
      value.job === null ||
      (object(value.job) &&
        ['waiting', 'ready', 'incomplete', 'blocked'].includes(value.job.status as string) &&
        nullableText(value.job.reason_code) &&
        nullableTime(value.job.last_checked_at) &&
        nullableTime(value.job.next_check_at))
    )
  )
    throw new ValuationApiError('VALUATION_RESPONSE_INVALID');
  return value as ValuationReports;
}
export async function getValuationReports(
  account: AccountDetail,
  scope: AccountScope,
  page: ValuationPage,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ scope, limit: '20' });
  if (page.cursor !== null) params.set('cursor', page.cursor);
  const response = await apiFetch(
    `/api/v1/simulations/accounts/${encodeURIComponent(account.id)}/valuation-reports?${params}`,
    { cache: 'no-store', signal },
  );
  if (!response.ok) throw new ValuationApiError('VALUATION_REQUEST_FAILED', response.status);
  return parseValuationReports(await response.json(), account, scope, page);
}
