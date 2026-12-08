/** Explicit synthetic comparison fixtures for tests, never a runtime fallback. */
import type { AccountDetail } from './accounts-api';
import { accountFixture } from './accounts.test-support';
import { benchmarkService } from './benchmark-test-support';
import type {
  ComparisonPoint,
  ComparisonRange,
  ComparisonReport,
  ComparisonReports,
  ComparisonSide,
  ComparisonSummary,
  ComparisonSummarySide,
} from './comparison-api';

export const comparisonPairId = '1'.repeat(64);
const roles = ['strategy', 'benchmark'] as const;
const unique = (values: string[]) => [...new Set(values)];
// Fixture arithmetic only. Production displays the server's frozen decimal strings.
const fixtureNumber = (value: number) => String(Number(value.toFixed(12)));
export function comparisonSummary(points: ComparisonPoint[]): ComparisonSummary {
  const first = points[0],
    last = points[points.length - 1];
  const reasons = points.flatMap((point) => point.reasons);
  const result = {
    start_at: first.as_of,
    end_at: last.as_of,
    status: points.every((point) => point.comparable) ? 'complete' : 'incomplete',
    point_count: points.length,
    comparable_points: points.filter((point) => point.comparable).length,
  } as ComparisonSummary;
  for (const role of roles) {
    const start = first[role],
      end = last[role];
    const reasonList = [...start.reasons, ...end.reasons];
    if (start.nav !== null && Number(start.nav) === 0) {
      reasonList.push('RANGE_START_NAV_ZERO');
      reasons.push('RANGE_START_NAV_ZERO');
    }
    const side = {
      start_equity: start.equity,
      end_equity: end.equity,
      start_nav: start.nav,
      end_nav: end.nav,
      cumulative_return: end.cumulative_return,
      period_return:
        start.nav !== null && Number(start.nav) > 0 && end.nav !== null
          ? fixtureNumber(Number(end.nav) / Number(start.nav) - 1)
          : null,
      reasons: unique(reasonList),
    } as ComparisonSummarySide;
    for (const field of ['fees', 'dividend_net_paid', 'dividend_tax_paid'] as const) {
      side[`cumulative_${field}`] = end[field];
      side[`period_${field}`] =
        start[field] !== null && end[field] !== null
          ? fixtureNumber(Number(end[field]) - Number(start[field]))
          : null;
    }
    result[role] = side;
  }
  result.excess_return =
    result.strategy.period_return !== null && result.benchmark.period_return !== null
      ? fixtureNumber(
          Number(result.strategy.period_return) - Number(result.benchmark.period_return),
        )
      : null;
  result.reasons = unique(reasons);
  return result;
}
export function comparisonReport(
  account = accountFixture(),
  options: {
    kind?: 'complete' | 'middle_gap' | 'end_gap';
    pairId?: string;
    reportId?: string;
  } = {},
): ComparisonReport {
  const dates = [
    account.created_at,
    '2026-09-21T07:00:00.000001Z',
    '2026-09-22T07:00:00.000001Z',
    '2026-09-23T07:00:00.000001Z',
  ];
  const points: ComparisonPoint[] = dates.map((date, index) => {
    const point = {
      kind: index === 0 ? 'inception' : 'valuation',
      as_of: date,
      comparable: true,
      reasons: [],
    } as unknown as ComparisonPoint;
    for (const role of roles) {
      const nav = (
        role === 'strategy' ? ['1', '1.02', '1.04', '1.06'] : ['1', '1.03', '1.05', '1.08']
      )[index];
      point[role] = {
        status: 'complete',
        valuation_report_id:
          index === 0 ? null : String(index + (role === 'strategy' ? 1 : 5)).repeat(64),
        account_revision: index,
        equity: fixtureNumber(Number(account.initial_cash) * Number(nav)),
        nav,
        cumulative_return: fixtureNumber(Number(nav) - 1),
        fees: String([0, 10, 15, 20][index]),
        dividend_net_paid: index < 2 ? '0' : '180',
        dividend_tax_paid: index < 2 ? '0' : '20',
        reasons: [],
      };
    }
    return point;
  });
  if (options.kind === 'middle_gap' || options.kind === 'end_gap') {
    const point = points[options.kind === 'middle_gap' ? 2 : 3];
    point.comparable = false;
    point.reasons = ['COMPARISON_BENCHMARK_MISSING', 'VALUATION_MISSING'];
    point.strategy.nav = point.strategy.cumulative_return = null;
    point.benchmark = {
      status: 'missing',
      valuation_report_id: null,
      account_revision: null,
      equity: null,
      nav: null,
      cumulative_return: null,
      fees: null,
      dividend_net_paid: null,
      dividend_tax_paid: null,
      reasons: ['VALUATION_MISSING'],
    };
  }
  const summary = comparisonSummary(points);
  return {
    contract: 'account-comparison/v1',
    pair_id: options.pairId ?? comparisonPairId,
    currency: account.currency,
    data_mode: 'fixture',
    report_id: options.reportId ?? 'a'.repeat(64),
    start_at: dates[0],
    end_at: dates[3],
    known_at: '2026-09-23T08:00:00.000001Z',
    published_at: '2026-09-23T08:00:01.000001Z',
    status: summary.status,
    points,
    summary,
    reasons: summary.reasons,
  };
}
export function comparisonRangeReport(
  full: ComparisonReport,
  range: ComparisonRange,
): ComparisonReport {
  const index = (value: string) => full.points.findIndex((point) => point.as_of === value);
  const first = index(range.start_at),
    last = index(range.end_at);
  if (first < 0 || last < first) throw new Error('invalid synthetic range');
  const points = structuredClone(full.points.slice(first, last + 1));
  const summary = comparisonSummary(points);
  return {
    ...structuredClone(full),
    ...range,
    points,
    summary,
    status: summary.status,
    reasons: summary.reasons,
  };
}
export function comparisonHistory(
  account = accountFixture(),
  reports = [comparisonReport(account)],
  options: {
    status?: ComparisonReports['current_status'];
    currentReportId?: string | null;
    latestReportId?: string | null;
    pairId?: string;
    hasMore?: boolean;
    nextCursor?: string | null;
  } = {},
): ComparisonReports {
  const status =
    options.status ??
    (reports.length ? (reports[0].status === 'complete' ? 'ready' : 'incomplete') : 'waiting');
  return {
    account_id: account.id,
    pair_id: options.pairId ?? reports[0]?.pair_id ?? comparisonPairId,
    currency: account.currency,
    data_mode: 'fixture',
    latest_report_id:
      options.latestReportId === undefined
        ? (reports[0]?.report_id ?? null)
        : options.latestReportId,
    current_report_id:
      options.currentReportId === undefined
        ? ['ready', 'incomplete'].includes(status)
          ? (reports[0]?.report_id ?? null)
          : null
        : options.currentReportId,
    current_status: status,
    items: reports,
    has_more: options.hasMore ?? false,
    next_cursor: options.nextCursor ?? null,
    job:
      status === 'waiting'
        ? null
        : {
            status: status === 'pending' ? 'ready' : status,
            reason_code: status === 'blocked' ? 'COMPARISON_EVIDENCE_MISSING' : null,
            last_checked_at: '2026-09-23T09:00:00Z',
            next_check_at: '2026-09-23T09:15:00Z',
          },
  };
}
export function comparisonExportHeaders(report: ComparisonReport, format: 'csv' | 'json') {
  return {
    'Content-Type': format === 'csv' ? 'text/csv; charset=utf-8' : 'application/json',
    'X-Laicai-Report-Id': report.report_id,
    'X-Laicai-Pair-Id': report.pair_id,
    'X-Laicai-Range-Start': report.start_at,
    'X-Laicai-Range-End': report.end_at,
    'X-Laicai-Known-At': report.known_at,
    'X-Laicai-Published-At': report.published_at,
  };
}
export function comparisonExportDocument(report: ComparisonReport) {
  return {
    ...structuredClone(report),
    contract: 'account-comparison-export/v1',
    source_contract: report.contract,
    export_kind: 'fixed-report-derivative',
    notes: ['TEST 合成验收；不是原始行情、账本或可恢复备份。'],
  };
}
export function comparisonService(accounts: AccountDetail[] = [accountFixture()]) {
  const service = benchmarkService(accounts),
    baseFetch = service.fetch;
  const fixtures = accounts.map((account, index) => {
    const report = comparisonReport(account, {
      pairId: index === 0 ? comparisonPairId : (index + 1).toString(16).padStart(64, '0'),
      reportId: index === 0 ? 'a'.repeat(64) : (index + 10).toString(16).padStart(64, '0'),
    });
    const benchmark = service.benchmark.reports.get(account.id);
    if (benchmark?.status === 'linked') benchmark.pair.id = report.pair_id;
    return { account, report };
  });
  const state = {
    histories: new Map(
      fixtures.map(({ account, report }) => [account.id, comparisonHistory(account, [report])]),
    ),
    reports: new Map(fixtures.map(({ report }) => [report.report_id, report])),
    pages: new Map<string, ComparisonReports>(),
    fail: false,
    pending: null as Promise<void> | null,
  };
  service.fetch = async (input, init) => {
    const url = new URL(String(input), 'http://localhost');
    const match =
      /^\/api\/v1\/simulations\/accounts\/([^/]+)\/comparison-reports(?:\/([a-f0-9]{64})(\/export)?)?$/.exec(
        url.pathname,
      );
    if (!match) return baseFetch(input, init);
    service.calls.push({ url: url.toString(), method: init?.method ?? 'GET', body: null });
    const accountId = decodeURIComponent(match[1]),
      history = state.histories.get(accountId);
    let value: unknown = history,
      status = state.fail ? 503 : 200;
    if ((init?.method ?? 'GET') !== 'GET') status = 405;
    if (url.searchParams.get('scope') !== 'fixture') status = 403;
    if (match[2]) {
      const full = state.reports.get(match[2]);
      if (!full || !history || history.pair_id !== full.pair_id) status = 404;
      value = full;
      if (full && url.searchParams.has('start_at')) {
        try {
          value = comparisonRangeReport(full, {
            start_at: url.searchParams.get('start_at')!,
            end_at: url.searchParams.get('end_at')!,
          });
        } catch {
          status = 422;
        }
      }
    } else if (url.searchParams.has('cursor'))
      value = state.pages.get(url.searchParams.get('cursor')!);
    if (value === undefined) status = 404;
    let response: Response;
    if (match[3] && status === 200) {
      const report = value as ComparisonReport,
        format = url.searchParams.get('format') === 'json' ? 'json' : 'csv';
      const body =
        format === 'json'
          ? JSON.stringify(comparisonExportDocument(report))
          : '\ufeffreport_id,point_as_of\r\n' +
            report.points.map((point) => `${report.report_id},${point.as_of}`).join('\r\n');
      response = new Response(body, { headers: comparisonExportHeaders(report, format) });
    } else
      response = new Response(JSON.stringify(value ?? {}), {
        status,
        headers: { 'Content-Type': 'application/json' },
      });
    if (state.pending) await state.pending;
    return response;
  };
  return { ...service, comparison: state };
}
export type { ComparisonSide };
