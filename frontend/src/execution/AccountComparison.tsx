import { Component, lazy, Suspense, useState, type ReactNode } from 'react';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { Download, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { HostJournalExportNotice } from '../platform/HostJournalExportNotice';
import {
  getHostJournalRegistration,
  type HostJournalRegistration,
} from '../platform/host-journal-export-registration';
import { useExportReader } from '../platform/use-export-reader';
import { restorePreviewMode } from '../platform/restore-preview-mode';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountScopeMatches } from './accounts-api';
import { decimalText, money } from './account-format';
import { BenchmarkApiError, benchmarkError } from './benchmark-api';
import {
  benchmarkReadIdentity,
  useAccountBenchmarkRead,
  type AccountBenchmarkRead,
} from './account-benchmark-read';
import { pointDate, pointStamp as stamp, returnText } from './comparison-format';
import { comparisonPresetRange } from './comparison-range';
import {
  comparisonError,
  getComparisonExport,
  getComparisonReport,
  getComparisonReports,
  initialComparisonPage,
  type ComparisonRange,
  type ComparisonReport,
  type ComparisonReports,
} from './comparison-api';
import './comparison.css';

const Chart = lazy(() => import('./ComparisonChart'));
type Context = { account: AccountDetail; scope: AccountScope; pairId: string };
const statuses = {
  waiting: '等待后台生成',
  ready: '当前报告可用',
  incomplete: '当前报告不完整',
  pending: '等待后台更新',
  blocked: '当前报告被阻断',
};
function Notice({ children, error = false }: { children: ReactNode; error?: boolean }) {
  return (
    <div className={`sa-notice ${error ? 'sa-error' : ''}`} role={error ? 'alert' : 'status'}>
      {children}
    </div>
  );
}
class ChartBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <Notice error>图表暂不可绘制；摘要、日点和导出仍可查看。</Notice>
    ) : (
      this.props.children
    );
  }
}

function Downloads({
  account,
  scope,
  pairId,
  report,
  range,
}: Context & { report: ComparisonReport; range?: ComparisonRange }) {
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [registration, setRegistration] = useState<HostJournalRegistration | null>(null);
  const reader = useExportReader(
    JSON.stringify([
      scope,
      account.id,
      account.revision,
      account.state_hash,
      account.binding_hash,
      pairId,
      report.report_id,
      report.start_at,
      report.end_at,
      range?.start_at,
      range?.end_at,
    ]),
    !restorePreviewMode,
    () => {
      setPending(null);
      setError(null);
      setRegistration(null);
    },
  );
  async function download(format: 'csv' | 'json') {
    const lease = reader.begin();
    if (lease === null) return;
    setError(null);
    setRegistration(null);
    setPending(format);
    let url: string | undefined;
    try {
      const blob = await getComparisonExport(
        account,
        scope,
        pairId,
        report,
        format,
        range,
        lease.controller.signal,
      );
      if (!reader.current(lease)) return;
      setRegistration(getHostJournalRegistration(blob));
      url = URL.createObjectURL(blob);
      reader.retain(url);
      const link = document.createElement('a');
      link.href = url;
      link.download = `comparison-${report.report_id.slice(0, 12)}-${report.start_at.slice(0, 10)}-${report.end_at.slice(0, 10)}.${format}`;
      document.body.append(link);
      try {
        if (reader.current(lease)) link.click();
      } finally {
        link.remove();
      }
      reader.retire(url);
    } catch (caught) {
      if (url !== undefined) reader.revoke(url);
      if (reader.current(lease)) setError(caught);
    } finally {
      if (reader.finish(lease)) setPending(null);
    }
  }
  return (
    <div className="ac-downloads">
      <div className="sa-actions">
        {(['csv', 'json'] as const).map((format) => (
          <Button
            key={format}
            variant="outline"
            size="small"
            disabled={pending !== null || restorePreviewMode}
            onClick={() => void download(format)}
          >
            <Download size={14} />
            {pending === format ? '准备下载…' : `导出 ${format.toUpperCase()}`}
          </Button>
        ))}
      </div>
      {error !== null && <Notice error>{comparisonError(error)}</Notice>}
      <HostJournalExportNotice registration={!restorePreviewMode ? registration : null} />
    </div>
  );
}

function PointDetails({ report }: { report: ComparisonReport }) {
  const [open, setOpen] = useState(false);
  const [limit, setLimit] = useState(20);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        逐点数据与估值依据 <span>{report.points.length} 个时点</span>
      </summary>
      {open && (
        <>
          <div className="ac-points">
            {report.points.slice(0, limit).map((point) => (
              <article key={point.as_of}>
                <div className="sa-row">
                  <strong>{stamp(point.as_of)}</strong>
                  <span className="sa-muted">
                    {point.kind === 'inception'
                      ? '开户原点'
                      : point.comparable
                        ? '证据完整'
                        : '缺失 / 不可比'}
                  </span>
                </div>
                <div className="ac-point-values">
                  <span>策略 NAV {decimalText(point.strategy.nav, 4)}</span>
                  <span>基准 NAV {decimalText(point.benchmark.nav, 4)}</span>
                </div>
                {point.reasons.length > 0 && (
                  <p className="sa-warning ac-codes">{point.reasons.join(' · ')}</p>
                )}
                <details>
                  <summary>查看此点的权益与固定引用</summary>
                  <dl className="sa-details">
                    {(['strategy', 'benchmark'] as const).map((role) => (
                      <div key={role}>
                        <dt>{role === 'strategy' ? '策略' : '基准'}</dt>
                        <dd>
                          权益 {money(point[role].equity)} {report.currency} · {point[role].status}
                          <br />
                          {point[role].valuation_report_id ?? '开户原点 / 尚无估值引用'}
                          <br />
                          {point[role].account_revision !== null &&
                            `账户版本 r${point[role].account_revision}`}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </details>
              </article>
            ))}
          </div>
          {limit < report.points.length && (
            <Button variant="outline" size="small" onClick={() => setLimit((value) => value + 20)}>
              再显示 20 个时点
            </Button>
          )}
        </>
      )}
    </details>
  );
}

function ReportView({
  report,
  range,
  ...context
}: Context & { report: ComparisonReport; range?: ComparisonRange }) {
  const { strategy, benchmark } = report.summary;
  const gaps = report.summary.point_count - report.summary.comparable_points;
  return (
    <div
      className="ac-report"
      data-report-id={report.report_id}
      data-range-start={report.start_at}
      data-range-end={report.end_at}
    >
      <p className="ac-range-label">
        {stamp(report.start_at)} <span>—</span> {stamp(report.end_at)}
      </p>
      <dl className="ac-returns">
        <div className="ac-strategy-return">
          <dt>策略区间收益</dt>
          <dd>{returnText(strategy.period_return)}</dd>
          <p>期初至期末 NAV 变化</p>
        </div>
        <div>
          <dt>买入持有基准</dt>
          <dd>{returnText(benchmark.period_return)}</dd>
          <p>独立账户 · 同一区间</p>
        </div>
        <div>
          <dt>
            收益差 <span>百分点</span>
          </dt>
          <dd>{returnText(report.summary.excess_return, ' pp')}</dd>
          <p>策略收益 − 基准收益</p>
        </div>
      </dl>
      {report.status === 'incomplete' && (
        <div className="ac-warning" role="status">
          <strong>区间证据不完整{gaps > 0 ? ` · ${gaps} 个时点不可比` : ''}</strong>
          <p>
            缺失处保留断线，不补零、不连接。区间收益仅在两个端点可比且期初 NAV
            非零时计算；不代表中间日点完整。
          </p>
        </div>
      )}
      <div className="sa-row ac-chart-heading">
        <h3>
          账户净值 <span>NAV</span>
        </h3>
        <div className="ac-legend">
          <span>
            <i />
            策略
          </span>
          <span>
            <i />
            买入持有基准
          </span>
        </div>
      </div>
      <ChartBoundary>
        <Suspense
          fallback={<div className="comparison-chart ac-chart-loading">正在绘制固定报告…</div>}
        >
          <Chart report={report} />
        </Suspense>
      </ChartBoundary>
      <p className="ac-chart-caption">
        NAV = 当日权益 / 各自初始资金 · 开户为 1 · 切换区间不重新归一化
      </p>
      <dl className="ac-ending">
        {(
          [
            ['策略', strategy],
            ['基准', benchmark],
          ] as const
        ).map(([label, side]) => (
          <div key={label}>
            <dt>
              {label}期末权益 <span>{report.currency}</span>
            </dt>
            <dd>{money(side.end_equity)}</dd>
            <p>
              期末 NAV {decimalText(side.end_nav, 4)} · 自开户累计{' '}
              {returnText(side.cumulative_return)}
            </p>
          </div>
        ))}
      </dl>
      <div className="ac-detail-stack">
        <details>
          <summary>
            费用与现金分红 <span>已计入权益，不重复扣减</span>
          </summary>
          <div className="ac-table-scroll">
            <table className="ac-cost-table">
              <thead>
                <tr>
                  <th>核算口径 · {report.currency}</th>
                  <th>策略</th>
                  <th>基准</th>
                </tr>
              </thead>
              <tbody>
                {(
                  [
                    ['区间交易费用', 'period_fees'],
                    ['累计交易费用', 'cumulative_fees'],
                    ['区间净分红入账', 'period_dividend_net_paid'],
                    ['累计净分红入账', 'cumulative_dividend_net_paid'],
                    ['区间分红税', 'period_dividend_tax_paid'],
                    ['累计分红税', 'cumulative_dividend_tax_paid'],
                  ] as const
                ).map(([label, key]) => (
                  <tr key={key}>
                    <th>{label}</th>
                    <td>{money(strategy[key])}</td>
                    <td>{money(benchmark[key])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="sa-muted">
            区间金额为两个端点累计值之差；累计从开户算起。分红留现金，不自动再投资。
          </p>
        </details>
        <PointDetails key={`${report.start_at}:${report.end_at}`} report={report} />
        <details>
          <summary>
            报告版本与计算口径 <span>不可变快照</span>
          </summary>
          <dl className="sa-details">
            <div>
              <dt>固定报告</dt>
              <dd>{report.report_id}</dd>
            </div>
            <div>
              <dt>独立配对</dt>
              <dd>{report.pair_id}</dd>
            </div>
            <div>
              <dt>获知截止</dt>
              <dd>{stamp(report.known_at)}</dd>
            </div>
            <div>
              <dt>首次发布</dt>
              <dd>{stamp(report.published_at)}</dd>
            </div>
            <div>
              <dt>完整点数</dt>
              <dd>
                {report.summary.comparable_points} / {report.summary.point_count}
              </dd>
            </div>
          </dl>
          <p className="sa-muted">
            区间收益 = 期末 NAV / 期初 NAV −
            1；收益差是百分点差，不是相对比率。当前现金、历史回测、其他币种不拼入此报告。衍生导出与本页使用同一报告、点集与区间，底层账本不在导出范围内。
          </p>
          {report.reasons.length > 0 && (
            <p className="ac-codes sa-warning">{report.reasons.join(' · ')}</p>
          )}
        </details>
      </div>
      <div className="sa-row ac-export-row">
        <p className="sa-muted">
          固定报告 {report.report_id.slice(0, 12)}… · {report.currency}
        </p>
        <Downloads
          key={`${report.report_id}:${report.start_at}:${report.end_at}`}
          report={report}
          range={range}
          {...context}
        />
      </div>
    </div>
  );
}

function RangeReport({ full, ...context }: Context & { full: ComparisonReport }) {
  const [range, setRange] = useState<ComparisonRange | undefined>();
  const [draftStart, setDraftStart] = useState(full.start_at);
  const [draftEnd, setDraftEnd] = useState(full.end_at);
  const query = useQuery({
    queryKey: [
      'service',
      'comparison-range',
      context.scope,
      context.account.id,
      context.pairId,
      full.report_id,
      range,
    ],
    queryFn: ({ signal }) =>
      getComparisonReport(
        context.account,
        context.scope,
        context.pairId,
        full.report_id,
        range,
        signal,
        full,
      ),
    enabled: range !== undefined,
    retry: false,
    staleTime: Infinity,
  });
  function select(next: ComparisonRange | undefined) {
    setRange(next);
    setDraftStart(next?.start_at ?? full.start_at);
    setDraftEnd(next?.end_at ?? full.end_at);
  }
  const startIndex = full.points.findIndex((point) => point.as_of === draftStart);
  const endIndex = full.points.findIndex((point) => point.as_of === draftEnd);
  const invalid = startIndex < 0 || endIndex < startIndex;
  return (
    <>
      <div className="ac-range-tools">
        <div className="ac-presets" role="group" aria-label="收益区间">
          <Button
            variant="ghost"
            size="small"
            aria-pressed={!range}
            onClick={() => select(undefined)}
          >
            全部
          </Button>
          {([30, 90] as const).map((days) => {
            const preset = comparisonPresetRange(full, days);
            return (
              <Button
                key={days}
                variant="ghost"
                size="small"
                disabled={!preset}
                aria-pressed={
                  !!preset && range?.start_at === preset.start_at && range.end_at === preset.end_at
                }
                onClick={() => select(preset)}
              >
                近 {days} 日
              </Button>
            );
          })}
        </div>
        <span className="sa-muted">日历日筛选 · 实际起止以已有时点为准</span>
      </div>
      <details className="ac-custom-range">
        <summary>自定义区间</summary>
        <div className="ac-date-inputs">
          <label>
            起点
            <select
              aria-label="收益区间起点"
              value={draftStart}
              onChange={(event) => setDraftStart(event.target.value)}
            >
              {full.points.map((point) => (
                <option key={point.as_of} value={point.as_of}>
                  {stamp(point.as_of)}
                  {point.kind === 'inception' ? ' · 开户' : !point.comparable ? ' · 不可比' : ''}
                </option>
              ))}
            </select>
          </label>
          <label>
            终点
            <select
              aria-label="收益区间终点"
              value={draftEnd}
              onChange={(event) => setDraftEnd(event.target.value)}
            >
              {full.points.map((point) => (
                <option key={point.as_of} value={point.as_of}>
                  {stamp(point.as_of)}
                  {!point.comparable ? ' · 不可比' : ''}
                </option>
              ))}
            </select>
          </label>
          <Button
            size="small"
            variant="outline"
            disabled={invalid}
            onClick={() =>
              select(
                draftStart === full.start_at && draftEnd === full.end_at
                  ? undefined
                  : { start_at: draftStart, end_at: draftEnd },
              )
            }
          >
            应用区间
          </Button>
        </div>
        {invalid && <p className="sa-warning">终点不能早于起点。</p>}
      </details>
      {range && query.isPending ? (
        <Notice>正在读取所选区间；旧摘要与导出已清空…</Notice>
      ) : range && query.isError ? (
        <Notice error>
          {comparisonError(query.error)}
          <Button size="small" variant="outline" onClick={() => void query.refetch()}>
            重试区间
          </Button>
        </Notice>
      ) : (
        <ReportView
          key={`${range?.start_at ?? full.start_at}:${range?.end_at ?? full.end_at}`}
          report={range ? query.data! : full}
          range={range}
          {...context}
        />
      )}
    </>
  );
}

function SelectedReport({ reportId, ...context }: Context & { reportId: string }) {
  const query = useQuery({
    queryKey: [
      'service',
      'comparison-detail',
      context.scope,
      context.account.id,
      context.pairId,
      reportId,
    ],
    queryFn: ({ signal }) =>
      getComparisonReport(
        context.account,
        context.scope,
        context.pairId,
        reportId,
        undefined,
        signal,
      ),
    retry: false,
    staleTime: Infinity,
  });
  if (query.isPending) return <Notice>正在核验固定报告…</Notice>;
  if (query.isError)
    return (
      <Notice error>
        {comparisonError(query.error)}
        <Button size="small" variant="outline" onClick={() => void query.refetch()}>
          重试固定报告
        </Button>
      </Notice>
    );
  return <RangeReport key={reportId} full={query.data} {...context} />;
}

function JobState({ data }: { data: ComparisonReports }) {
  return (
    <div className="ac-job">
      <span className="sa-status">{statuses[data.current_status]}</span>
      <span className="sa-muted">后台最近检查 {stamp(data.job?.last_checked_at ?? null)}</span>
      {data.current_report_id === null && (
        <p className="sa-muted">
          暂无可作为当前结果的报告；不会自动沿用旧收益。历史固定报告仍可在下方主动查看。
        </p>
      )}
      {data.job?.reason_code && <p className="ac-codes sa-muted">{data.job.reason_code}</p>}
    </div>
  );
}

function PairReports(context: Context & { generation: number | string; readVersion: number }) {
  const [selected, setSelected] = useState<string | null>(null);
  const query = useInfiniteQuery({
    queryKey: [
      'service',
      'comparison-history',
      context.scope,
      context.account.id,
      context.account.revision,
      context.account.state_hash,
      context.pairId,
      context.readVersion,
      context.generation,
    ],
    initialPageParam: initialComparisonPage,
    queryFn: ({ pageParam, signal }) =>
      getComparisonReports(context.account, context.scope, context.pairId, pageParam, signal),
    getNextPageParam: (last, pages, lastParam) =>
      last.has_more
        ? {
            cursor: last.next_cursor,
            latest: pages[0].latest_report_id,
            reports: pages.flatMap((page) => page.items.map((report) => report.report_id)),
            cursors: [...lastParam.cursors, ...(lastParam.cursor ? [lastParam.cursor] : [])],
          }
        : undefined,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  if (query.isPending) return <Notice>正在读取当前报告与历史版本…</Notice>;
  if (query.isError && !query.data) return <Notice error>{comparisonError(query.error)}</Notice>;
  const head = query.data!.pages[0];
  const reports = query.data!.pages.flatMap((page) => page.items);
  const reportId = selected ?? head.current_report_id;
  return (
    <>
      <JobState data={head} />
      {reportId && (
        <>
          <div className="sa-row ac-selection">
            <strong>{selected !== null ? '历史固定报告 · 非当前结果' : '当前固定报告'}</strong>
            {selected !== null && (
              <Button variant="ghost" size="small" onClick={() => setSelected(null)}>
                返回当前结果
              </Button>
            )}
          </div>
          <SelectedReport
            key={`${selected === null ? 'current' : 'history'}:${reportId}`}
            reportId={reportId}
            {...context}
          />
        </>
      )}
      <details className="ac-history">
        <summary>
          历史固定报告 <span>{reports.length} 个已载入版本</span>
        </summary>
        <p className="sa-muted">
          点击历史版本打开其完整区间。最新发表不一定是当前选用版本；历史查看不会替换后台当前状态，也不会刷新来源。
        </p>
        <div className="ac-history-list">
          {reports.map((report) => (
            <button
              key={report.report_id}
              type="button"
              aria-pressed={selected === report.report_id}
              onClick={() => setSelected(report.report_id)}
            >
              <span>
                {pointDate(report.start_at)} — {pointDate(report.end_at)}{' '}
                <small>{report.status === 'complete' ? '完整' : '不完整'}</small>
              </span>
              <span>
                {report.report_id.slice(0, 12)}… · 发布 {stamp(report.published_at)}
                {head.current_report_id === report.report_id ? ' · 当前选用' : ''}
                {head.latest_report_id === report.report_id ? ' · 最新发表' : ''}
              </span>
            </button>
          ))}
        </div>
        {reports.length === 0 && <p className="sa-muted">尚无已发表报告。</p>}
        {query.isFetchNextPageError && (
          <Notice error>历史下一页未通过校验；已选报告保持不变。</Notice>
        )}
        {query.hasNextPage && (
          <Button
            variant="outline"
            size="small"
            disabled={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            {query.isFetchingNextPage ? '正在读取更多…' : '加载更多历史报告'}
          </Button>
        )}
      </details>
      <p className="ac-footer-note">
        仅展示后台已生成的固定报告；读取与导出不触发估值。最近检查时间不代表后台当前在线。
      </p>
    </>
  );
}

type AccountComparisonProps = {
  account: AccountDetail;
  scope: AccountScope;
  readVersion?: number;
  benchmarkRead?: AccountBenchmarkRead;
};

function AccountComparisonView({
  account,
  scope,
  readVersion = 0,
  benchmarkRead,
}: AccountComparisonProps & { benchmarkRead: AccountBenchmarkRead }) {
  const { query: pair, generation, refresh } = benchmarkRead;
  const mismatched =
    !accountScopeMatches(account, scope) ||
    benchmarkRead.identity !== benchmarkReadIdentity(account, scope, readVersion);
  return (
    <section className="panel sa-section ac-section" aria-label="收益与基准">
      <div className="sa-row ac-heading">
        <div>
          <p className="sa-eyebrow">PERFORMANCE / FIXED REPORT</p>
          <h2>收益与基准</h2>
          <p className="sa-muted">同一时段，独立核算 · {account.currency}</p>
        </div>
        <Button
          className="sa-read-refresh"
          variant="outline"
          size="small"
          disabled={pair.isFetching || mismatched}
          onClick={refresh}
        >
          <RefreshCw size={14} />
          刷新收益报告
        </Button>
      </div>
      {mismatched ? (
        <Notice error>{benchmarkError(new BenchmarkApiError('BENCHMARK_RESPONSE_INVALID'))}</Notice>
      ) : pair.isPending || pair.isFetching ? (
        <Notice>正在核验账户与独立基准配对…</Notice>
      ) : pair.isError ? (
        <Notice error>{benchmarkError(pair.error)}</Notice>
      ) : pair.data?.status === 'not_configured' ? (
        <Notice>此账户创建时未配置独立基准，不回填历史配对或补造比较收益。</Notice>
      ) : pair.data?.status === 'linked' && pair.data.pair.plan === null ? (
        <Notice>
          独立基准尚未开始，暂无可显示的比较收益；待正常启用并生成固定报告后重新读取。
        </Notice>
      ) : pair.data ? (
        <PairReports
          key={`${scope}:${account.id}:${account.revision}:${account.state_hash}:${readVersion}:${generation}`}
          account={account}
          scope={scope}
          pairId={pair.data.pair.id}
          generation={generation}
          readVersion={readVersion}
        />
      ) : null}
    </section>
  );
}

function StandaloneAccountComparison(props: AccountComparisonProps) {
  const benchmarkRead = useAccountBenchmarkRead(
    props.account,
    props.scope,
    props.readVersion ?? 0,
    accountScopeMatches(props.account, props.scope),
  );
  return <AccountComparisonView {...props} benchmarkRead={benchmarkRead} />;
}

export function AccountComparison(props: AccountComparisonProps) {
  return props.benchmarkRead ? (
    <AccountComparisonView {...props} benchmarkRead={props.benchmarkRead} />
  ) : (
    <StandaloneAccountComparison {...props} />
  );
}
