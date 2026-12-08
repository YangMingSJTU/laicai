import { apiFetch } from '../platform/api-fetch';
import { attachHostJournalRegistration } from '../platform/host-journal-export-registration';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountScopeMatches } from './accounts-api';

export type ComparisonAccountContext = Pick<
  AccountDetail,
  'id' | 'data_mode' | 'instrument_id' | 'created_at' | 'initial_cash' | 'currency'
>;

export type ComparisonSide = {
  status: 'complete' | 'incomplete' | 'missing' | 'invalid';
  valuation_report_id: string | null;
  account_revision: number | null;
  equity: string | null;
  nav: string | null;
  cumulative_return: string | null;
  fees: string | null;
  dividend_net_paid: string | null;
  dividend_tax_paid: string | null;
  reasons: string[];
};
export type ComparisonPoint = {
  kind: 'inception' | 'valuation';
  as_of: string;
  strategy: ComparisonSide;
  benchmark: ComparisonSide;
  comparable: boolean;
  reasons: string[];
};
export type ComparisonSummarySide = {
  start_equity: string | null;
  end_equity: string | null;
  start_nav: string | null;
  end_nav: string | null;
  cumulative_return: string | null;
  period_return: string | null;
  cumulative_fees: string | null;
  period_fees: string | null;
  cumulative_dividend_net_paid: string | null;
  period_dividend_net_paid: string | null;
  cumulative_dividend_tax_paid: string | null;
  period_dividend_tax_paid: string | null;
  reasons: string[];
};
export type ComparisonSummary = {
  start_at: string;
  end_at: string;
  status: 'complete' | 'incomplete';
  point_count: number;
  comparable_points: number;
  strategy: ComparisonSummarySide;
  benchmark: ComparisonSummarySide;
  excess_return: string | null;
  reasons: string[];
};
export type ComparisonReport = {
  contract: 'account-comparison/v1';
  pair_id: string;
  currency: string;
  data_mode: AccountScope;
  report_id: string;
  start_at: string;
  end_at: string;
  known_at: string;
  published_at: string;
  status: 'complete' | 'incomplete';
  points: ComparisonPoint[];
  summary: ComparisonSummary;
  reasons: string[];
};
export type ComparisonReports = {
  account_id: string;
  pair_id: string;
  data_mode: AccountScope;
  currency: string;
  latest_report_id: string | null;
  current_report_id: string | null;
  current_status: 'waiting' | 'ready' | 'incomplete' | 'blocked' | 'pending';
  items: ComparisonReport[];
  has_more: boolean;
  next_cursor: string | null;
  job: {
    status: 'waiting' | 'ready' | 'incomplete' | 'blocked';
    reason_code: string | null;
    last_checked_at: string | null;
    next_check_at: string | null;
  } | null;
};
export type ComparisonPage = {
  cursor: string | null;
  latest: string | null;
  reports: string[];
  cursors: string[];
};
export type ComparisonRange = { start_at: string; end_at: string };
export const initialComparisonPage: ComparisonPage = {
  cursor: null,
  latest: null,
  reports: [],
  cursors: [],
};

const roles = ['strategy', 'benchmark'] as const;
const amounts = ['equity', 'nav', 'fees', 'dividend_net_paid', 'dividend_tax_paid'] as const;
const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === 'string' && value.length > 0;
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const count = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
const decimal = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value) &&
  Number.isFinite(Number(value));
const signed = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value) &&
  Number.isFinite(Number(value));
const nullableDecimal = (value: unknown) => value === null || decimal(value);
const nullableSigned = (value: unknown) => value === null || signed(value);
const zero = (value: string) => /^-?0(?:\.0+)?$/.test(value);
const normalized = (value: string) => {
  if (zero(value)) return '0';
  return value.includes('.') ? value.replace(/0+$/, '').replace(/\.$/, '') : value;
};
const sameAmount = (left: string | null, right: string | null) =>
  left === null || right === null ? left === right : normalized(left) === normalized(right);
const instant = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]00:00)$/.test(value) &&
  Number.isFinite(Date.parse(value)) &&
  new Date(Date.parse(value)).toISOString().slice(0, 19) === value.slice(0, 19);
const at = (value: string) =>
  BigInt(Date.parse(`${value.slice(0, 19)}Z`)) * 1000n +
  BigInt((value.match(/\.(\d+)/)?.[1] ?? '').padEnd(6, '0'));
const codes = (value: unknown): value is string[] =>
  Array.isArray(value) &&
  value.every((code) => typeof code === 'string' && /^[A-Z][A-Z0-9_]{0,127}$/.test(code)) &&
  new Set(value).size === value.length;
const sameCodes = (left: string[], right: string[]) =>
  left.length === right.length && left.every((code, index) => code === right[index]);
const unique = (values: string[]) => [...new Set(values)];
const cursor = (value: unknown): value is string =>
  typeof value === 'string' && /^[A-Za-z0-9_-]{1,1024}$/.test(value);
const canonical = (value: unknown): string => {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (object(value))
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonical(value[key])}`)
      .join(',')}}`;
  return JSON.stringify(value);
};
export class ComparisonApiError extends Error {
  constructor(
    public code: string,
    public status = 0,
  ) {
    super(code);
  }
}
function invalid(): never {
  throw new ComparisonApiError('COMPARISON_RESPONSE_INVALID');
}
function requireIdentity(account: ComparisonAccountContext, scope: AccountScope, pairId: string) {
  if (
    !accountScopeMatches(account, scope) ||
    !hash(pairId) ||
    !instant(account.created_at) ||
    !decimal(account.initial_cash) ||
    zero(account.initial_cash)
  )
    invalid();
}
function validSide(
  value: unknown,
  point: Record<string, unknown>,
  account: ComparisonAccountContext,
): value is ComparisonSide {
  if (
    !object(value) ||
    !['complete', 'incomplete', 'missing', 'invalid'].includes(value.status as string) ||
    !codes(value.reasons) ||
    !amounts.every((key) => nullableDecimal(value[key])) ||
    !nullableSigned(value.cumulative_return)
  )
    return false;
  if ((value.nav === null) !== (value.cumulative_return === null)) return false;
  if (point.kind === 'inception')
    return (
      value.status === 'complete' &&
      value.valuation_report_id === null &&
      value.account_revision === 0 &&
      value.reasons.length === 0 &&
      sameAmount(value.equity as string | null, account.initial_cash) &&
      sameAmount(value.nav as string | null, '1') &&
      sameAmount(value.cumulative_return as string | null, '0') &&
      ['fees', 'dividend_net_paid', 'dividend_tax_paid'].every((key) =>
        sameAmount(value[key] as string | null, '0'),
      )
    );
  if (value.status === 'missing')
    return (
      value.valuation_report_id === null &&
      value.account_revision === null &&
      value.reasons.length > 0 &&
      [...amounts, 'cumulative_return'].every((key) => value[key] === null)
    );
  if (
    !hash(value.valuation_report_id) ||
    !count(value.account_revision) ||
    !['fees', 'dividend_net_paid', 'dividend_tax_paid'].every((key) => decimal(value[key]))
  )
    return false;
  if (value.status === 'complete')
    return (
      value.reasons.length === 0 &&
      value.equity !== null &&
      (point.comparable === true ? value.nav !== null : value.nav === null)
    );
  return (
    value.reasons.length > 0 &&
    value.nav === null &&
    (value.status !== 'incomplete' || value.equity === null)
  );
}
function validSummary(value: unknown, points: ComparisonPoint[]): value is ComparisonSummary {
  if (
    !object(value) ||
    !instant(value.start_at) ||
    !instant(value.end_at) ||
    !codes(value.reasons) ||
    !count(value.point_count) ||
    !count(value.comparable_points) ||
    !nullableSigned(value.excess_return)
  )
    return false;
  const first = points[0],
    last = points[points.length - 1];
  if (
    at(value.start_at) !== at(first.as_of) ||
    at(value.end_at) !== at(last.as_of) ||
    value.point_count !== points.length ||
    value.comparable_points !== points.filter((point) => point.comparable).length ||
    value.status !== (points.every((point) => point.comparable) ? 'complete' : 'incomplete')
  )
    return false;
  const allReasons = points.flatMap((point) => point.reasons);
  for (const role of roles) {
    const side = value[role],
      start = first[role],
      end = last[role];
    if (!object(side) || !codes(side.reasons) || !nullableSigned(side.period_return)) return false;
    const endpointFields = {
      start_equity: start.equity,
      end_equity: end.equity,
      start_nav: start.nav,
      end_nav: end.nav,
      cumulative_return: end.cumulative_return,
      cumulative_fees: end.fees,
      cumulative_dividend_net_paid: end.dividend_net_paid,
      cumulative_dividend_tax_paid: end.dividend_tax_paid,
    };
    for (const [key, expected] of Object.entries(endpointFields)) {
      if (
        !(key === 'cumulative_return' ? nullableSigned(side[key]) : nullableDecimal(side[key])) ||
        !sameAmount(side[key] as string | null, expected)
      )
        return false;
    }
    const canReturn = start.nav !== null && !zero(start.nav) && end.nav !== null;
    if ((side.period_return !== null) !== canReturn) return false;
    for (const name of ['fees', 'dividend_net_paid', 'dividend_tax_paid'] as const) {
      if (
        !nullableSigned(side[`period_${name}`]) ||
        (side[`period_${name}`] !== null) !== (start[name] !== null && end[name] !== null)
      )
        return false;
    }
    const reasonList = [...start.reasons, ...end.reasons];
    if (start.nav !== null && zero(start.nav)) {
      reasonList.push('RANGE_START_NAV_ZERO');
      allReasons.push('RANGE_START_NAV_ZERO');
    }
    if (!sameCodes(side.reasons, unique(reasonList))) return false;
  }
  const left = value.strategy as ComparisonSummarySide,
    right = value.benchmark as ComparisonSummarySide;
  return (
    (value.excess_return !== null) ===
      (left.period_return !== null && right.period_return !== null) &&
    sameCodes(value.reasons, unique(allReasons))
  );
}
function validateRange(range: ComparisonRange, full: ComparisonReport) {
  if (!instant(range.start_at) || !instant(range.end_at) || at(range.start_at) > at(range.end_at))
    invalid();
  const start = full.points.findIndex((point) => at(point.as_of) === at(range.start_at));
  const end = full.points.findIndex((point) => at(point.as_of) === at(range.end_at));
  if (start < 0 || end < start) throw new ComparisonApiError('COMPARISON_RANGE_INVALID');
  return full.points.slice(start, end + 1);
}
export function parseComparisonReport(
  value: unknown,
  account: ComparisonAccountContext,
  scope: AccountScope,
  pairId: string,
  reportId?: string,
  range?: ComparisonRange,
  fullReport?: ComparisonReport,
): ComparisonReport {
  requireIdentity(account, scope, pairId);
  if (
    !object(value) ||
    value.contract !== 'account-comparison/v1' ||
    value.pair_id !== pairId ||
    value.currency !== account.currency ||
    value.data_mode !== scope ||
    !hash(value.report_id) ||
    (reportId !== undefined && value.report_id !== reportId) ||
    !['start_at', 'end_at', 'known_at', 'published_at'].every((key) => instant(value[key])) ||
    at(value.start_at as string) < at(account.created_at) ||
    at(value.start_at as string) > at(value.end_at as string) ||
    at(value.end_at as string) > at(value.known_at as string) ||
    at(value.known_at as string) > at(value.published_at as string) ||
    !['complete', 'incomplete'].includes(value.status as string) ||
    !codes(value.reasons) ||
    !Array.isArray(value.points) ||
    value.points.length === 0 ||
    value.points.length > 10001
  )
    invalid();
  let previous: bigint | null = null;
  const revisions: Record<string, number> = { strategy: 0, benchmark: 0 };
  for (let index = 0; index < value.points.length; index++) {
    const point: unknown = value.points[index];
    if (
      !object(point) ||
      !['inception', 'valuation'].includes(point.kind as string) ||
      !instant(point.as_of) ||
      typeof point.comparable !== 'boolean' ||
      !codes(point.reasons) ||
      (previous !== null && at(point.as_of) <= previous) ||
      (point.kind === 'inception' &&
        (index !== 0 || at(point.as_of) !== at(account.created_at) || !point.comparable)) ||
      (point.kind === 'valuation' && at(point.as_of) <= at(account.created_at))
    )
      invalid();
    for (const role of roles) {
      const side = point[role];
      if (!validSide(side, point, account)) invalid();
      if (side.account_revision !== null) {
        if (side.account_revision < revisions[role]) invalid();
        revisions[role] = side.account_revision;
      }
      if (
        (point.comparable && (side.status !== 'complete' || side.nav === null)) ||
        (!point.comparable && side.nav !== null) ||
        !side.reasons.every((code) => (point.reasons as string[]).includes(code))
      )
        invalid();
    }
    if (point.comparable !== (point.reasons.length === 0)) invalid();
    previous = at(point.as_of);
  }
  const points = value.points as ComparisonPoint[];
  if (
    at(value.start_at as string) !== at(points[0].as_of) ||
    at(value.end_at as string) !== at(points.at(-1)!.as_of) ||
    !validSummary(value.summary, points) ||
    value.status !== value.summary.status ||
    !sameCodes(value.reasons, value.summary.reasons)
  )
    invalid();
  if (range !== undefined) {
    if (!instant(range.start_at) || !instant(range.end_at))
      throw new ComparisonApiError('COMPARISON_RANGE_INVALID');
    if (
      fullReport === undefined ||
      fullReport.report_id !== value.report_id ||
      fullReport.pair_id !== pairId ||
      at(fullReport.known_at) !== at(value.known_at as string) ||
      at(fullReport.published_at) !== at(value.published_at as string) ||
      at(range.start_at) !== at(value.start_at as string) ||
      at(range.end_at) !== at(value.end_at as string) ||
      canonical(validateRange(range, fullReport)) !== canonical(points)
    )
      throw new ComparisonApiError('COMPARISON_RANGE_INVALID');
  } else if (
    points[0].kind !== 'inception' ||
    points.length < 2 ||
    at(value.start_at as string) !== at(account.created_at)
  )
    invalid();
  return value as ComparisonReport;
}
export function parseComparisonReports(
  value: unknown,
  account: ComparisonAccountContext,
  scope: AccountScope,
  pairId: string,
  page: ComparisonPage = initialComparisonPage,
): ComparisonReports {
  requireIdentity(account, scope, pairId);
  if (
    !object(value) ||
    value.account_id !== account.id ||
    value.pair_id !== pairId ||
    value.currency !== account.currency ||
    value.data_mode !== scope ||
    !(value.latest_report_id === null || hash(value.latest_report_id)) ||
    !(value.current_report_id === null || hash(value.current_report_id)) ||
    !['waiting', 'ready', 'incomplete', 'blocked', 'pending'].includes(
      value.current_status as string,
    ) ||
    typeof value.has_more !== 'boolean' ||
    !(value.next_cursor === null || cursor(value.next_cursor)) ||
    value.has_more !== (value.next_cursor !== null) ||
    !Array.isArray(value.items) ||
    value.items.length > 20 ||
    (value.has_more && value.items.length === 0) ||
    (value.next_cursor !== null &&
      (value.next_cursor === page.cursor || page.cursors.includes(value.next_cursor))) ||
    (page.cursor !== null && value.latest_report_id !== page.latest)
  )
    invalid();
  const reports = value.items.map((report) =>
    parseComparisonReport(report, account, scope, pairId),
  );
  if (
    new Set(reports.map((report) => report.report_id)).size !== reports.length ||
    reports.some((report) => page.reports.includes(report.report_id)) ||
    (value.latest_report_id === null && value.current_report_id !== null) ||
    (page.cursor === null && value.latest_report_id !== (reports[0]?.report_id ?? null)) ||
    ['ready', 'incomplete'].includes(value.current_status as string) !==
      (value.current_report_id !== null)
  )
    invalid();
  const job = value.job;
  if (job === null) {
    if (value.current_status !== 'waiting') invalid();
  } else {
    if (
      !object(job) ||
      !['waiting', 'ready', 'incomplete', 'blocked'].includes(job.status as string) ||
      !(job.reason_code === null || codes([job.reason_code])) ||
      !(job.last_checked_at === null || instant(job.last_checked_at)) ||
      !instant(job.next_check_at) ||
      (['ready', 'incomplete', 'pending'].includes(value.current_status as string) &&
        job.last_checked_at === null) ||
      (job.last_checked_at !== null &&
        (at(job.last_checked_at) < at(account.created_at) ||
          at(job.last_checked_at) > at(job.next_check_at))) ||
      (value.current_status === 'pending'
        ? !['ready', 'incomplete'].includes(job.status as string)
        : job.status !== value.current_status)
    )
      invalid();
    const current = reports.find((report) => report.report_id === value.current_report_id);
    if (
      current &&
      (current.status !== (value.current_status === 'ready' ? 'complete' : 'incomplete') ||
        job.last_checked_at === null ||
        at(current.published_at) > at(job.last_checked_at))
    )
      invalid();
  }
  return value as ComparisonReports;
}
export function comparisonError(error: unknown) {
  if (error instanceof ComparisonApiError) {
    if (error.code === 'COMPARISON_RANGE_INVALID')
      return '区间端点或点集与固定报告不一致，请重新选择已有日期。';
    if (error.code === 'COMPARISON_RESPONSE_INVALID' || error.code === 'COMPARISON_EXPORT_INVALID')
      return '收益报告未通过配对、时点或区间校验，未显示或导出不可信数据。';
    if (error.status === 403) return '此范围尚未开放统一收益与基准比较。';
  }
  return '收益报告暂不可读取；未沿用旧收益，也未用示例曲线或零值替代。';
}
const basePath = (account: ComparisonAccountContext) =>
  `/api/v1/simulations/accounts/${encodeURIComponent(account.id)}/comparison-reports`;
export async function getComparisonReports(
  account: ComparisonAccountContext,
  scope: AccountScope,
  pairId: string,
  page: ComparisonPage = initialComparisonPage,
  signal?: AbortSignal,
) {
  requireIdentity(account, scope, pairId);
  const params = new URLSearchParams({ scope, limit: '20' });
  if (page.cursor !== null) params.set('cursor', page.cursor);
  const response = await apiFetch(`${basePath(account)}?${params}`, { cache: 'no-store', signal });
  if (!response.ok) throw new ComparisonApiError('COMPARISON_REQUEST_FAILED', response.status);
  return parseComparisonReports(await response.json(), account, scope, pairId, page);
}
export async function getComparisonReport(
  account: ComparisonAccountContext,
  scope: AccountScope,
  pairId: string,
  reportId: string,
  range?: ComparisonRange,
  signal?: AbortSignal,
  fullReport?: ComparisonReport,
) {
  requireIdentity(account, scope, pairId);
  if (!hash(reportId)) invalid();
  const params = new URLSearchParams({ scope });
  if (range !== undefined) {
    if (fullReport === undefined || fullReport.report_id !== reportId)
      throw new ComparisonApiError('COMPARISON_RANGE_INVALID');
    validateRange(range, fullReport);
    params.set('start_at', range.start_at);
    params.set('end_at', range.end_at);
  }
  const response = await apiFetch(`${basePath(account)}/${reportId}?${params}`, {
    cache: 'no-store',
    signal,
  });
  if (!response.ok) throw new ComparisonApiError('COMPARISON_REQUEST_FAILED', response.status);
  return parseComparisonReport(
    await response.json(),
    account,
    scope,
    pairId,
    reportId,
    range,
    fullReport,
  );
}
export async function getComparisonExport(
  account: ComparisonAccountContext,
  scope: AccountScope,
  pairId: string,
  report: ComparisonReport,
  format: 'csv' | 'json',
  range?: ComparisonRange,
  signal?: AbortSignal,
): Promise<Blob> {
  const aborted = () => {
    if (signal?.aborted) throw new DOMException('Cancelled comparison export', 'AbortError');
  };
  aborted();
  const selected = range ?? { start_at: report.start_at, end_at: report.end_at };
  parseComparisonReport(report, account, scope, pairId, report.report_id, selected, report);
  if (!['csv', 'json'].includes(format)) throw new ComparisonApiError('COMPARISON_EXPORT_INVALID');
  const params = new URLSearchParams({ scope, format, ...selected });
  const response = await apiFetch(`${basePath(account)}/${report.report_id}/export?${params}`, {
    cache: 'no-store',
    signal,
  });
  if (!response.ok) throw new ComparisonApiError('COMPARISON_REQUEST_FAILED', response.status);
  aborted();
  const reject = (): never => {
    throw new ComparisonApiError('COMPARISON_EXPORT_INVALID');
  };
  if (
    response.headers.get('X-Laicai-Report-Id') !== report.report_id ||
    response.headers.get('X-Laicai-Pair-Id') !== pairId
  )
    reject();
  for (const [header, value] of Object.entries({
    'X-Laicai-Range-Start': selected.start_at,
    'X-Laicai-Range-End': selected.end_at,
    'X-Laicai-Known-At': report.known_at,
    'X-Laicai-Published-At': report.published_at,
  })) {
    const stamp = response.headers.get(header);
    if (!instant(stamp) || at(stamp) !== at(value)) reject();
  }
  const type = response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase();
  if (type !== (format === 'csv' ? 'text/csv' : 'application/json')) reject();
  const bytes = await response.arrayBuffer();
  aborted();
  if (format === 'csv') {
    const prefix = new Uint8Array(bytes);
    if (prefix.length <= 3 || prefix[0] !== 0xef || prefix[1] !== 0xbb || prefix[2] !== 0xbf)
      reject();
  } else {
    let document: unknown;
    try {
      document = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
    } catch {
      reject();
    }
    if (
      !object(document) ||
      document.contract !== 'account-comparison-export/v1' ||
      document.source_contract !== 'account-comparison/v1' ||
      document.export_kind !== 'fixed-report-derivative' ||
      !Array.isArray(document.notes) ||
      !document.notes.every(text)
    )
      reject();
    const { source_contract, export_kind, notes, ...payload } = document as Record<string, unknown>;
    void export_kind;
    void notes;
    payload.contract = source_contract;
    const checked = parseComparisonReport(
      payload,
      account,
      scope,
      pairId,
      report.report_id,
      selected,
      report,
    );
    if (canonical(checked) !== canonical(report)) reject();
  }
  aborted();
  return attachHostJournalRegistration(new Blob([bytes], { type }), response.headers);
}
