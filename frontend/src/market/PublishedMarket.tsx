import {
  lazy,
  Suspense,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useInstrumentPreferences } from './browser-preferences';
import { MarketSectionNav } from './MarketSectionNav';
import { useMarketDisclosure } from './market-disclosures';
import { QuoteOnlyNotice } from './QuoteOnlyNotice';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  useMarketAppendReading,
  useOwnedMarketReader,
  useRemovedMarketFocus,
} from './market-query-reader';
import {
  ArrowRight,
  ChevronDown,
  Database,
  LoaderCircle,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { Button } from '../components/ui/button';
import { CollectionStatus } from './CollectionStatus';
import { MarketCoverageStatus } from './MarketCoverageStatus';
import { MarketPriceComparison } from './MarketPriceComparison';
import { publishedComparisonSource } from './price-comparison-source';
import { validateEtfCoverageContext } from './market-coverage-api';
import { FundDistributions } from './FundDistributions';
import { FundProfile, ReportedFundAssets } from './FundProfile';
import { FundCashYield, FundCashYieldMetric } from './FundCashYield';
import { useFundCashYield } from './use-fund-cash-yield';
import { MarketExperimentSummary } from './MarketExperimentSummary';
import {
  MarketStrategyCard,
  MarketStrategyHistory,
  MarketStrategyProvider,
} from './MarketStrategy';
import { useMarketStrategySelection } from './market-strategy-selection';
import { publicReference } from './public-evidence';
import type { StrategyTarget } from '../strategies/strategy-links';
import type { AccountTarget } from '../execution/account-links';
import {
  apiErrorMessage,
  getPublishedBars,
  getPublishedObservations,
  validatePublishedObservationPages,
  MarketApiError,
  type ObservationEvidence,
  type Instrument,
  type PublishedObservation,
  type PublishedOverview,
  type PublishedObservations,
} from './api';
import './published.css';
import type { PriceScale } from './price-index';

const PriceChart = lazy(() => import('./PriceChart'));
const STATE = { bullish: '偏多', neutral: '中性', unavailable: '样本不足' };
const KIND = {
  formal: '正式观察',
  initialization: '初始化',
  backfill: '历史补跑',
  revision: '修订研究',
};
const number = (value: string | null, precision = 3) =>
  value === null
    ? '—'
    : Number(value).toLocaleString('zh-CN', {
        minimumFractionDigits: precision,
        maximumFractionDigits: precision,
      });
const compact = (value: string) =>
  Number(value) >= 1e8
    ? `${number(String(Number(value) / 1e8), 2)} 亿`
    : Number(value) >= 1e4
      ? `${number(String(Number(value) / 1e4), 2)} 万`
      : number(value, 0);
const time = (value: string | null, zone = 'Asia/Shanghai') =>
  value === null
    ? '来源未提供'
    : new Intl.DateTimeFormat('zh-CN', {
        timeZone: zone,
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).format(new Date(value));

function DataNotice({
  title,
  message,
  retry,
  pending,
  layoutPending,
}: {
  title: string;
  message: string;
  retry?: () => void;
  pending?: boolean;
  layoutPending?: boolean;
}) {
  return (
    <div
      className={`service-notice ${retry ? 'service-notice-error' : ''}`}
      role={retry ? 'alert' : 'status'}
      data-market-layout-pending={layoutPending ? 'true' : undefined}
    >
      {pending ? <LoaderCircle size={18} className="spin" /> : <Database size={18} />}
      <div>
        <h3>{title}</h3>
        <p>{message}</p>
        {retry && (
          <Button variant="link" size="small" onClick={retry} disabled={pending}>
            <RefreshCw size={14} />
            重试此区块
          </Button>
        )}
      </div>
    </div>
  );
}

function StrategySummary({
  strategy,
  lagging,
  onStrategy,
  fixture,
  inputsChanged,
  selector,
  instrumentId,
  zone,
  inputCutoff,
}: {
  strategy: PublishedObservation | null;
  lagging: boolean;
  onStrategy: () => void;
  fixture: boolean;
  inputsChanged: boolean;
  selector?: ReactNode;
  instrumentId: string;
  zone: string;
  inputCutoff: string | null;
}) {
  return (
    <aside className="panel strategy-card" aria-label="当前策略观察">
      {selector}
      <div className="eyebrow">
        STRATEGY / 策略观察<span className="tiny-tag">MA5 / MA20</span>
      </div>
      <div className="strategy-title">
        <h2>{strategy ? STATE[strategy.status] : '等待有效观察'}</h2>
        <span className="badge badge-neutral">{fixture ? '夹具计算' : '价格观察'}</span>
      </div>
      <p className="strategy-description">
        {strategy
          ? '短期均价与中期均价的当前关系，不预测未来价格，也不代表账户收益。'
          : '历史补跑与修订研究不会自动升级为当前正式判断。'}
      </p>
      <p className="published-caption">
        固定盘后方向观察 · 无独立启停或交易仓位；后台状态在本页单独核对。
      </p>
      <div className="strategy-comparison">
        <div>
          <span>短期均线 MA5</span>
          <strong>{number(strategy?.ma5 ?? null)}</strong>
        </div>
        <div>
          <span>中期均线 MA20</span>
          <strong>{number(strategy?.ma20 ?? null)}</strong>
        </div>
      </div>
      <dl className="strategy-meta">
        <div>
          <dt>判断日期</dt>
          <dd>{strategy?.decision_date ?? '尚无有效判断'}</dd>
        </div>
        <div>
          <dt>记录类型</dt>
          <dd>{strategy ? KIND[strategy.kind] : '—'}</dd>
        </div>
        <div>
          <dt>策略版本</dt>
          <dd>{strategy?.strategy_version_id ?? 'ma-5-20/v1'}</dd>
        </div>
        <div>
          <dt>适用品种</dt>
          <dd>{instrumentId} · 仅该判断日的价格关系</dd>
        </div>
        <div>
          <dt>生成时间</dt>
          <dd>
            {strategy ? time(strategy.observed_at, zone) : '尚未生成'} · {zone}
          </dd>
        </div>
        <div>
          <dt>数据截止</dt>
          <dd>
            {inputCutoff
              ? `${time(inputCutoff, zone)} · ${zone}`
              : '当前已读依据尚未核对，不以行情时间代替'}
          </dd>
        </div>
      </dl>
      {lagging && (
        <p className="published-warning" role="status">
          {inputsChanged
            ? '当前行情有修订，正式观察保留原输入版本。'
            : '策略观察落后于行情；请以各自日期为准。'}
        </p>
      )}
      <Button className="strategy-link" variant="outline" onClick={onStrategy}>
        查看策略规则 <ArrowRight size={15} />
      </Button>
      <p className="strategy-disclaimer">研究记录，不构成投资建议</p>
    </aside>
  );
}

function ObservationRow({ item, zone }: { item: ObservationEvidence; zone: string }) {
  const [open, setOpen] = useMarketDisclosure(`etf.observation:${item.id}`);
  return (
    <li className="published-observation">
      <div className="published-observation-heading">
        <div>
          <strong>{item.decision_date}</strong>
          <span className={`badge ${item.status === 'bullish' ? 'badge-blue' : 'badge-neutral'}`}>
            {STATE[item.status]}
          </span>
          <span className="published-kind">{KIND[item.kind]}</span>
        </div>
        <span>生成于 {time(item.observed_at, zone)}</span>
      </div>
      <div className="published-observation-summary">
        <span>
          MA5 <strong>{number(item.ma5)}</strong>
        </span>
        <span>
          MA20 <strong>{number(item.ma20)}</strong>
        </span>
        <span>输入 {item.inputs.sample_count} 个交易日</span>
        <Button
          variant="link"
          size="small"
          aria-expanded={open}
          aria-controls={`evidence-${item.id}`}
          onClick={() => setOpen(!open)}
        >
          {open ? '收起依据' : '展开依据'}
          <ChevronDown size={14} className={open ? 'rotate' : ''} />
        </Button>
      </div>
      {open && (
        <div className="published-evidence" id={`evidence-${item.id}`}>
          <dl>
            <div>
              <dt>策略版本</dt>
              <dd>{item.strategy_version_id}</dd>
            </div>
            <div>
              <dt>输入截止</dt>
              <dd>
                {time(item.inputs.cutoff, zone)} · {zone}
              </dd>
            </div>
            <div>
              <dt>观察 ID</dt>
              <dd>
                <code>{item.id}</code>
              </dd>
            </div>
            <div>
              <dt>快照 ID</dt>
              <dd>
                <code>{item.snapshot_id}</code>
              </dd>
            </div>
            <div>
              <dt>输入指纹</dt>
              <dd>
                <code>{item.input_hash}</code>
              </dd>
            </div>
            <div>
              <dt>日历版本</dt>
              <dd>
                <code>{item.inputs.calendar_id}</code>
              </dd>
            </div>
            <div>
              <dt>任务 / 尝试</dt>
              <dd>
                {item.run_id} / {item.attempt}
              </dd>
            </div>
            {item.revises_id && (
              <div>
                <dt>修订自</dt>
                <dd>
                  <code>{item.revises_id}</code>
                </dd>
              </div>
            )}
          </dl>
          <p>
            下列为本次计算使用的最后 {item.inputs.bars.length}{' '}
            个交易日；历史快照不会被后续行情覆盖。
          </p>
          <div className="published-evidence-table">
            <table>
              <thead>
                <tr>
                  <th>交易日</th>
                  <th>收盘价</th>
                  <th>收到时间</th>
                  <th>来源版本</th>
                </tr>
              </thead>
              <tbody>
                {item.inputs.bars.map((bar) => (
                  <tr key={bar.id}>
                    <td>{bar.trading_date}</td>
                    <td>{number(bar.close)}</td>
                    <td>{time(bar.received_at, zone)}</td>
                    <td>
                      {bar.source_id} · {bar.normalization_version}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </li>
  );
}

function EvidenceReferences({ references }: { references: string[] | undefined }) {
  if (!references?.length) return <span>来源未提供公开引用</span>;
  return (
    <ul className="published-references">
      {references.map((reference, index) => {
        const item = publicReference(reference);
        return (
          <li key={index}>
            {item.href ? (
              <a
                href={item.href}
                target="_blank"
                rel="noopener noreferrer"
                referrerPolicy="no-referrer"
              >
                {item.label}
              </a>
            ) : (
              <span>{item.label}</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function PublishedMarket({
  overview,
  onRefresh,
  refreshing,
  refreshError,
  onStrategy,
  onAccount,
  researchDisabled = false,
  profileDisabled = false,
  readOnly = false,
  comparisonInstruments = [],
}: {
  overview: PublishedOverview;
  onRefresh: () => void;
  refreshing: boolean;
  refreshError?: string;
  onStrategy: (target: StrategyTarget) => void;
  onAccount?: (target: AccountTarget) => void;
  researchDisabled?: boolean;
  profileDisabled?: boolean;
  readOnly?: boolean;
  comparisonInstruments?: readonly Instrument[];
}) {
  const { instrument, quote, view_context: context, data_mode: mode } = overview;
  const [preferences, setPreferences] = useInstrumentPreferences(instrument.id);
  const { range, showMa, showSource } = preferences;
  const quoteOnly = researchDisabled || instrument.capabilities.research?.status === 'disabled';
  const fixture = mode === 'fixture';
  const cashYield = useFundCashYield(
    overview,
    profileDisabled || instrument.capabilities.profile?.status === 'disabled',
    refreshing,
  );
  const strategySelection = useMarketStrategySelection(mode, instrument.id);
  const client = useQueryClient();
  const historyReader = useId();
  const [historyGeneration, setHistoryGeneration] = useState(0);
  const historyEnabled =
    !quoteOnly &&
    !strategySelection.selectionInvalid &&
    strategySelection.selection?.kind === 'fixed';
  const historyFamily = useMemo(
    () => ['service', 'fixed-observation-history', mode, instrument.id] as const,
    [mode, instrument.id],
  );
  const historyKey = useMemo(
    () => [
      ...historyFamily,
      context.id,
      context.snapshot_id,
      context.quote_cutoff,
      context.strategy_result_id,
      historyReader,
      historyGeneration,
    ],
    [
      historyFamily,
      context.id,
      context.snapshot_id,
      context.quote_cutoff,
      context.strategy_result_id,
      historyReader,
      historyGeneration,
    ],
  );
  useOwnedMarketReader(client, historyKey, historyEnabled);
  useLayoutEffect(() => {
    // A real strategy change discards only this inactive reader; Activity cleanup does not.
    if (!historyEnabled) client.removeQueries({ queryKey: historyKey, exact: true });
  }, [client, historyKey, historyEnabled]);
  const key = ['service', 'v1', instrument.id, mode, context.id];
  const bars = useQuery({
    queryKey: [...key, 'bars', range],
    queryFn: async ({ signal, queryKey }) => {
      try {
        const result = await getPublishedBars(instrument.id, mode, context.id, range, signal);
        if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
        try {
          validateEtfCoverageContext(
            result.coverage,
            context,
            instrument.timezone,
            overview.provenance,
          );
        } catch {
          throw new MarketApiError('INVALID_RESPONSE');
        }
        return result;
      } catch (error) {
        if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
        if (
          error instanceof MarketApiError &&
          (error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE')
        ) {
          for (const cached of client.getQueryCache().findAll({ queryKey: [...key, 'bars'] })) {
            if (JSON.stringify(cached.queryKey) !== JSON.stringify(queryKey))
              void cached.cancel({ silent: true, revert: false });
            cached.setState({ data: undefined, dataUpdatedAt: 0 });
          }
        }
        throw error;
      }
    },
    retry: false,
    staleTime: 30_000,
    structuralSharing: false,
  });
  // The opaque context ID is the existing cache key, not permission to ignore
  // a changed public binding on a retained/cache-hit render.
  let barsContextInvalid = false;
  if (bars.data) {
    try {
      validateEtfCoverageContext(
        bars.data.coverage,
        context,
        instrument.timezone,
        overview.provenance,
      );
    } catch {
      barsContextInvalid = true;
    }
  }
  useLayoutEffect(() => {
    if (!barsContextInvalid) return;
    for (const cached of client
      .getQueryCache()
      .findAll({ queryKey: ['service', 'v1', instrument.id, mode, context.id, 'bars'] })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({
        data: undefined,
        dataUpdatedAt: 0,
        status: 'error',
        error: new MarketApiError('INVALID_RESPONSE'),
      });
    }
  }, [barsContextInvalid, client, instrument.id, mode, context.id]);
  const admittedBars = barsContextInvalid ? undefined : bars.data;
  const barsFailed = bars.isError || barsContextInvalid;
  const comparisonSource = useMemo(
    () =>
      admittedBars && !barsFailed && !refreshError
        ? publishedComparisonSource(overview, admittedBars)
        : undefined,
    [overview, admittedBars, barsFailed, refreshError],
  );
  const history = useInfiniteQuery({
    queryKey: historyKey,
    queryFn: async ({ signal, pageParam, queryKey }) => {
      try {
        const page = await getPublishedObservations(
          instrument.id,
          mode,
          context.id,
          pageParam.cursor,
          signal,
          pageParam.cursor ? 20 : 3,
        );
        if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
        validatePublishedObservationPages([...pageParam.previous, page], context, mode);
        return page;
      } catch (error) {
        if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
        if (
          error instanceof MarketApiError &&
          (error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE')
        ) {
          for (const query of client.getQueryCache().findAll({ queryKey: historyFamily })) {
            if (JSON.stringify(query.queryKey) !== JSON.stringify(queryKey))
              void query.cancel({ silent: true, revert: false });
            query.setState({
              data: undefined,
              dataUpdatedAt: 0,
              status: 'error',
              error,
              fetchStatus: 'idle',
            });
          }
        }
        throw error;
      }
    },
    initialPageParam: { previous: [] } as { previous: PublishedObservations[]; cursor?: string },
    getNextPageParam: (last, pages) =>
      last.next_cursor ? { previous: pages, cursor: last.next_cursor } : undefined,
    retry: false,
    staleTime: Infinity,
    enabled: historyEnabled,
  });
  const points = useMemo(
    () =>
      admittedBars?.items.map((item) => ({ date: item.trading_date, close: Number(item.close) })) ??
      [],
    [admittedBars],
  );
  const averages = useMemo(
    () => ({
      ma5: admittedBars?.items.map((item) => (item.ma5 === null ? null : Number(item.ma5))) ?? [],
      ma20:
        admittedBars?.items.map((item) => (item.ma20 === null ? null : Number(item.ma20))) ?? [],
    }),
    [admittedBars],
  );
  const observations = history.data?.pages.flatMap((page) => page.items) ?? [];
  const historyFirst = history.data?.pages[0];
  const historyChanged = history.error instanceof MarketApiError && history.error.status === 409;
  const historyWithdrawn =
    history.error instanceof MarketApiError &&
    (history.error.status === 403 ||
      history.error.status === 404 ||
      history.error.code === 'INVALID_RESPONSE');
  const historyControl = useRef<HTMLButtonElement>(null);
  const historyHeading = useRef<HTMLHeadingElement>(null);
  const retainedHistoryFocus = useRemovedMarketFocus(historyHeading);
  const appendHistory = useMarketAppendReading({
    control: historyControl,
    context: JSON.stringify(historyKey),
    enabled: historyEnabled && !historyChanged && !historyWithdrawn,
    pageCount: history.data?.pages.length ?? 0,
    fetching: history.isFetching,
    nextError: history.isFetchNextPageError,
    next: history.hasNextPage,
    error: history.isError,
    fetchingNow: () => client.getQueryState(historyKey)?.fetchStatus === 'fetching',
  });
  const restartHistory = () => {
    if (history.isFetching) return;
    appendHistory.cancel();
    void client.cancelQueries({ queryKey: historyKey, exact: true }, { revert: true });
    setHistoryGeneration((value) => value + 1);
  };
  const sign = quote.change === null ? '' : Number(quote.change) >= 0 ? '+' : '';
  const chartFooter = (scale: PriceScale) => (
    <div className="chart-footer">
      <span>
        <i className="legend-dot" />
        {scale === 'index' ? '价格指数' : '收盘价'}
        {!quoteOnly && showMa && (
          <>
            <i className="legend-dot ma5" />
            {scale === 'index' ? 'MA5 指数' : 'MA5'}
            <i className="legend-dot ma20" />
            {scale === 'index' ? 'MA20 指数' : 'MA20'}
          </>
        )}
      </span>
      <span>截至 {quote.trading_date}</span>
    </div>
  );
  return (
    <MarketStrategyProvider
      scope={mode}
      instrumentId={instrument.id}
      selection={strategySelection.selection}
      selectionInvalid={strategySelection.selectionInvalid}
      onSelectionChange={strategySelection.setSelection}
      researchEnabled={!quoteOnly}
    >
      <div
        className="published-market"
        data-mode={mode}
        data-market-reading-scope={instrument.id.startsWith('TEST:') ? 'fixture' : 'real'}
        data-market-reading-instrument={instrument.id}
      >
        {fixture && (
          <div className="published-fixture" role="status">
            <ShieldCheck size={17} />
            <div>
              <strong>工程验收夹具 · 非真实行情</strong>
              <span>
                数据由后端测试快照提供，用于验证完整链路；不对应真实交易，不可作为投资依据。
              </span>
            </div>
          </div>
        )}
        <section className="panel quote-panel real-quote" aria-label="当前品种">
          <div className="quote-heading">
            <div className="asset-identity">
              <span className="asset-monogram">基</span>
              <div>
                <div className="asset-name-row">
                  <h1>{instrument.name}</h1>
                  <span className="badge badge-neutral">
                    ETF · {fixture ? '测试身份' : '已核验'}
                  </span>
                </div>
                <p>
                  {instrument.id} · {instrument.currency} · {instrument.timezone}
                </p>
              </div>
            </div>
            <Button variant="ghost" size="small" onClick={onRefresh} disabled={refreshing}>
              <RefreshCw size={14} className={refreshing ? 'spin' : ''} />
              刷新品种
            </Button>
          </div>
          <div className="quote-bottom">
            <div className="primary-price">
              <span className="metric-label">
                {quote.trading_date} 已完成日线
                <span className="price-currency">{instrument.currency}</span>
              </span>
              <div className="price-line">
                <strong>{number(quote.close)}</strong>
                <span
                  className={`price-change ${Number(quote.change) < 0 ? 'published-negative' : ''}`}
                >
                  {sign}
                  {number(quote.change)}
                  <span>
                    {quote.change_ratio === null
                      ? '—'
                      : `${sign}${number(String(Number(quote.change_ratio) * 100), 2)}%`}
                  </span>
                </span>
              </div>
            </div>
            <dl className="metric-grid core-metrics">
              <ReportedFundAssets
                id={instrument.id}
                disabled={profileDisabled || instrument.capabilities.profile?.status === 'disabled'}
                fallback={
                  <div>
                    <dt>开盘</dt>
                    <dd>{number(quote.open)}</dd>
                  </div>
                }
              />
              <div>
                <dt>最高 / 最低</dt>
                <dd className="published-high-low">
                  {number(quote.high)}
                  <small> / {number(quote.low)}</small>
                </dd>
              </div>
              <div>
                <dt>成交额</dt>
                <dd>{compact(quote.turnover)}</dd>
                <p>{quote.currency}</p>
              </div>
              <div>
                <dt>成交量</dt>
                <dd>{compact(quote.volume)}</dd>
                <p>份</p>
              </div>
              <FundCashYieldMetric state={cashYield} />
            </dl>
          </div>
          <p
            className={
              overview.quality.status === 'stale' ? 'published-warning' : 'published-caption'
            }
            role={overview.quality.status === 'stale' ? 'status' : undefined}
          >
            {overview.quality.status === 'stale' && '行情尚未更新 · '}
            {overview.quality.reason}
          </p>
          {refreshError && (
            <div className="published-warning" role="alert">
              <strong>刷新失败，保留已发布快照</strong>
              <p>
                当前仍显示截至 {quote.trading_date} 的行情与对应观察，尚未确认有无更新。
                {refreshError}
              </p>
              <Button variant="link" size="small" onClick={onRefresh} disabled={refreshing}>
                <RefreshCw size={14} /> 重试行情刷新
              </Button>
            </div>
          )}
        </section>
        <MarketSectionNav
          label="真实品种本页内容"
          sections={[
            { id: 'real-bars', label: '日线走势' },
            { id: 'market-experiment', label: '所选实验' },
            { id: 'real-profile', label: '基金资料' },
            { id: 'real-distributions', label: '收益分配' },
            ...(!quoteOnly ? [{ id: 'real-observations', label: '策略观察' }] : []),
            { id: 'real-sources', label: '数据来源' },
          ]}
        />
        <div className="trend-layout published-trend" id="real-bars">
          <section className="panel chart-panel" aria-label="日线走势">
            <div className="chart-heading">
              <div>
                <h2>日线走势</h2>
                <span className="chart-subtitle">原始数据口径：不复权 · {quote.currency}</span>
              </div>
              <div className="segmented" role="group" aria-label="行情区间">
                {(['1m', '3m', '6m', '1y', 'all'] as const).map((item, i) => (
                  <button
                    key={item}
                    data-range={item}
                    className={range === item ? 'selected' : ''}
                    aria-pressed={range === item}
                    onClick={() => setPreferences((previous) => ({ ...previous, range: item }))}
                  >
                    {['1 月', '3 月', '6 月', '1 年', '全部已接入'][i]}
                  </button>
                ))}
              </div>
            </div>
            {!quoteOnly && (
              <label className="published-ma">
                <input
                  type="checkbox"
                  checked={showMa}
                  onChange={(event) =>
                    setPreferences((previous) => ({ ...previous, showMa: event.target.checked }))
                  }
                />
                显示价格参考均线 MA5 / MA20
              </label>
            )}
            {barsFailed ? (
              <DataNotice
                title="日线走势读取失败"
                message={apiErrorMessage(
                  barsContextInvalid ? new MarketApiError('INVALID_RESPONSE') : bars.error,
                )}
                retry={() => void bars.refetch()}
                pending={bars.isFetching}
              />
            ) : bars.isPending ? (
              <DataNotice
                title="正在读取同版本日线"
                message="报价、曲线与观察通过快照上下文对应，不沿用其他版本的曲线。"
                pending
              />
            ) : !points.length ? (
              <DataNotice title="当前区间没有日线" message="尝试扩大区间；不会使用样例填补。" />
            ) : (
              <Suspense
                fallback={
                  <>
                    <DataNotice
                      title="正在准备图表"
                      message="加载走势图组件。"
                      pending
                      layoutPending
                    />
                    {chartFooter('price')}
                  </>
                }
              >
                <PriceChart
                  viewIdentity={JSON.stringify([
                    'published',
                    mode,
                    instrument.id,
                    context.id,
                    range,
                  ])}
                  bars={points}
                  allBars={points}
                  averages={averages}
                  showMa={!quoteOnly && showMa}
                  precision={3}
                  dataLabel={fixture ? '测试夹具' : '已发布快照'}
                  currency={quote.currency}
                  calendarCoverage={{
                    coverage: admittedBars?.coverage,
                    sessionProjection: admittedBars?.session_projection,
                    checking: bars.isFetching,
                    failed: barsFailed,
                  }}
                  renderFooter={chartFooter}
                />
              </Suspense>
            )}
            {(barsFailed || bars.isPending || !points.length) && chartFooter('price')}
            <MarketCoverageStatus
              coverage={barsFailed ? undefined : admittedBars?.coverage}
              sessionProjection={barsFailed ? undefined : admittedBars?.session_projection}
              checking={bars.isFetching}
              failed={barsFailed}
              onRecheck={() => void bars.refetch()}
            />
            {range === 'all' && !barsFailed && !bars.isPending && points.length > 0 && (
              <p className="chart-range-coverage">
                全部已接入仅指当前已核验快照：
                <time dateTime={points[0].date}>{points[0].date}</time> 至{' '}
                <time dateTime={points.at(-1)!.date}>{points.at(-1)!.date}</time> · {points.length}{' '}
                条；不代表上市以来全历史。
              </p>
            )}
          </section>
          <MarketStrategyCard
            onStrategy={onStrategy}
            fixedSlot={(selector) =>
              quoteOnly ? (
                <QuoteOnlyNotice selector={selector} />
              ) : (
                <StrategySummary
                  selector={selector}
                  instrumentId={instrument.id}
                  zone={instrument.timezone}
                  inputCutoff={
                    observations.find((row) => row.id === overview.strategy?.id)?.inputs.cutoff ??
                    null
                  }
                  strategy={overview.strategy}
                  lagging={overview.strategy_lagging}
                  inputsChanged={overview.strategy_inputs_changed}
                  fixture={fixture}
                  onStrategy={() =>
                    onStrategy({
                      kind: 'market-rule',
                      instrumentId: instrument.id,
                      scope: mode,
                      context: context.id,
                    })
                  }
                />
              )
            }
          />
        </div>
        <MarketPriceComparison
          standalone
          instrument={instrument}
          mode={mode}
          instruments={comparisonInstruments}
          primary={comparisonSource}
          primaryChecking={refreshing || bars.isFetching}
        />
        <MarketExperimentSummary
          instrumentId={instrument.id}
          scope={mode}
          onStrategy={onStrategy}
          onAccount={onAccount}
        />
        <div className="real-detail-grid published-details fund-information-layout">
          <FundProfile
            id={instrument.id}
            disabled={profileDisabled || instrument.capabilities.profile?.status === 'disabled'}
          />
          <FundCashYield state={cashYield} />
          <FundDistributions id={instrument.id} />
        </div>
        <MarketStrategyHistory
          fixedSlot={
            !quoteOnly && (
              <section
                className="panel detail-section real-detail published-fixed-history"
                id="real-observations"
                aria-label="策略观察记录"
                data-market-strategy-history={
                  historyEnabled && !historyWithdrawn && (historyFirst || history.isPending)
                    ? 'fixed'
                    : undefined
                }
              >
                <div className="section-heading">
                  <div>
                    <h2 ref={historyHeading} tabIndex={-1} data-market-strategy-reading-start>
                      策略观察记录
                    </h2>
                    <p className="real-section-caption">
                      每一条判断保留当时的输入；修订研究、补跑与正式观察分开标注。
                    </p>
                  </div>
                  <div className="published-history-actions">
                    <span className="badge badge-neutral">{observations.length} 条已加载</span>
                    <Button
                      variant="link"
                      size="small"
                      aria-disabled={history.isFetching}
                      onClick={restartHistory}
                    >
                      重读观察记录
                    </Button>
                  </div>
                </div>
                {history.isPending ? (
                  <DataNotice
                    title="正在读取观察记录"
                    message="记录固定在当前快照上下文，之后发布的结果不会混入本页。"
                    pending
                    layoutPending
                  />
                ) : !historyFirst && history.isError ? (
                  <DataNotice
                    title="观察记录读取失败"
                    message={`${historyWithdrawn ? '已撤下原观察记录；' : ''}${apiErrorMessage(history.error)}`}
                    retry={historyChanged ? onRefresh : restartHistory}
                    pending={history.isFetching}
                  />
                ) : historyFirst && !historyWithdrawn ? (
                  <div
                    ref={retainedHistoryFocus}
                    data-market-layout-pending={history.isFetching ? 'true' : undefined}
                  >
                    {observations.length ? (
                      <ul className="published-observations">
                        {observations.map((item) => (
                          <ObservationRow key={item.id} item={item} zone={instrument.timezone} />
                        ))}
                      </ul>
                    ) : (
                      <DataNotice
                        title="暂无观察记录"
                        message="没有记录不代表中性判断，也不会生成虚构历史。"
                      />
                    )}
                    {history.isError && (
                      <DataNotice
                        title="观察记录读取失败"
                        message={
                          historyChanged
                            ? '固定读取上下文已变化，仅保留本次已读前缀；请刷新品种重新核对，不继续拼接。'
                            : apiErrorMessage(history.error)
                        }
                        retry={historyChanged ? onRefresh : undefined}
                      />
                    )}
                    {appendHistory.show && (
                      <Button
                        ref={historyControl}
                        variant="outline"
                        className="published-more"
                        data-market-strategy-append="fixed"
                        aria-disabled={
                          history.isFetching || appendHistory.completed || historyChanged
                        }
                        tabIndex={appendHistory.completed ? -1 : undefined}
                        onClick={() => appendHistory.append(() => history.fetchNextPage())}
                      >
                        {history.isFetchingNextPage ? (
                          <LoaderCircle size={15} className="spin" />
                        ) : (
                          <ChevronDown size={15} />
                        )}
                        {history.isFetchingNextPage
                          ? '正在读取更多观察'
                          : historyChanged
                            ? '本批观察不可继续'
                            : appendHistory.completed
                              ? '已读完本批观察'
                              : history.isFetchNextPageError
                                ? '重试此区块'
                                : '再加载 20 条观察'}
                      </Button>
                    )}
                  </div>
                ) : null}
              </section>
            )
          }
        />
        <section
          className="panel detail-section real-detail"
          id="real-sources"
          aria-label="数据来源与版本"
        >
          <div className="section-heading">
            <div>
              <h2>数据来源与版本</h2>
              <p className="real-section-caption">
                来源 {quote.source_id} · 完成于 {time(quote.completed_at, instrument.timezone)} ·
                收到于 {time(quote.received_at, instrument.timezone)}
              </p>
            </div>
            <Button
              variant="link"
              size="small"
              aria-expanded={showSource}
              aria-controls="published-provenance"
              onClick={() =>
                setPreferences((previous) => ({ ...previous, showSource: !previous.showSource }))
              }
            >
              {showSource ? '收起来源' : '展开来源'}
              <ChevronDown size={14} />
            </Button>
          </div>
          <p className="published-caption">
            {fixture
              ? '这是测试来源，不是已获准的真实行情源。'
              : '已发布数据保留获取时点和独立版本。'}{' '}
            不复权价格只用于当前价格观察，分红、费率和账户收益需独立核算。
          </p>
          {showSource && (
            <dl className="published-provenance" id="published-provenance">
              <div>
                <dt>行情核验引用</dt>
                <dd>
                  <EvidenceReferences
                    references={overview.provenance?.source_evidence?.evidence_refs}
                  />
                </dd>
              </div>
              <div>
                <dt>日历核验引用</dt>
                <dd>
                  <EvidenceReferences
                    references={overview.provenance?.calendar_evidence?.evidence_refs}
                  />
                </dd>
              </div>
              {overview.provenance && (
                <>
                  <div>
                    <dt>日历版本</dt>
                    <dd>
                      <code>{overview.provenance.calendar_id}</code>
                    </dd>
                  </div>
                  <div>
                    <dt>日历覆盖</dt>
                    <dd>
                      {overview.provenance.calendar_covered_start} —{' '}
                      {overview.provenance.calendar_covered_end}
                    </dd>
                  </div>
                  <div>
                    <dt>日历核验时间</dt>
                    <dd>{time(overview.provenance.calendar_as_of, instrument.timezone)}</dd>
                  </div>
                  <div>
                    <dt>快照输入指纹</dt>
                    <dd>
                      <code>{overview.provenance.input_hash}</code>
                    </dd>
                  </div>
                </>
              )}
              <div>
                <dt>快照 ID</dt>
                <dd>
                  <code>{context.snapshot_id}</code>
                </dd>
              </div>
              <div>
                <dt>输入截止</dt>
                <dd>
                  {time(context.quote_cutoff, instrument.timezone)} · {instrument.timezone}
                </dd>
              </div>
              <div>
                <dt>来源发布时间</dt>
                <dd>{time(quote.source_published_at, instrument.timezone)}</dd>
              </div>
              <div>
                <dt>标准化版本</dt>
                <dd>{quote.normalization_version}</dd>
              </div>
              <div>
                <dt>原始内容指纹</dt>
                <dd>
                  <code>{quote.raw_hash}</code>
                </dd>
              </div>
              <div>
                <dt>价格 / 数量口径</dt>
                <dd>{quote.currency} / 份 · 不复权</dd>
              </div>
              <div>
                <dt>{quoteOnly ? '研究能力' : '当前策略记录'}</dt>
                <dd>
                  <code>
                    {quoteOnly
                      ? '未开放（仅行情）'
                      : (context.strategy_result_id ?? '尚无有效记录')}
                  </code>
                </dd>
              </div>
            </dl>
          )}
        </section>
        {!readOnly && !quoteOnly && <CollectionStatus id={instrument.id} />}
      </div>
    </MarketStrategyProvider>
  );
}
