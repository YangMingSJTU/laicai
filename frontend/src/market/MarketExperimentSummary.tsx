import {
  Component,
  lazy,
  Suspense,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query';
import { ArrowRight, ChevronDown, FlaskConical, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { AccountScope } from '../execution/accounts-api';
import type { AccountTarget } from '../execution/account-links';
import { decimalText, money } from '../execution/account-format';
import { pointStamp, returnText } from '../execution/comparison-format';
import { comparisonPresetRange } from '../execution/comparison-range';
import type { ComparisonRange, ComparisonReport } from '../execution/comparison-api';
import type { StrategyTarget } from '../strategies/strategy-links';
import { useMarketExperimentSelection } from './experiment-selection';
import { RememberedMarketDetails, useMarketDisclosure } from './market-disclosures';
import { useMarketQueryIntent } from './market-query-intents';
import {
  useRemovedMarketFocus as useRemovedFocus,
  useOwnedMarketReader as useOwnedReader,
  useMarketAppendReading as useAppendReading,
} from './market-query-reader';
import {
  marketExperimentKey as rootKey,
  withdrawMarketExperiments as withdraw,
} from './market-experiment-cache';
import {
  getMarketExperimentDirectory,
  getMarketExperimentReports,
  getMarketExperimentSummary,
  MarketExperimentApiError,
  validateMarketExperimentDirectoryPages,
  validateMarketExperimentReportPages,
  type MarketExperimentChoice,
  type MarketExperimentDirectory,
  type MarketExperimentReports,
  type MarketExperimentSummary as ExperimentSummary,
} from './market-experiment-api';
import './market-experiment.css';

const Chart = lazy(() => import('../execution/ComparisonChart'));
const statusLabels = {
  not_configured: '未配置独立基准',
  waiting: '等待固定报告',
  pending: '当前结果待更新',
  blocked: '当前结果被阻断',
  ready: '当前报告可用',
  incomplete: '当前报告不完整',
};
const missingLabels: Record<string, string> = {
  BENCHMARK_NOT_CONFIGURED: '此账户未配置独立买入持有基准，不补造历史比较。',
  COMPARISON_WAITING: '后台尚未生成当前固定报告，不以历史收益或零值代替。',
  COMPARISON_PENDING: '当前双方事实仍待后台更新，不沿用旧报告冒充当前结果。',
  COMPARISON_BLOCKED: '当前报告依据尚未通过核验，历史版本只能主动选择后查看。',
};

function Notice({ children, error = false }: { children: ReactNode; error?: boolean }) {
  return (
    <div className={`me-notice ${error ? 'me-error' : ''}`} role={error ? 'alert' : 'status'}>
      {children}
    </div>
  );
}
function errorText(error: unknown) {
  if (error instanceof MarketExperimentApiError) {
    if (error.code === 'MARKET_EXPERIMENT_ACCOUNT_UNAVAILABLE')
      return '账户入口未能核对，已暂停显示原实验。请重读所选实验，不会自动换账户。';
    if (error.status === 403) return '此范围或实验能力尚未开放，已撤下原实验信息。';
    if (error.status === 404) return '此实验或固定报告已不可读取，未切换到其他账户。';
    if (error.status === 409) return '目录或报告依据已变化，请重新读取；不会混用两次结果。';
    if (error.code === 'MARKET_EXPERIMENT_RESPONSE_INVALID')
      return '实验响应未通过身份、报告或区间校验，已撤下不可信信息。';
  }
  return '实验信息暂不可读取，未保留旧收益或以示例数据替代。';
}
function isWithdrawal(error: unknown): error is MarketExperimentApiError {
  return (
    error instanceof MarketExperimentApiError &&
    (error.status === 403 ||
      error.status === 404 ||
      error.code === 'MARKET_EXPERIMENT_RESPONSE_INVALID')
  );
}
async function guarded<T>(
  client: QueryClient,
  family: readonly unknown[],
  current: readonly unknown[],
  signal: AbortSignal,
  request: () => Promise<T>,
) {
  try {
    const result = await request();
    if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
    return result;
  } catch (error) {
    if (!signal.aborted && isWithdrawal(error)) withdraw(client, family, current, error);
    throw error;
  }
}
class ChartBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <Notice error>净值图暂不可绘制；同份报告的摘要和逐点依据仍可查看。</Notice>
    ) : (
      this.props.children
    );
  }
}

type Props = {
  instrumentId: string;
  scope: AccountScope;
  onStrategy: (target: StrategyTarget) => void;
  onAccount?: (target: AccountTarget) => void;
};

function Directory({
  instrumentId,
  scope,
  includeArchived,
  onArchived,
  selectedId,
  onSelect,
  id,
  toggle,
}: Props & {
  includeArchived: boolean;
  onArchived: (value: boolean) => void;
  selectedId?: string;
  onSelect: (item: MarketExperimentChoice) => void;
  id: string;
  toggle: RefObject<HTMLButtonElement | null>;
}) {
  const retainedFocus = useRemovedFocus(toggle);
  return (
    <div className="me-directory" aria-label="选择注册实验" id={id} ref={retainedFocus}>
      <div className="me-row">
        <p>按原发布与账户明确选择，不按收益排序，也不自动选用最近实验。</p>
        <label className="me-check">
          <input
            type="checkbox"
            checked={includeArchived}
            onChange={(event) => onArchived(event.target.checked)}
          />
          包含已归档实验
        </label>
      </div>
      <DirectoryReader
        key={String(includeArchived)}
        instrumentId={instrumentId}
        scope={scope}
        includeArchived={includeArchived}
        selectedId={selectedId}
        onSelect={onSelect}
        toggle={toggle}
      />
    </div>
  );
}

function DirectoryReader({
  instrumentId,
  scope,
  includeArchived,
  selectedId,
  onSelect,
  toggle,
}: Pick<Props, 'instrumentId' | 'scope'> & {
  includeArchived: boolean;
  selectedId?: string;
  onSelect: (item: MarketExperimentChoice) => void;
  toggle: RefObject<HTMLButtonElement | null>;
}) {
  const client = useQueryClient();
  const reader = useId();
  const [generation, setGeneration] = useState(0);
  const family = rootKey(scope, instrumentId);
  const key = useMemo(
    () => [...rootKey(scope, instrumentId), 'directory', includeArchived, reader, generation],
    [scope, instrumentId, includeArchived, reader, generation],
  );
  useOwnedReader(client, key);
  const query = useInfiniteQuery({
    queryKey: key,
    initialPageParam: { previous: [] } as {
      context?: string;
      cursor?: string;
      previous: MarketExperimentDirectory[];
    },
    queryFn: ({ pageParam, signal }) =>
      guarded(client, family, key, signal, async () => {
        const page = await getMarketExperimentDirectory(
          {
            instrumentId,
            scope,
            includeArchived,
            limit: 20,
            context: pageParam.context,
            cursor: pageParam.cursor,
          },
          signal,
        );
        validateMarketExperimentDirectoryPages([...pageParam.previous, page]);
        return page;
      }),
    getNextPageParam: (last, pages) =>
      last.next_cursor
        ? { context: last.context, cursor: last.next_cursor, previous: pages }
        : undefined,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  const unusable =
    query.isError &&
    (!query.isFetchNextPageError ||
      isWithdrawal(query.error) ||
      (query.error instanceof MarketExperimentApiError && query.error.status === 409));
  const context = query.data ? JSON.stringify([key, query.data.pages[0].context]) : '';
  const appendControl = useRef<HTMLButtonElement>(null);
  const append = useAppendReading({
    control: appendControl,
    context,
    enabled: !unusable,
    pageCount: query.data?.pages.length ?? 0,
    fetching: query.isFetching,
    nextError: query.isFetchNextPageError && !unusable,
    next: !!query.hasNextPage,
    error: query.isError,
    fetchingNow: () => client.getQueryState(key)?.fetchStatus === 'fetching',
  });
  const retainedFocus = useRemovedFocus(toggle);
  return (
    <div
      data-market-layout-pending={
        query.isPending || (query.isFetching && !query.isFetchingNextPage) ? 'true' : undefined
      }
    >
      <Button
        size="small"
        variant="link"
        onClick={() => {
          append.cancel();
          void client.cancelQueries({ queryKey: key, exact: true }, { revert: true });
          setGeneration((value) => value + 1);
        }}
      >
        重读实验目录
      </Button>
      {query.isPending || (query.isFetching && !query.isFetchingNextPage) ? (
        <Notice>正在读取此品种的可见实验…</Notice>
      ) : unusable ? (
        <Notice error>{errorText(query.error)}</Notice>
      ) : items.length ? (
        <div className="me-choices" ref={retainedFocus}>
          {items.map((item) => (
            <button
              type="button"
              key={item.account_id}
              aria-pressed={item.account_id === selectedId}
              onClick={() => onSelect(item)}
            >
              <span>
                <strong>{item.name}</strong>
                <span className="me-choice-version">发布 v{item.release.version}</span>
              </span>
              <small>
                {item.currency} · 开户 {pointStamp(item.created_at)}
                {item.archived && ' · 账户已归档'}
                {item.release_archived && ' · 发布已归档'}
              </small>
              <code>账户 {item.account_id}</code>
            </button>
          ))}
        </div>
      ) : (
        <Notice>
          此品种暂没有可见实验账户。真实模拟尚未开放；行情与固定 MA 观察不等于账户收益。
          <div className="me-empty-actions">
            <Button size="small" variant="outline" disabled title="尚未满足真实模拟数据门槛">
              创建实验（未开放）
            </Button>
            <RememberedMarketDetails
              disclosureKey="experiment.data-gates"
              className="me-data-gates"
            >
              <summary>查看数据门槛与来源</summary>
              <p>
                真实实验须具备获准来源、核验交易日历、完整行动与费用口径，并单独通过模拟许可。
                行情可读、固定 MA 观察或官方分红披露不代表满足账户记账与交易条件。
                当前入口仅供说明，不修改数据许可、账户或后台开关。
              </p>
            </RememberedMarketDetails>
          </div>
        </Notice>
      )}
      {query.isFetchNextPageError && !unusable && (
        <Notice error>
          后续实验目录读取失败，未把已载入项目当作完整目录。{errorText(query.error)}
        </Notice>
      )}
      {!unusable && append.show && (
        <div ref={retainedFocus}>
          <Button
            ref={appendControl}
            data-market-experiment-append="directory"
            size="small"
            variant="outline"
            aria-disabled={query.isFetching || append.completed}
            tabIndex={append.completed ? -1 : undefined}
            onClick={() => append.append(() => query.fetchNextPage())}
          >
            {query.isFetchingNextPage
              ? '正在读取…'
              : append.completed
                ? '已读完本批实验'
                : query.isFetchNextPageError
                  ? '重试本批实验下一页'
                  : '加载更多实验'}
          </Button>
        </div>
      )}
      {!query.isPending && !unusable && (
        <p className="me-caption">
          已载入 {items.length} / {query.data?.pages[0].total_count ?? '—'} 个可见实验
        </p>
      )}
    </div>
  );
}

type Selected = NonNullable<ReturnType<typeof useMarketExperimentSelection>['selection']>;
function Metrics({ data }: { data: ExperimentSummary }) {
  const report = data.report;
  return (
    <>
      <div className="me-report-line">
        <strong>
          {data.report_selection === 'current'
            ? '当前固定报告'
            : report?.report_id === data.current_report_id
              ? '固定所选报告 · 不跟随更新'
              : '固定历史报告 · 非当前结果'}
        </strong>
        <span
          className={`badge ${report?.status === 'incomplete' ? 'me-warning-badge' : 'badge-neutral'}`}
        >
          {report ? (report.status === 'complete' ? '报告完整' : '报告不完整') : '尚无报告'}
        </span>
        <span>后台当前状态：{statusLabels[data.current_status]}</span>
      </div>
      {report ? (
        <p className="me-range" data-range-start={report.start_at} data-range-end={report.end_at}>
          {pointStamp(report.start_at)} <span>—</span> {pointStamp(report.end_at)}
        </p>
      ) : (
        <Notice>{missingLabels[data.missing_reason ?? ''] ?? '暂无可读报告，未补造收益。'}</Notice>
      )}
      <dl className="me-metrics" aria-label="同份固定报告核心指标">
        <div className="me-primary-metric">
          <dt>
            策略期末净值 <span>NAV</span>
          </dt>
          <dd>{decimalText(report?.summary.strategy.end_nav ?? null, 4)}</dd>
          <p>
            区间收益 <strong>{returnText(report?.summary.strategy.period_return ?? null)}</strong>
          </p>
        </div>
        <div>
          <dt>
            买入持有基准 <span>NAV</span>
          </dt>
          <dd>{decimalText(report?.summary.benchmark.end_nav ?? null, 4)}</dd>
          <p>
            区间收益 <strong>{returnText(report?.summary.benchmark.period_return ?? null)}</strong>
          </p>
        </div>
        <div>
          <dt>
            收益差 <span>百分点</span>
          </dt>
          <dd>{returnText(report?.summary.excess_return ?? null, ' pp')}</dd>
          <p>
            策略区间费用{' '}
            <strong>
              {money(report?.summary.strategy.period_fees ?? null)} {data.account.currency}
            </strong>
          </p>
        </div>
        <div>
          <dt>
            策略最大回撤 <span>已保存日点</span>
          </dt>
          <dd>{returnText(data.max_drawdown.strategy).replace(/^\+/, '')}</dd>
          <p>
            基准回撤 <strong>{returnText(data.max_drawdown.benchmark).replace(/^\+/, '')}</strong>
          </p>
        </div>
      </dl>
      {report?.status === 'incomplete' && (
        <Notice>
          区间有缺失或不可比时点，图线保留断点；端点可比不代表中间日点完整，最大回撤不以不完整点集推造。
        </Notice>
      )}
      <p className="me-caption">
        归一净值以各自开户本金为 1；费用与已入账分红已计入权益，不重复扣减。日点回撤不代表盘中回撤。
      </p>
    </>
  );
}

function History({
  selection,
  onSelect,
  toggle,
  enabled,
}: {
  selection: Selected;
  onSelect: (reportId?: string) => void;
  toggle: RefObject<HTMLButtonElement | null>;
  enabled: boolean;
}) {
  const client = useQueryClient();
  const reader = useId();
  const [generation, setGeneration] = useState(0);
  const family = rootKey(selection.scope, selection.instrumentId);
  const key = useMemo(
    () => [
      ...rootKey(selection.scope, selection.instrumentId),
      'reports',
      selection.accountId,
      selection.releaseId,
      selection.includeArchived,
      reader,
      generation,
    ],
    [
      selection.scope,
      selection.instrumentId,
      selection.accountId,
      selection.releaseId,
      selection.includeArchived,
      reader,
      generation,
    ],
  );
  useOwnedReader(client, key, enabled);
  const query = useInfiniteQuery({
    queryKey: key,
    enabled,
    initialPageParam: { previous: [] } as {
      context?: string;
      cursor?: string;
      previous: MarketExperimentReports[];
    },
    queryFn: ({ pageParam, signal }) =>
      guarded(client, family, key, signal, async () => {
        const page = await getMarketExperimentReports(
          { ...selection, limit: 20, context: pageParam.context, cursor: pageParam.cursor },
          signal,
        );
        validateMarketExperimentReportPages([...pageParam.previous, page]);
        return page;
      }),
    getNextPageParam: (last, pages) =>
      last.next_cursor
        ? { context: last.context, cursor: last.next_cursor, previous: pages }
        : undefined,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  const unusable =
    query.isError &&
    (!query.isFetchNextPageError ||
      isWithdrawal(query.error) ||
      (query.error instanceof MarketExperimentApiError && query.error.status === 409));
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  const context = query.data ? JSON.stringify([key, query.data.pages[0].context]) : '';
  const appendControl = useRef<HTMLButtonElement>(null);
  const append = useAppendReading({
    control: appendControl,
    context,
    enabled: enabled && !unusable,
    pageCount: query.data?.pages.length ?? 0,
    fetching: query.isFetching,
    nextError: query.isFetchNextPageError && !unusable,
    next: !!query.hasNextPage,
    error: query.isError,
    fetchingNow: () => client.getQueryState(key)?.fetchStatus === 'fetching',
  });
  const retainedFocus = useRemovedFocus(toggle);
  return (
    <div
      className="me-history"
      aria-label="实验固定报告目录"
      ref={retainedFocus}
      data-market-layout-pending={
        enabled && (query.isPending || (query.isFetching && !query.isFetchingNextPage))
          ? 'true'
          : undefined
      }
    >
      <div className="me-row">
        <h3>固定报告历史</h3>
        <Button
          size="small"
          variant="ghost"
          onClick={() => onSelect()}
          disabled={!selection.reportId}
        >
          查看当前结果
        </Button>
      </div>
      <Button
        variant="link"
        size="small"
        onClick={() => {
          append.cancel();
          void client.cancelQueries({ queryKey: key, exact: true }, { revert: true });
          setGeneration((value) => value + 1);
        }}
      >
        重读报告目录
      </Button>
      <p className="me-caption">历史报告仅供主动查看，最新发表不一定是后台当前选用版本。</p>
      {query.isPending || (query.isFetching && !query.isFetchingNextPage) ? (
        <Notice>正在读取固定报告目录…</Notice>
      ) : unusable ? (
        <Notice error>{errorText(query.error)}</Notice>
      ) : items.length ? (
        <div className="me-report-choices" ref={retainedFocus}>
          {items.map((item) => (
            <button
              type="button"
              key={item.report_id}
              aria-pressed={selection.reportId === item.report_id}
              onClick={() => onSelect(item.report_id)}
            >
              <strong>
                {pointStamp(item.start_at)} — {pointStamp(item.end_at)}
              </strong>
              <span>
                {item.status === 'complete' ? '完整' : '不完整'} · 报告{' '}
                {item.report_id.slice(0, 12)}… · 发表 {pointStamp(item.published_at)}
              </span>
            </button>
          ))}
        </div>
      ) : (
        <p className="me-caption">尚无已发表固定报告。</p>
      )}
      {query.isFetchNextPageError && !unusable && (
        <Notice error>后续报告目录读取失败，未将首屏当作全部历史。</Notice>
      )}
      {!unusable && append.show && (
        <div ref={retainedFocus}>
          <Button
            ref={appendControl}
            data-market-experiment-append="reports"
            size="small"
            variant="outline"
            aria-disabled={query.isFetching || append.completed}
            tabIndex={append.completed ? -1 : undefined}
            onClick={() => append.append(() => query.fetchNextPage())}
          >
            {query.isFetchingNextPage
              ? '正在读取…'
              : append.completed
                ? '已读完本批报告'
                : query.isFetchNextPageError
                  ? '重试本批报告下一页'
                  : '加载更多报告'}
          </Button>
        </div>
      )}
      {!query.isPending && !unusable && (
        <p className="me-caption">
          已载入 {items.length} / {query.data?.pages[0].total_count ?? '—'} 份报告
        </p>
      )}
    </div>
  );
}

function RangeTools({
  report,
  range,
  onRange,
}: {
  report: ComparisonReport;
  range?: ComparisonRange;
  onRange: (range?: ComparisonRange) => void;
}) {
  const [start, setStart] = useState(range?.start_at ?? report.start_at);
  const [end, setEnd] = useState(range?.end_at ?? report.end_at);
  const valid =
    report.points.some((point) => point.as_of === start) &&
    report.points.some((point) => point.as_of === end) &&
    report.points.findIndex((point) => point.as_of === start) <=
      report.points.findIndex((point) => point.as_of === end);
  return (
    <div className="me-range-tools" aria-label="固定报告区间">
      <div className="me-row">
        <h3>报告区间</h3>
        <div className="segmented" role="group" aria-label="实验报告区间">
          <button
            type="button"
            aria-pressed={!range}
            className={!range ? 'selected' : ''}
            onClick={() => onRange()}
          >
            完整区间
          </button>
          {([30, 90] as const).map((days) => (
            <button
              type="button"
              key={days}
              onClick={() => onRange(comparisonPresetRange(report, days))}
            >
              近 {days} 日
            </button>
          ))}
        </div>
      </div>
      <div className="me-custom-range">
        <label>
          起始已有时点
          <select
            aria-label="实验区间起点"
            value={start}
            onChange={(event) => setStart(event.target.value)}
          >
            {report.points.map((point) => (
              <option key={point.as_of} value={point.as_of}>
                {pointStamp(point.as_of)}
              </option>
            ))}
          </select>
        </label>
        <label>
          结束已有时点
          <select
            aria-label="实验区间终点"
            value={end}
            onChange={(event) => setEnd(event.target.value)}
          >
            {report.points.map((point) => (
              <option key={point.as_of} value={point.as_of}>
                {pointStamp(point.as_of)}
              </option>
            ))}
          </select>
        </label>
        <Button
          size="small"
          variant="outline"
          disabled={!valid}
          onClick={() => onRange({ start_at: start, end_at: end })}
        >
          应用已有时点
        </Button>
      </div>
      {!valid && (
        <p role="status" className="me-caption">
          起点不可晚于终点。
        </p>
      )}
      <p className="me-caption">
        区间仅选择原报告已有精确时点；摘要与图表一起读取，不在浏览器重算收益。
      </p>
    </div>
  );
}

function PointDetails({ report, active }: { report: ComparisonReport; active: boolean }) {
  const [open, setOpen] = useMarketDisclosure(`experiment.report-points:${report.report_id}`);
  const [limit, setLimit] = useState(20);
  const summary = useRef<HTMLElement>(null);
  const retainedFocus = useRemovedFocus(summary);
  const appendControl = useRef<HTMLButtonElement>(null);
  const append = useAppendReading({
    control: appendControl,
    context: JSON.stringify([report.report_id, report.start_at, report.end_at]),
    enabled: open && active,
    pageCount: Math.min(limit, report.points.length),
    fetching: false,
    nextError: false,
    next: limit < report.points.length,
    error: false,
    fetchingNow: () => false,
  });
  return (
    <details
      className="me-point-details"
      open={open}
      onToggle={(event) => {
        const next = event.currentTarget.open;
        if (!next) append.cancel();
        setOpen(next);
      }}
    >
      <summary ref={summary}>逐点净值与缺项依据 · {report.points.length} 个时点</summary>
      {open && (
        <div ref={retainedFocus}>
          <ol>
            {report.points.slice(0, limit).map((point) => (
              <li key={point.as_of}>
                <strong>{pointStamp(point.as_of)}</strong>
                <span>
                  {point.kind === 'inception'
                    ? '开户本金原点，非成交'
                    : point.comparable
                      ? '可比时点'
                      : '缺失 / 不可比'}
                </span>
                <p>
                  策略 NAV {decimalText(point.strategy.nav, 4)} · 基准 NAV{' '}
                  {decimalText(point.benchmark.nav, 4)}
                </p>
                {point.reasons.length > 0 && <code>{point.reasons.join(' · ')}</code>}
              </li>
            ))}
          </ol>
          {append.show && (
            <Button
              ref={appendControl}
              size="small"
              variant="outline"
              data-market-experiment-append="points"
              aria-disabled={append.completed}
              tabIndex={append.completed ? -1 : undefined}
              onClick={() => append.append(() => setLimit((value) => value + 20))}
            >
              {append.completed ? '已显示全部报告时点' : '再显示 20 个报告时点'}
            </Button>
          )}
        </div>
      )}
    </details>
  );
}

function ReportDetails({
  data,
  full,
  selection,
  onSelection,
  toggle,
  active,
}: {
  data: ExperimentSummary;
  full: ExperimentSummary;
  selection: Selected;
  onSelection: (value: Selected) => void;
  toggle: RefObject<HTMLButtonElement | null>;
  active: boolean;
}) {
  const report = data.report;
  return (
    <div className="me-details">
      {full.report && (
        <RangeTools
          key={`${full.report.report_id}:${selection.range?.start_at ?? ''}:${selection.range?.end_at ?? ''}`}
          report={full.report}
          range={selection.range}
          onRange={(range) =>
            onSelection({
              ...selection,
              reportId: full.report!.report_id,
              ...(range ? { range } : { range: undefined }),
            })
          }
        />
      )}
      {report && (
        <>
          <div className="me-row me-chart-heading">
            <h3>
              账户净值 <span>NAV</span>
            </h3>
            <p>
              <i className="me-dot" />
              策略 <i className="me-dot me-benchmark-dot" />
              独立买入持有
            </p>
          </div>
          <ChartBoundary>
            <Suspense
              fallback={
                <div data-market-layout-pending={active ? 'true' : undefined}>
                  <Notice>正在准备同份固定报告净值图…</Notice>
                </div>
              }
            >
              <Chart report={report} />
            </Suspense>
          </ChartBoundary>
          <p className="me-caption">
            净值图与核心指标来自报告 {report.report_id.slice(0, 12)}… 的同一区间；不跨缺点连线。
          </p>
          <div className="me-table-wrap">
            <table className="me-costs">
              <caption>费用与现金分红 · {report.currency} · 已计入权益</caption>
              <thead>
                <tr>
                  <th>固定报告口径</th>
                  <th>策略</th>
                  <th>独立基准</th>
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
                  ] as const
                ).map(([label, field]) => (
                  <tr key={field}>
                    <th>{label}</th>
                    <td>{money(report.summary.strategy[field])}</td>
                    <td>{money(report.summary.benchmark[field])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <PointDetails
            key={`${report.report_id}:${report.start_at}:${report.end_at}`}
            report={report}
            active={active}
          />
        </>
      )}
      <History
        key={`${selection.scope}:${selection.instrumentId}:${selection.accountId}:${selection.releaseId}:${selection.includeArchived}`}
        selection={selection}
        toggle={toggle}
        enabled={active}
        onSelect={(reportId) => onSelection({ ...selection, reportId, range: undefined })}
      />
      <RememberedMarketDetails
        className="me-provenance"
        disclosureKey={`experiment.account-provenance:${data.account.account_id}:${data.account.release.id}`}
      >
        <summary>冻结发布与报告引用</summary>
        <dl>
          <div>
            <dt>注册发布</dt>
            <dd>
              {data.account.release.id} · v{data.account.release.version}
            </dd>
          </div>
          <div>
            <dt>算法</dt>
            <dd>{data.account.release.algorithm_id === 'dual-ma' ? '双均线' : '价格动量'}</dd>
          </div>
          <div>
            <dt>配置指纹</dt>
            <dd>
              <code>{data.account.release.config_hash}</code>
            </dd>
          </div>
          <div>
            <dt>代码指纹</dt>
            <dd>
              <code>{data.account.release.code_hash}</code>
            </dd>
          </div>
          <div>
            <dt>账户 / 读取版本</dt>
            <dd>
              {data.account.account_id} · r{data.account.revision}
            </dd>
          </div>
          <div>
            <dt>原始本金</dt>
            <dd>
              {money(data.account.initial_cash)} {data.account.currency}
            </dd>
          </div>
          <div>
            <dt>账户绑定指纹</dt>
            <dd>
              <code>{data.account.binding_hash}</code>
            </dd>
          </div>
          <div>
            <dt>账户状态指纹</dt>
            <dd>
              <code>{data.account.state_hash}</code>
            </dd>
          </div>
          <div>
            <dt>独立基准配对</dt>
            <dd>
              <code>{data.pair_id ?? '未配置'}</code>
            </dd>
          </div>
          <div>
            <dt>所选固定报告</dt>
            <dd>
              <code>{report?.report_id ?? '尚无报告'}</code>
            </dd>
          </div>
          <div>
            <dt>后台当前报告</dt>
            <dd>
              <code>{data.current_report_id ?? '尚无当前结果'}</code>
            </dd>
          </div>
          <div>
            <dt>证据获知截止</dt>
            <dd>{report ? pointStamp(report.known_at) : '—'}</dd>
          </div>
          <div>
            <dt>报告发表时间</dt>
            <dd>{report ? pointStamp(report.published_at) : '—'}</dd>
          </div>
          <div>
            <dt>本次只读核验</dt>
            <dd>{pointStamp(data.checked_at)}</dd>
          </div>
        </dl>
        {data.max_drawdown.reasons.length > 0 && (
          <p className="me-caption">
            日点回撤缺项：<code>{data.max_drawdown.reasons.join(' · ')}</code>
          </p>
        )}
      </RememberedMarketDetails>
      <p className="me-caption">
        行情、固定 MA 观察、账户估值使用各自时点。读取不生成报告、不交易；后台最近检查不代表 Worker
        当前在线。
      </p>
    </div>
  );
}

function SelectedSummary({
  selection,
  onSelection,
  onStrategy,
  onAccount,
  readVersion,
  expanded,
  onExpanded,
  fallbackFocus,
}: {
  selection: Selected;
  onSelection: (value: Selected) => void;
  onStrategy: Props['onStrategy'];
  onAccount: Props['onAccount'];
  readVersion: number;
  expanded: boolean;
  onExpanded: (value: boolean) => void;
  fallbackFocus: RefObject<HTMLElement | null>;
}) {
  const client = useQueryClient();
  const [generation, setGeneration] = useState(0);
  const reader = useId();
  const detailsId = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const retainedFocus = useRemovedFocus(toggle, fallbackFocus);
  const family = rootKey(selection.scope, selection.instrumentId);
  const fullKey = [
    ...family,
    'summary',
    selection.accountId,
    selection.releaseId,
    selection.includeArchived,
    selection.reportId ?? 'current',
    reader,
    readVersion,
    generation,
  ];
  const query = useQuery({
    queryKey: fullKey,
    queryFn: ({ signal }) =>
      guarded(client, family, fullKey, signal, () =>
        getMarketExperimentSummary({ ...selection, range: undefined }, signal),
      ),
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false,
  });
  const rangeKey = [
    ...fullKey,
    'range',
    selection.range?.start_at ?? null,
    selection.range?.end_at ?? null,
  ];
  const range = useQuery({
    queryKey: rangeKey,
    queryFn: ({ signal }) =>
      guarded(client, family, rangeKey, signal, () =>
        getMarketExperimentSummary(selection, signal, query.data?.report ?? undefined),
      ),
    enabled: !!selection.range && !!query.data?.report && !query.isError && !query.isFetching,
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false,
  });
  const result = selection.range ? range : query;
  if (query.isError || result.isError)
    return (
      <Notice error>
        {errorText(query.error ?? result.error)}
        <Button size="small" variant="link" onClick={() => setGeneration((value) => value + 1)}>
          <RefreshCw size={14} />
          重读所选实验
        </Button>
      </Notice>
    );
  const checking = query.isPending || query.isFetching || result.isPending || result.isFetching;
  if (!result.data || !query.data)
    return (
      <div data-market-layout-pending={expanded ? 'true' : undefined}>
        <Notice>正在核验所选实验及同份固定报告，未沿用旧数值…</Notice>
      </div>
    );
  const data = result.data;
  return (
    <div
      className="me-selected"
      aria-busy={checking}
      data-market-layout-pending={expanded && checking ? 'true' : undefined}
      data-account-id={data.account.account_id}
      data-report-id={data.report?.report_id ?? ''}
    >
      {checking && <Notice>正在核验所选实验及同份固定报告，未沿用旧数值…</Notice>}
      <div hidden={checking}>
        <div className="me-selected-heading">
          <div>
            <h3>
              {data.account.name} <span>发布 v{data.account.release.version}</span>
            </h3>
            <p>
              {data.account.currency} · 开户 {pointStamp(data.account.created_at)}
              {data.account.archived && ' · 账户已归档'}
              {data.account.release_archived && ' · 发布已归档'}
            </p>
          </div>
          <div className="me-selected-actions">
            <Button
              size="small"
              variant="link"
              onClick={() =>
                onStrategy({
                  kind: 'release',
                  releaseId: data.account.release.id,
                  scope: selection.scope,
                  instrumentId: selection.instrumentId,
                })
              }
            >
              查看注册策略
              <ArrowRight size={14} />
            </Button>
            {onAccount && (
              <Button
                size="small"
                variant="outline"
                onClick={() =>
                  onAccount({
                    accountId: data.account.account_id,
                    releaseId: data.account.release.id,
                    instrumentId: data.account.instrument_id,
                    scope: selection.scope,
                    includeArchived: selection.includeArchived || data.account.archived,
                  })
                }
              >
                查看账户账本
                <ArrowRight size={14} />
              </Button>
            )}
          </div>
        </div>
        <Metrics data={data} />
      </div>
      <div className="me-expand-row">
        <Button
          ref={toggle}
          size="small"
          variant="ghost"
          aria-expanded={expanded}
          aria-controls={detailsId}
          onClick={() => onExpanded(!expanded)}
        >
          {expanded ? '收起实验详情' : '展开实验详情'}
          <ChevronDown size={14} />
        </Button>
        <Button size="small" variant="ghost" onClick={() => setGeneration((value) => value + 1)}>
          <RefreshCw size={14} />
          重读报告
        </Button>
      </div>
      {expanded && (
        <div id={detailsId} ref={retainedFocus} hidden={checking}>
          <ReportDetails
            data={data}
            full={query.data!}
            selection={selection}
            onSelection={onSelection}
            toggle={toggle}
            active={!checking}
          />
        </div>
      )}
    </div>
  );
}

function ScopedSummary({ instrumentId, scope, onStrategy, onAccount }: Props) {
  const client = useQueryClient();
  const { selection, selectionInvalid, setSelection } = useMarketExperimentSelection(
    scope,
    instrumentId,
  );
  const [choosing, setChoosing] = useMarketQueryIntent('experiment.directory');
  const [expanded, setExpanded] = useMarketQueryIntent('experiment.details');
  const [includeArchived, setIncludeArchived] = useState(selection?.includeArchived ?? false);
  const [readVersion, setReadVersion] = useState(0);
  const directoryId = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const changeSelection = (next: Selected | null) => {
    for (const query of client
      .getQueryCache()
      .findAll({ queryKey: rootKey(scope, instrumentId) })) {
      if (!['summary', 'reports'].includes(String(query.queryKey[4]))) continue;
      void query.cancel({ silent: true, revert: false });
      query.setState({ data: undefined, status: 'pending', fetchStatus: 'idle' });
    }
    // Even selecting the same fixed report is a new explicit read. Clearing an
    // unchanged active key to pending alone does not cause React Query to fetch.
    setReadVersion((value) => value + 1);
    setSelection(next);
  };
  return (
    <section
      className="panel me-section"
      id="market-experiment"
      aria-label="所选实验摘要"
      data-market-experiment-reading-active={
        choosing || (selection && !selectionInvalid && expanded) ? 'true' : undefined
      }
    >
      <div className="me-heading">
        <div>
          <p className="me-eyebrow">
            <FlaskConical size={14} />
            SELECTED EXPERIMENT / FIXED REPORT
          </p>
          <h2 ref={heading} tabIndex={-1} data-market-experiment-reading-start="">
            所选实验
            <span className="badge badge-neutral">
              {scope === 'fixture' ? '工程夹具 · 非真实收益' : '真实范围'}
            </span>
          </h2>
          <p className="me-caption">原发布、独立账户与固定报告 · 不混用行情或历史回测收益</p>
        </div>
        <div className="me-heading-actions">
          <Button
            ref={toggle}
            size="small"
            variant="outline"
            aria-expanded={choosing}
            aria-controls={directoryId}
            onClick={() => setChoosing((value) => !value)}
          >
            {choosing ? '收起选择' : selection ? '更换实验' : '选择实验'}
            <ChevronDown size={14} />
          </Button>
          {selection && (
            <Button size="small" variant="ghost" onClick={() => changeSelection(null)}>
              清除选择
            </Button>
          )}
        </div>
      </div>
      {selectionInvalid && (
        <Notice error>保存的实验选择不完整或范围不符，未自动选择其他实验。请明确重新选择。</Notice>
      )}
      {choosing && (
        <Directory
          instrumentId={instrumentId}
          scope={scope}
          onStrategy={onStrategy}
          includeArchived={includeArchived}
          onArchived={setIncludeArchived}
          selectedId={selection?.accountId}
          id={directoryId}
          toggle={toggle}
          onSelect={(item) => {
            changeSelection({
              scope,
              instrumentId,
              accountId: item.account_id,
              releaseId: item.release.id,
              includeArchived,
            });
            setChoosing(false);
          }}
        />
      )}
      {selection && !selectionInvalid ? (
        <SelectedSummary
          key={`${selection.accountId}:${selection.releaseId}:${selection.includeArchived}`}
          selection={selection}
          onSelection={changeSelection}
          onStrategy={onStrategy}
          onAccount={onAccount}
          readVersion={readVersion}
          expanded={expanded}
          onExpanded={setExpanded}
          fallbackFocus={heading}
        />
      ) : (
        !choosing && (
          <div className="me-unselected">
            <span className="me-unselected-icon">
              <FlaskConical size={20} />
            </span>
            <div>
              <strong>尚未选择实验</strong>
              <p>
                先选择明确的注册发布与账户，再查看同一报告的净值、基准和费用；不会自动选用最近或收益最好的实验。
              </p>
            </div>
          </div>
        )
      )}
    </section>
  );
}
export function MarketExperimentSummary(props: Props) {
  return <ScopedSummary key={`${props.scope}:${props.instrumentId}`} {...props} />;
}
