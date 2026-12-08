import { RestorePreviewBoundary } from './platform/RestorePreviewBanner';
import { restorePreviewMode } from './platform/restore-preview-mode';
import {
  Activity,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
} from 'react';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  Database,
  FlaskConical,
  Layers3,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
  Settings2,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react';
import { Button } from './components/ui/button';
import { CatalogWatchlist } from './market/CatalogWatchlist';
import type { PriceScale } from './market/price-index';
import {
  MARKET_EXPERIMENT_SELECTION_EVENT,
  parseMarketExperimentLocation,
} from './market/experiment-selection';
import {
  MARKET_INSTRUMENT_CHANGE_EVENT,
  type MarketInstrumentChange,
} from './market/market-context-selection';
import { MARKET_STRATEGY_SELECTION_EVENT } from './market/market-strategy-selection';
import {
  captureMarketReadingPosition,
  constrainMarketQueryReadingPosition,
  parseMarketFragmentTarget,
  parseMarketUnfragmentedIdentity,
  readMarketReadingPosition,
  resolveMarketFragmentPosition,
  resolveMarketReadingPosition,
  resolveMarketStartupReadingPosition,
  saveMarketReadingPosition,
  type MarketFragmentTarget,
  type MarketReadingIdentity,
  type MarketReadingPosition,
} from './market/market-reading-position';
import {
  MARKET_QUERY_READING_FOCUS_EVENT,
  isMarketQueryReadingControl,
  parseMarketQueryReadingFocus,
  resolveMarketQueryReadingFocus,
} from './market/market-query-reading-focus';
import { DeferredPage } from './DeferredPage';
import { deferredModule } from './deferred-module';
// Shared market-chart and static refusal styles must not depend on visiting a workspace.
import './strategies/workspace.css';
import './execution/comparison.css';
import { strategyOverviewScope } from './strategies/overview-scope';
import {
  clearStrategyFocus,
  parseStrategyTarget,
  releaseReportTargetUrl,
  strategyTargetUrl,
  strategyReturnPage,
  strategyWorkspaceUrl,
  type StrategyTarget,
  type ReleaseReportTarget,
} from './strategies/strategy-links';
import {
  accountTargetUrl,
  ACCOUNT_LOCATION_EVENT,
  clearAccountFocus,
  parseAccountTarget,
  type AccountTarget,
} from './execution/account-links';
import { SystemAlerts } from './platform/SystemAlerts';
import type { MonitorDrafts } from './monitor/monitor-drafts';
import { ApiRuntimeStatus } from './platform/ApiRuntimeStatus';
import { BackupScheduleStatus } from './platform/BackupScheduleStatus';
import { AccessSessionControl } from './platform/AccessSessionControl';
import { SecurityAuditHistory } from './platform/SecurityAuditHistory';
import { OperationAuditPanel } from './platform/OperationAuditPanel';
import { AccessAuditPanel } from './platform/AccessAuditPanel';
import { HostJournalPanel } from './platform/HostJournalPanel';
import {
  ensureHistoryEntry,
  historyEntryKey,
  historyEntryPosition,
  isNativeFragmentEntry,
  pushHistoryEntry,
  replaceFragmentHistoryEntry,
} from './navigation-history';
import { useDraftNavigationGuard, type DraftHistoryLocation } from './use-draft-navigation-guard';
import {
  boundedReleaseReportScroll,
  initialReleaseReportEntry,
  releaseReportEntry,
  releaseReportIdentityMatches,
  releaseReportPosition,
  reloadedReleaseReportScroll,
  sameReleaseReportEntry,
  type ReleaseReportEntry,
} from './release-report-entry';
import {
  ASSETS,
  AS_OF,
  DISTRIBUTIONS,
  FIXTURE_VERSION,
  barsForRange,
  fixtureQuery,
  makeObservations,
  readSession,
  writeSession,
  type Asset,
  type AssetId,
  type DataMode,
  type Metric,
  type Range,
  type Scenario,
} from './market/fixtures';

const PriceChart = lazy(() => import('./market/PriceChart'));
const MonitorWorkspace = deferredModule<
  ComponentProps<(typeof import('./monitor/MonitorWorkspace'))['MonitorWorkspace']>
>(() =>
  import('./monitor/MonitorWorkspace').then((module) => ({ default: module.MonitorWorkspace })),
);
const StrategyWorkspace = deferredModule<
  ComponentProps<(typeof import('./strategies/StrategyWorkspace'))['StrategyWorkspace']>
>(() =>
  import('./strategies/StrategyWorkspace').then((module) => ({
    default: module.StrategyWorkspace,
  })),
);
const SimulationWorkspace = deferredModule<
  ComponentProps<(typeof import('./execution/SimulationWorkspace'))['SimulationWorkspace']>
>(() =>
  import('./execution/SimulationWorkspace').then((module) => ({
    default: module.SimulationWorkspace,
  })),
);
const PredictionFocus = deferredModule<
  ComponentProps<(typeof import('./strategies/PredictionFocus'))['PredictionFocus']>
>(() =>
  import('./strategies/PredictionFocus').then((module) => ({
    default: module.PredictionFocus,
  })),
);
const ReleaseFocus = deferredModule<
  ComponentProps<(typeof import('./strategies/ReleaseFocus'))['ReleaseFocus']>
>(() =>
  import('./strategies/ReleaseFocus').then((module) => ({
    default: module.ReleaseFocus,
  })),
);
const MarketRuleFocus = deferredModule<
  ComponentProps<(typeof import('./strategies/MarketRuleFocus'))['MarketRuleFocus']>
>(() =>
  import('./strategies/MarketRuleFocus').then((module) => ({
    default: module.MarketRuleFocus,
  })),
);
type Page = 'monitor' | 'market' | 'strategies' | 'simulation';
function currentPage(): Page {
  const params = new URLSearchParams(window.location.search);
  const value = params.get('page');
  if (restorePreviewMode)
    return value === 'strategies' || value === 'simulation' ? value : 'market';
  if (value === 'monitor' || value === 'market' || value === 'strategies' || value === 'simulation')
    return value;
  // Existing instrument and fragment links retain their original market meaning.
  if (
    value !== null ||
    window.location.hash ||
    [...params.keys()].some(
      (key) => key === 'instrument' || key.startsWith('market_') || key.startsWith('stock_'),
    )
  )
    return 'market';
  return 'monitor';
}
function pageScrolls(state: unknown): Record<Page, number> {
  const saved =
    typeof state === 'object' && state !== null && 'laicaiPageScroll' in state
      ? state.laicaiPageScroll
      : null;
  const value = (page: Page) => {
    const candidate = typeof saved === 'object' && saved !== null ? Reflect.get(saved, page) : 0;
    return typeof candidate === 'number' &&
      Number.isFinite(candidate) &&
      candidate >= 0 &&
      candidate <= 10_000_000
      ? candidate
      : 0;
  };
  return {
    monitor: value('monitor'),
    market: value('market'),
    strategies: value('strategies'),
    simulation: value('simulation'),
  };
}

// Initial hooks may seal one previously absent selection namespace with replace.
// Keep that same initial intent, but never accept changed existing fields or a
// different URL/entry as automatic completion of the original document link.
function sameInitialMarketLocation(
  href: string,
  identity: MarketReadingIdentity,
  sectionId?: string,
) {
  const before = new URL(href);
  const after = new URL(window.location.href);
  const fragment = sectionId === undefined ? null : parseMarketFragmentTarget(after.href);
  const current =
    sectionId === undefined ? parseMarketUnfragmentedIdentity(after.href) : fragment?.identity;
  if (
    !current ||
    before.origin !== after.origin ||
    before.pathname !== after.pathname ||
    before.hash !== after.hash ||
    (sectionId !== undefined && fragment?.sectionId !== sectionId) ||
    current.scope !== identity.scope ||
    current.instrumentId !== identity.instrumentId
  )
    return false;
  for (const name of new Set(before.searchParams.keys())) {
    const previous = before.searchParams.getAll(name);
    const next = after.searchParams.getAll(name);
    if (previous.length !== next.length || previous.some((value, index) => value !== next[index]))
      return false;
  }
  const families = ['market_experiment_', 'market_observation_'];
  const existing = [...before.searchParams.keys()];
  return [...after.searchParams.keys()].every((name) => {
    if (before.searchParams.has(name)) return true;
    return families.some(
      (family) => name.startsWith(family) && !existing.some((key) => key.startsWith(family)),
    );
  });
}

function reloadedMarketEntryScroll(): number | undefined {
  const navigation = performance.getEntriesByType?.('navigation')[0] as
    | PerformanceNavigationTiming
    | undefined;
  const state = window.history.state;
  const key = historyEntryKey(state);
  if (
    (navigation?.type !== 'reload' && navigation?.type !== 'back_forward') ||
    key === null ||
    state.laicaiEntryScrollKey !== key
  )
    return undefined;
  const top = state.laicaiEntryScroll;
  return typeof top === 'number' && Number.isFinite(top) && top >= 0 && top <= 10_000_000
    ? top
    : undefined;
}
type Preferences = {
  range: Range;
  showMa: boolean;
  intro: boolean;
  metrics: boolean;
  formula: boolean;
  sources: boolean;
  rows: string[];
};
const defaultPreferences: Preferences = {
  range: '3m',
  showMa: false,
  intro: false,
  metrics: false,
  formula: false,
  sources: false,
  rows: [],
};

function useStoredState<T>(key: string, fallback: T, validate?: (value: unknown) => boolean) {
  const [value, setValue] = useState(() => {
    const saved = readSession(key, fallback);
    return validate && !validate(saved) ? fallback : saved;
  });
  useEffect(() => writeSession(key, value), [key, value]);
  return [value, setValue] as const;
}

function Badge({
  children,
  tone = 'blue',
}: {
  children: ReactNode;
  tone?: 'blue' | 'neutral' | 'positive' | 'amber' | 'green';
}) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

function InlineToggle({
  expanded,
  onClick,
  children,
  controls,
}: {
  expanded: boolean;
  onClick: () => void;
  children: ReactNode;
  controls: string;
}) {
  return (
    <Button
      variant="link"
      size="small"
      onClick={onClick}
      aria-expanded={expanded}
      aria-controls={controls}
    >
      {children}
      <ChevronDown size={14} className={expanded ? 'rotate-180' : ''} />
    </Button>
  );
}

function StateNotice({
  title,
  children,
  error = false,
  onRetry,
}: {
  title: string;
  children: ReactNode;
  error?: boolean;
  onRetry?: () => void;
}) {
  return (
    <div className={`state-notice ${error ? 'state-error' : ''}`} role={error ? 'alert' : 'status'}>
      <div className="state-icon">{error ? <RefreshCw size={20} /> : <Database size={20} />}</div>
      <div>
        <h3>{title}</h3>
        <p>{children}</p>
        {onRetry && (
          <Button variant="outline" size="small" onClick={onRetry}>
            <RefreshCw size={13} />
            重试此区块
          </Button>
        )}
      </div>
    </div>
  );
}

function MetricGrid({ metrics, className = '' }: { metrics: Metric[]; className?: string }) {
  return (
    <dl className={`metric-grid ${className}`}>
      {metrics.map((metric) => (
        <div key={metric.label}>
          <dt>{metric.label}</dt>
          <dd>
            {metric.value}
            <span>{metric.unit}</span>
          </dd>
          {metric.note && <p>{metric.note}</p>}
        </div>
      ))}
    </dl>
  );
}

function DeferredSection({
  id,
  children,
}: {
  id: string;
  children: (enabled: boolean) => ReactNode;
}) {
  const ref = useRef<HTMLElement>(null);
  const [enabled, setEnabled] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setEnabled(true);
          observer.disconnect();
        }
      },
      { rootMargin: '400px' },
    );
    if (ref.current) observer.observe(ref.current);
    const reveal = () => {
      if (window.location.hash === `#${id}`) setEnabled(true);
    };
    reveal();
    window.addEventListener('hashchange', reveal);
    return () => {
      observer.disconnect();
      window.removeEventListener('hashchange', reveal);
    };
  }, [id]);
  return (
    <section id={id} ref={ref} className="panel detail-section" aria-labelledby={`${id}-title`}>
      {children(enabled)}
    </section>
  );
}

function SectionTitle({
  id,
  title,
  kicker,
  children,
}: {
  id: string;
  title: string;
  kicker?: string;
  children?: ReactNode;
}) {
  return (
    <div className="section-heading">
      <div className="section-heading-label">
        <h2 id={`${id}-title`}>{title}</h2>
        {kicker && <span className="section-kicker">{kicker}</span>}
      </div>
      {children}
    </div>
  );
}

function ProfileSection({
  asset,
  prefs,
  update,
  scenario,
}: {
  asset: Asset;
  prefs: Preferences;
  update: (patch: Partial<Preferences>) => void;
  scenario: Scenario;
}) {
  return (
    <DeferredSection id="profile">
      {(enabled) => (
        <ProfileContent
          asset={asset}
          prefs={prefs}
          update={update}
          scenario={scenario}
          enabled={enabled}
        />
      )}
    </DeferredSection>
  );
}

function ProfileContent({
  asset,
  prefs,
  update,
  enabled,
}: {
  asset: Asset;
  prefs: Preferences;
  update: (patch: Partial<Preferences>) => void;
  scenario: Scenario;
  enabled: boolean;
}) {
  const query = useQuery({
    queryKey: ['demo', asset.id, FIXTURE_VERSION, 'profile'],
    queryFn: ({ signal }) => fixtureQuery(asset, signal),
    enabled,
  });
  return (
    <>
      <SectionTitle
        id="profile"
        title={asset.kind === 'stock' ? '公司概览' : '基金概览'}
        kicker="示例资料 · 截至 2026-06-30"
      />
      {!query.data ? (
        <div className="skeleton section-skeleton" aria-label="资料加载中" />
      ) : (
        <div className="profile-layout">
          <div className="profile-copy">
            <dl>
              <div>
                <dt>{asset.kind === 'stock' ? '所属行业' : '跟踪指数'}</dt>
                <dd>{asset.classification}</dd>
              </div>
              <div>
                <dt>{asset.kind === 'stock' ? '公司简介' : '基金简介'}</dt>
                <dd className="intro-copy">
                  {asset.intro}
                  {prefs.intro && (
                    <p id="profile-long" className="expanded-copy">
                      {asset.extendedIntro}
                    </p>
                  )}
                  <InlineToggle
                    expanded={prefs.intro}
                    onClick={() => update({ intro: !prefs.intro })}
                    controls="profile-long"
                  >
                    {prefs.intro ? '收起完整简介' : '展开完整简介'}
                  </InlineToggle>
                </dd>
              </div>
            </dl>
          </div>
          <div className="trading-data">
            <MetricGrid metrics={asset.trading} className="trading-grid" />
            {prefs.metrics && (
              <div id="extra-metrics">
                <MetricGrid metrics={asset.additional} className="trading-grid extra-metrics" />
              </div>
            )}
            <InlineToggle
              expanded={prefs.metrics}
              onClick={() => update({ metrics: !prefs.metrics })}
              controls="extra-metrics"
            >
              {prefs.metrics ? '收起补充指标' : '展开更多指标'}
            </InlineToggle>
          </div>
        </div>
      )}
    </>
  );
}

function DistributionSection({
  asset,
  prefs,
  update,
  scenario,
}: {
  asset: Asset;
  prefs: Preferences;
  update: (patch: Partial<Preferences>) => void;
  scenario: Scenario;
}) {
  return (
    <DeferredSection id="distributions">
      {(enabled) => (
        <DistributionContent
          asset={asset}
          prefs={prefs}
          update={update}
          scenario={scenario}
          enabled={enabled}
        />
      )}
    </DeferredSection>
  );
}

function DistributionContent({
  asset,
  prefs,
  update,
  scenario,
  enabled,
}: {
  asset: Asset;
  prefs: Preferences;
  update: (patch: Partial<Preferences>) => void;
  scenario: Scenario;
  enabled: boolean;
}) {
  const [recovered, setRecovered] = useState(false);
  const query = useInfiniteQuery({
    queryKey: ['demo', asset.id, FIXTURE_VERSION, 'distributions', scenario, recovered],
    enabled: enabled && asset.kind === 'stock',
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) =>
      fixtureQuery(
        scenario === 'empty'
          ? []
          : DISTRIBUTIONS.slice(pageParam, pageParam + (pageParam === 0 ? 2 : 20)),
        signal,
      ),
    getNextPageParam: (_, pages) => {
      const count = pages.flat().length;
      return count < DISTRIBUTIONS.length && scenario !== 'empty' ? count : undefined;
    },
  });
  const rows = query.data?.pages.flat() ?? [];
  const hasError = scenario === 'error' && !recovered;
  return (
    <>
      <SectionTitle id="distributions" title={asset.kind === 'stock' ? '分红记录' : '基金分配'}>
        {asset.kind === 'stock' && (
          <InlineToggle
            expanded={prefs.formula}
            onClick={() => update({ formula: !prefs.formula })}
            controls="distribution-formula"
          >
            统计口径
          </InlineToggle>
        )}
      </SectionTitle>
      {asset.kind === 'etf' ? (
        <StateNotice title="分配覆盖尚未验证">
          该 ETF 示例不提供完整分配记录，因此不展示分配率；“没有数据”不代表“没有分配”。
        </StateNotice>
      ) : hasError ? (
        <StateNotice title="分红资料暂时无法获取" error onRetry={() => setRecovered(true)}>
          演示局部失败场景。行情与观察仍可阅读，重试仅恢复此区块。
        </StateNotice>
      ) : !query.data ? (
        <div className="skeleton section-skeleton" aria-label="分红记录加载中" />
      ) : (
        <>
          <div className="distribution-summary">
            <span>
              近 12 个月每股现金分红{' '}
              <strong>
                {scenario === 'empty' ? '0.000' : '1.363'} <small>元</small>
              </strong>
            </span>
            <i />
            <span>
              股息率 TTM（税前）{' '}
              <strong>
                {scenario === 'empty' ? '0.00' : '3.20'}
                <small>%</small>
              </strong>
            </span>
            <Badge tone="neutral">演示 · 覆盖完整</Badge>
          </div>
          {rows.length ? (
            <div className="record-table">
              <div className="record-header dividend-columns">
                <span>报告期</span>
                <span>现金分红方案（税前）</span>
                <span>除息日</span>
                <span>实施状态</span>
              </div>
              {rows.map((row) => (
                <div className="record-row dividend-columns" key={row.id}>
                  <strong>{row.period}</strong>
                  <span>{row.amount}</span>
                  <span className="record-date">{row.exDate}</span>
                  <span className="implemented">
                    <Check size={13} />
                    {row.status}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <StateNotice title="覆盖期内没有现金分红">
              此演示夹具明确覆盖 2025-09-16 至 2026-09-15，已验证无现金分红，因此股息率为 0.00%。
            </StateNotice>
          )}
          {query.hasNextPage && (
            <div className="load-more">
              <Button
                variant="link"
                onClick={() => query.fetchNextPage()}
                disabled={query.isFetchingNextPage}
              >
                {query.isFetchingNextPage ? (
                  <LoaderCircle className="spin" size={14} />
                ) : (
                  <ChevronDown size={14} />
                )}
                展开更多分红记录
                <span className="count-label">
                  {rows.length} / {DISTRIBUTIONS.length}
                </span>
              </Button>
            </div>
          )}
        </>
      )}
      {prefs.formula && (
        <div id="distribution-formula" className="inline-detail">
          <h3>同一价格时点，同一股份口径</h3>
          <p>
            按除息日落在截至日向前 12 个自然月内、在当时已知并实施的税前每股现金分红合计，除以
            2026-09-15 的不复权收盘价。示例：
            {scenario === 'empty' ? '0.000 ÷ 42.60 = 0.00%' : '1.363 ÷ 42.60 ≈ 3.20%'}。
          </p>
          <p>
            已公告未实施不计入；本示例不包含特别股息及拆合股。覆盖未知时不填零；股息率不等于利润分红支付率。
          </p>
        </div>
      )}
      <p className="section-footnote">所有方案均为固定演示数据，不代表未来收益。</p>
    </>
  );
}

function ObservationsSection({
  asset,
  scenario,
  prefs,
  update,
}: {
  asset: Asset;
  scenario: Scenario;
  prefs: Preferences;
  update: (patch: Partial<Preferences>) => void;
}) {
  return (
    <DeferredSection id="observations">
      {(enabled) => (
        <ObservationsContent
          asset={asset}
          scenario={scenario}
          prefs={prefs}
          update={update}
          enabled={enabled}
        />
      )}
    </DeferredSection>
  );
}

function ObservationsContent({
  asset,
  scenario,
  prefs,
  update,
  enabled,
}: {
  asset: Asset;
  scenario: Scenario;
  prefs: Preferences;
  update: (patch: Partial<Preferences>) => void;
  enabled: boolean;
}) {
  const all = makeObservations(asset, scenario);
  const query = useInfiniteQuery({
    queryKey: ['demo', asset.id, FIXTURE_VERSION, 'observations', scenario],
    enabled,
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) =>
      fixtureQuery(all.slice(pageParam, pageParam + (pageParam === 0 ? 3 : 20)), signal),
    getNextPageParam: (_, pages) => {
      const count = pages.flat().length;
      return count < all.length ? count : undefined;
    },
  });
  const rows = query.data?.pages.flat() ?? [];
  return (
    <>
      <SectionTitle id="observations" title="策略依据与观察记录" kicker="双均线趋势 v1.0" />
      <div className="rule-summary">
        <span className="rule-dot" />
        <span>MA5 &gt; MA20 时偏多，否则中性</span>
        <span className="rule-divider" />
        <span>参数 5 / 20 交易日</span>
        <Badge tone="neutral">趋势观察 · 非预测</Badge>
      </div>
      {!query.data ? (
        <div className="skeleton section-skeleton" aria-label="观察记录加载中" />
      ) : !rows.length ? (
        <StateNotice
          title={scenario === 'insufficient' ? '有效样本不足 20 条' : '暂时没有观察记录'}
        >
          {scenario === 'insufficient'
            ? '样本不足时不输出正常判断，不以缺失值填零计算均线。'
            : '当前演示场景没有已生成的观察；未生成不等于中性。'}
        </StateNotice>
      ) : (
        <div className="record-table">
          <div className="record-header observation-columns">
            <span>行情交易日 / 生成时间</span>
            <span>判断</span>
            <span>观察依据</span>
            <span>输入记录</span>
          </div>
          {rows.map((row) => (
            <div key={row.id} className="observation-group">
              <div className="record-row observation-columns">
                <div>
                  <strong>{row.date}</strong>
                  <small className="generated-time">生成于 {row.generatedAt.slice(5, 16)}</small>
                </div>
                <span>
                  <Badge tone={row.state === '偏多' ? 'positive' : 'neutral'}>{row.state}</Badge>
                </span>
                <span>
                  {row.state === '偏多' ? '短期均线高于长期均线' : '短期均线未高于长期均线'}
                </span>
                <InlineToggle
                  expanded={prefs.rows.includes(row.id)}
                  onClick={() =>
                    update({
                      rows: prefs.rows.includes(row.id)
                        ? prefs.rows.filter((id) => id !== row.id)
                        : [...prefs.rows, row.id],
                    })
                  }
                  controls={`input-${row.id}`}
                >
                  {prefs.rows.includes(row.id) ? '收起依据' : '查看依据'}
                </InlineToggle>
              </div>
              {prefs.rows.includes(row.id) && (
                <div id={`input-${row.id}`} className="inline-detail observation-detail">
                  <div>
                    <strong>MA5</strong> {row.ma5}
                    <span className="rule-divider" />
                    <strong>MA20</strong> {row.ma20}
                  </div>
                  <p>输入截至 {row.date} · 演示完成日线 · 不复权 · 固定版本 v1.0</p>
                  <code>snapshot: {row.snapshot}</code>
                  <p>这是可重复的视觉测试夹具，不是实际产生的研究运行或市场历史记录。</p>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
      {query.hasNextPage && (
        <div className="load-more">
          <Button
            variant="link"
            onClick={() => query.fetchNextPage()}
            disabled={query.isFetchingNextPage}
          >
            {query.isFetchingNextPage ? (
              <LoaderCircle className="spin" size={14} />
            ) : (
              <ChevronDown size={14} />
            )}
            展开更多观察记录
            <span className="count-label">
              {rows.length} / {all.length}
            </span>
          </Button>
        </div>
      )}
    </>
  );
}

function SourcesSection({
  prefs,
  update,
}: {
  prefs: Preferences;
  update: (patch: Partial<Preferences>) => void;
}) {
  return (
    <section id="sources" className="panel detail-section" aria-labelledby="sources-title">
      <SectionTitle id="sources" title="数据来源与计算口径">
        <InlineToggle
          expanded={prefs.sources}
          onClick={() => update({ sources: !prefs.sources })}
          controls="source-details"
        >
          {prefs.sources ? '收起详情' : '展开详情'}
        </InlineToggle>
      </SectionTitle>
      <div className="source-summary">
        <span>
          <FlaskConical size={15} />
          本地固定演示夹具
        </span>
        <span>
          <ShieldCheck size={15} />
          无真实数据源连接
        </span>
        <span>
          <Layers3 size={15} />
          日线 · 不复权
        </span>
      </div>
      <p className="muted source-description">
        页面用于验证展示与交互；数据不对应真实证券，不可用于投资决策。不复权走势可能受除权除息影响，不代表总回报。
      </p>
      {prefs.sources && (
        <div id="source-details" className="inline-detail">
          <dl className="source-fields">
            <div>
              <dt>行情截止</dt>
              <dd>2026-09-15 收盘（演示）</dd>
            </div>
            <div>
              <dt>资料报告期</dt>
              <dd>2026 中报 / 2026-06-30</dd>
            </div>
            <div>
              <dt>数据集版本</dt>
              <dd>
                <code>{FIXTURE_VERSION}</code>
              </dd>
            </div>
            <div>
              <dt>生成时间含义</dt>
              <dd>演示记录的固定示例时间，非后台实际运行</dd>
            </div>
          </dl>
          <p>
            真实模式与演示模式隔离。真实数据源未接入时，不使用这些数值兜底；公司资料、分配历史保留独立时点。
          </p>
        </div>
      )}
    </section>
  );
}

function Market({
  assetId,
  scenario,
  onStrategy,
}: {
  assetId: AssetId;
  scenario: Scenario;
  onStrategy: () => void;
}) {
  const asset = ASSETS[assetId];
  const [preferences, setPreferences] = useStoredState<Record<AssetId, Preferences>>(
    'laicai.preferences',
    {
      'demo-stock': { ...defaultPreferences },
      'demo-etf': { ...defaultPreferences },
    },
    (value) => {
      if (!value || typeof value !== 'object') return false;
      return ['demo-stock', 'demo-etf'].every((id) => {
        const p = (value as Record<string, Preferences>)[id];
        return (
          p &&
          ['3m', '1y', 'all'].includes(p.range) &&
          ['showMa', 'intro', 'metrics', 'formula', 'sources'].every(
            (field) => typeof p[field as keyof Preferences] === 'boolean',
          ) &&
          Array.isArray(p.rows) &&
          p.rows.every((row) => typeof row === 'string')
        );
      });
    },
  );
  const [range, setRange] = useStoredState<Range>(
    'laicai.range',
    preferences[assetId].range,
    (value) => value === '3m' || value === '1y' || value === 'all',
  );
  const prefs = { ...preferences[assetId], range };
  const update = (patch: Partial<Preferences>) => {
    if (patch.range) setRange(patch.range);
    setPreferences((old) => ({
      ...old,
      [assetId]: { ...old[assetId], ...patch },
    }));
  };
  const [activeSection, setActiveSection] = useState('trend');
  const query = useQuery({
    queryKey: ['demo', assetId, FIXTURE_VERSION, 'core', prefs.range, scenario],
    queryFn: ({ signal }) =>
      fixtureQuery(
        {
          asset,
          bars: barsForRange(asset, prefs.range, scenario),
          latest: makeObservations(asset, scenario)[0],
        },
        signal,
      ),
  });
  useEffect(() => {
    let frame = 0;
    const recalculate = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const offset = window.innerWidth < 640 ? 184 : 162;
        let current = 'trend';
        for (const id of ['trend', 'profile', 'distributions', 'observations', 'sources']) {
          const element = document.getElementById(id);
          if (
            element &&
            element.getBoundingClientRect().top <= offset &&
            element.getBoundingClientRect().height > 0
          )
            current = id;
        }
        setActiveSection(current);
      });
    };
    recalculate();
    window.addEventListener('scroll', recalculate, { passive: true });
    window.addEventListener('resize', recalculate);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('scroll', recalculate);
      window.removeEventListener('resize', recalculate);
    };
  }, [assetId, scenario]);
  const pending = !query.data || scenario === 'loading';
  const latest = query.data?.latest;
  const insufficient = scenario === 'insufficient' || scenario === 'empty';
  const coreMetrics = asset.metrics.map((metric) =>
    scenario === 'empty' && metric.label === '股息率 TTM（税前）'
      ? { ...metric, value: '0.00' }
      : metric,
  );
  const chartFooter = (scale: PriceScale) => (
    <div className="chart-footer">
      <span>
        <i className="legend-dot" />
        {scale === 'index' ? '价格指数' : '收盘价'}
        {prefs.showMa && (
          <>
            <i className="legend-dot ma5" />
            {scale === 'index' ? 'MA5 指数' : 'MA5'}
            <i className="legend-dot ma20" />
            {scale === 'index' ? 'MA20 指数' : 'MA20'}
          </>
        )}
      </span>
      <span>演示曲线 · 非真实行情</span>
    </div>
  );
  return (
    <>
      <section className="panel quote-panel" aria-labelledby="asset-name">
        <div className="quote-heading">
          <div className="asset-identity">
            <span className="asset-monogram">{asset.kind === 'stock' ? '股' : '基'}</span>
            <div>
              <div className="asset-name-row">
                <h1 id="asset-name">{asset.name}</h1>
                <Badge tone="neutral">{asset.kind === 'stock' ? '个股示例' : 'ETF 示例'}</Badge>
              </div>
              <p>
                {asset.code}
                {asset.kind === 'etf' ? ' · 跟踪示例宽基指数' : ' · 专用设备'}
              </p>
            </div>
          </div>
          <div className="quote-time">
            <span className="status-dot" />
            日频 · 截至 {AS_OF} 收盘
          </div>
        </div>
        <div className="quote-bottom">
          <div className="primary-price">
            <span className="metric-label">
              收盘价 <span className="price-currency">CNY</span>
            </span>
            {pending ? (
              <div className="skeleton price-skeleton" aria-label="行情加载中" />
            ) : (
              <div className="price-line">
                <strong>{asset.price}</strong>
                <div className="price-change">
                  <ArrowUpRight size={17} />
                  <span>{asset.change}</span>
                  <span>{asset.percent}</span>
                </div>
              </div>
            )}
          </div>
          <MetricGrid
            metrics={
              pending
                ? coreMetrics.map((metric) => ({
                    ...metric,
                    value: '—',
                    unit: '',
                    note: '加载中',
                  }))
                : coreMetrics
            }
            className="core-metrics"
          />
        </div>
      </section>
      {scenario === 'stale' && (
        <div className="quality-banner" role="status">
          <CircleHelp size={16} />
          <span>
            <strong>行情已过期 · 最新观察尚未生成</strong> 当前保留的报价截至 09-15，观察对应
            09-14；这是一组过期状态演示。
          </span>
        </div>
      )}
      {scenario === 'insufficient' && (
        <div className="quality-banner" role="status">
          <CircleHelp size={16} />
          <span>
            <strong>策略样本不足</strong> 当前有效样本少于 20 条，暂不生成趋势判断。
          </span>
        </div>
      )}
      <nav className="section-nav" aria-label="本页内容">
        {[
          ['trend', '走势与策略'],
          ['profile', asset.kind === 'stock' ? '公司概览' : '基金概览'],
          ['distributions', asset.kind === 'stock' ? '分红记录' : '基金分配'],
          ['observations', '观察记录'],
          ['sources', '数据口径'],
        ].map(([id, label]) => (
          <a
            key={id}
            href={`#${id}`}
            onClick={() => setActiveSection(id)}
            className={activeSection === id ? 'active' : ''}
            aria-current={activeSection === id ? 'location' : undefined}
          >
            {label}
          </a>
        ))}
      </nav>
      <section id="trend" className="trend-layout" aria-label="走势与策略">
        <div className="panel chart-panel">
          <div className="chart-heading">
            <div>
              <h2>价格走势</h2>
              <span className="chart-subtitle">
                原始数据口径：日线 · 不复权 <span className="chart-unit">/ CNY</span>
              </span>
            </div>
            <div className="chart-tools">
              <div className="segmented" aria-label="图表区间">
                {(
                  [
                    ['3m', '3 个月'],
                    ['1y', '1 年'],
                    ['all', '全部'],
                  ] as const
                ).map(([value, label]) => (
                  <button
                    key={value}
                    onClick={() => update({ range: value })}
                    aria-pressed={prefs.range === value}
                    className={prefs.range === value ? 'selected' : ''}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <Button
                variant="outline"
                size="small"
                aria-pressed={prefs.showMa}
                onClick={() => update({ showMa: !prefs.showMa })}
              >
                <TrendingUp size={14} />
                均线{prefs.showMa && <Check size={12} />}
              </Button>
            </div>
          </div>
          {pending ? (
            <>
              <div className="chart-loading" role="status">
                <LoaderCircle className="spin" size={24} />
                <span>正在加载演示行情</span>
              </div>
              {chartFooter('price')}
            </>
          ) : (
            <Suspense
              fallback={
                <>
                  <div className="chart-loading" role="status">
                    正在准备图表…
                  </div>
                  {chartFooter('price')}
                </>
              }
            >
              <PriceChart
                viewIdentity={JSON.stringify([
                  'demo',
                  assetId,
                  FIXTURE_VERSION,
                  scenario,
                  prefs.range,
                ])}
                bars={query.data!.bars}
                allBars={scenario === 'insufficient' ? query.data!.bars : asset.bars}
                showMa={prefs.showMa}
                precision={asset.kind === 'stock' ? 2 : 3}
                renderFooter={chartFooter}
              />
            </Suspense>
          )}
        </div>
        <aside className="panel strategy-card">
          <div className="eyebrow">
            当前策略 <span className="tiny-tag">v1.0</span>
          </div>
          <div className="strategy-title">
            <h2>双均线趋势</h2>
            <Badge
              tone={insufficient ? 'neutral' : latest?.state === '偏多' ? 'positive' : 'neutral'}
            >
              {pending ? '加载中' : insufficient ? '暂无判断' : latest?.state}
            </Badge>
          </div>
          <p className="strategy-description">
            {pending
              ? '正在加载策略摘要'
              : insufficient
                ? '等待完整的已完成日线输入'
                : latest?.state === '偏多'
                  ? '短期均线高于长期均线'
                  : '短期均线未高于长期均线'}
          </p>
          <div className="strategy-comparison">
            <div>
              <span>短期均线</span>
              <strong>
                {pending || insufficient ? '—' : latest?.ma5}
                <small>MA5</small>
              </strong>
            </div>
            <div>
              <span>长期均线</span>
              <strong>
                {pending || insufficient ? '—' : latest?.ma20}
                <small>MA20</small>
              </strong>
            </div>
          </div>
          <dl className="strategy-meta">
            <div>
              <dt>观察频率</dt>
              <dd>每个交易日</dd>
            </div>
            <div>
              <dt>行情交易日</dt>
              <dd>{pending || insufficient ? '—' : latest?.date}</dd>
            </div>
            <div>
              <dt>实际生成时间</dt>
              <dd>
                {pending || insufficient ? '—' : latest?.generatedAt.slice(5, 16)}{' '}
                <small>示例</small>
              </dd>
            </div>
          </dl>
          <Button variant="outline" className="strategy-link" onClick={onStrategy}>
            查看策略
            <ArrowRight size={15} />
          </Button>
          <a href="#observations" className="strategy-detail-link">
            下方查看判断依据 <ArrowDown size={13} />
          </a>
          <p className="strategy-disclaimer">仅观察价格趋势，不预测未来涨跌。</p>
        </aside>
      </section>
      <div className="detail-stack">
        <ProfileSection
          key={`profile-${asset.id}`}
          asset={asset}
          prefs={prefs}
          update={update}
          scenario={scenario}
        />
        <DistributionSection
          key={`distribution-${asset.id}-${scenario}`}
          asset={asset}
          prefs={prefs}
          update={update}
          scenario={scenario}
        />
        <ObservationsSection asset={asset} scenario={scenario} prefs={prefs} update={update} />
        <SourcesSection prefs={prefs} update={update} />
      </div>
    </>
  );
}

function Strategies({ asset, mode, onBack }: { asset: Asset; mode: DataMode; onBack: () => void }) {
  return (
    <div className="secondary-page">
      <Button variant="link" onClick={onBack}>
        <ArrowLeft size={15} />
        {mode === 'demo' ? `返回 ${asset.name} 行情` : '返回当前品种'}
      </Button>
      <div className="page-title">
        <span className="eyebrow">RESEARCH / 策略观察</span>
        <h1>让每一次判断，都有依据。</h1>
        <p>先理解规则与输入，再看结果。当前版本只观察价格趋势，不产生交易指令。</p>
      </div>
      <section className="panel strategy-explanation">
        <div className="strategy-explanation-heading">
          <div className="strategy-symbol">
            <TrendingUp size={27} />
          </div>
          <div>
            <h2>双均线趋势</h2>
            <p>固定规则 · MA5 / MA20 · v1.0</p>
          </div>
          <Badge tone="blue">观察策略</Badge>
        </div>
        <div className="formula-block">
          <span>MA5</span>
          <strong>&gt;</strong>
          <span>MA20</span>
          <ArrowRight size={22} />
          <Badge tone="positive">偏多</Badge>
          <small>否则为中性</small>
        </div>
        <div className="strategy-spec-grid">
          <div>
            <h3>看什么</h3>
            <p>
              比较最近 5 个与 20 个有效、已完成交易日的平均收盘价，描述短期价格相对长期价格的位置。
            </p>
          </div>
          <div>
            <h3>何时不判断</h3>
            <p>不足 20 条有效样本、存在未解释缺口、输入超出截至时点，均不能产生有效观察。</p>
          </div>
          <div>
            <h3>保留什么</h3>
            <p>固定策略版本、输入快照、行情交易日与真实生成时间。修订研究另存，旧观察不可覆盖。</p>
          </div>
        </div>
        <div className="inline-detail">
          <h3>当前边界</h3>
          <p>
            {mode === 'demo' ? '目前展示的是固定演示夹具，' : '当前展示规则说明，'}
            并未运行真实自动采集。不复权均线可能受除权除息影响；没有预测目标，因此不提供胜率、命中率或收益曲线。
          </p>
        </div>
      </section>
      <div className="next-step-note">
        <LockKeyhole size={17} />
        <p>参数编辑、第二策略与历史回测将在后续阶段开放。正式版本不会因修改草稿而被覆盖。</p>
      </div>
    </div>
  );
}

function Simulation({
  onBack,
  mode,
  fixtureAccount,
  onLeaveGuard,
}: {
  onBack: () => void;
  mode: DataMode;
  fixtureAccount: boolean;
  onLeaveGuard?: ComponentProps<typeof SimulationWorkspace>['onLeaveGuard'];
}) {
  const accountFocus = parseAccountTarget(window.location.search);
  return (
    <div className="secondary-page">
      {mode !== 'real' && !fixtureAccount && (
        <div className="page-title">
          <span className="eyebrow">PAPER TRADING / 前瞻模拟</span>
          <h1>先建立可信记录，再开始模拟。</h1>
          <p>不把历史涨幅当作策略收益，也不回填错过的订单。</p>
        </div>
      )}
      {mode === 'real' || fixtureAccount || accountFocus.kind === 'invalid' ? (
        <DeferredPage name="模拟工作区" onBack={onBack} backLabel="返回市场观察">
          <SimulationWorkspace onBack={onBack} onLeaveGuard={onLeaveGuard} />
        </DeferredPage>
      ) : (
        <section className="panel simulation-empty">
          <div className="simulation-icon">
            <LockKeyhole size={32} strokeWidth={1.5} />
          </div>
          <Badge tone="neutral">尚未开放</Badge>
          <h2>模拟盘正在等待前置能力</h2>
          <p>
            当前阶段专注行情与策略观察。数据门槛、执行规则与账本验证全部通过后，才能创建前瞻模拟账户。
          </p>
          <div className="simulation-gates">
            {[
              '可验证的行情与公司行动',
              '明确的成交、费用与资金规则',
              '可恢复、可追溯的持久化账本',
            ].map((label, i) => (
              <div key={label}>
                <span>0{i + 1}</span>
                {label}
                <LockKeyhole size={14} />
              </div>
            ))}
          </div>
          <Button variant="outline" onClick={onBack}>
            返回市场观察
            <ArrowRight size={15} />
          </Button>
          <small>本页没有虚构账户、初始收益或可点击的假开户流程。</small>
        </section>
      )}
    </div>
  );
}

export function App() {
  // User-entered drafts outlive keyed monitor mounts; no quote, command or permission is retained.
  const [monitorDrafts, setMonitorDrafts] = useState<MonitorDrafts>({});
  const draftNavigation = useDraftNavigationGuard();
  const {
    register: registerDraftLeaveGuard,
    request: requestDraftNavigation,
    traverse: traverseDraftNavigation,
    holdsHistory: holdsDraftHistory,
  } = draftNavigation;
  const [locationSearch, setLocationSearch] = useState(() => window.location.search);
  const [page, setPage] = useState<Page>(currentPage);
  const [assetId, setAssetId] = useStoredState<AssetId>(
    'laicai.asset',
    'demo-stock',
    (value) => value === 'demo-stock' || value === 'demo-etf',
  );
  const [storedMode, setMode] = useStoredState<DataMode>(
    'laicai.mode',
    'real',
    (value) => value === 'demo' || value === 'real',
  );
  const mode: DataMode = restorePreviewMode ? 'real' : storedMode;
  const [scenario, setScenario] = useState<Scenario>('normal');
  const [settings, setSettings] = useState(false);
  const savedScroll = useRef<Record<Page, number>>(pageScrolls(window.history.state));
  const queryClient = useQueryClient();
  const [initialMarket] = useState(() => {
    if (mode !== 'real' || currentPage() !== 'market') return null;
    const href = window.location.href;
    const fragment = parseMarketFragmentTarget(href);
    const identity = fragment ? null : parseMarketUnfragmentedIdentity(href);
    return {
      href,
      key: historyEntryKey(window.history.state),
      fragment,
      fragmentReading: fragment ? readMarketReadingPosition(fragment.identity) : null,
      startup: identity ? { identity, position: readMarketReadingPosition(identity) } : null,
      entryTop: reloadedMarketEntryScroll(),
    };
  });
  const initialMarketLocation = useRef(initialMarket);
  const [initialReport] = useState(() => {
    const href = window.location.href;
    const navigation = performance.getEntriesByType?.('navigation')[0] as
      | PerformanceNavigationTiming
      | undefined;
    const savedTop = reloadedReleaseReportScroll(window.history.state, navigation?.type);
    const intent = initialReleaseReportEntry(href, savedTop);
    if (!intent || (intent.scope === 'real' && mode !== 'real')) return null;
    return {
      href,
      key: historyEntryKey(window.history.state),
      intent,
      savedTop,
    };
  });
  const initialReportLocation = useRef(initialReport);
  const entryRestore = useRef<{
    key: string;
    href: string;
    top: number;
    reading?: {
      identity: MarketReadingIdentity;
      position: MarketReadingPosition;
    };
    fragment?: MarketFragmentTarget;
    fragmentEntryTop?: number;
    fragmentReading?: MarketReadingPosition | null;
    startup?: {
      identity: MarketReadingIdentity;
      position: MarketReadingPosition | null;
      entryTop?: number;
    };
    report?: { intent: ReleaseReportEntry; savedTop?: number };
    deadline?: number;
    secondary?: boolean;
    navigation?: boolean;
  } | null>(null);
  const readings = useRef(new Map<string, MarketReadingPosition>());
  const latestReading = useRef<ReturnType<typeof captureMarketReadingPosition>>(null);
  const unsettledReading = useRef<string | null>(null);
  const instrumentChange = useRef<{
    token: string;
    from: string | null;
  } | null>(null);
  const rememberReading = useCallback((flush = false) => {
    const captured = captureMarketReadingPosition();
    if (
      captured &&
      `${captured.identity.scope}:${captured.identity.instrumentId}` !== unsettledReading.current
    ) {
      const { identity, position } = captured;
      const name = `${identity.scope}:${identity.instrumentId}`;
      readings.current.delete(name);
      readings.current.set(name, position);
      if (readings.current.size > 100)
        readings.current.delete(readings.current.keys().next().value!);
      latestReading.current = captured;
    }
    const latest = latestReading.current;
    if (flush && latest) saveMarketReadingPosition(latest.identity, latest.position);
  }, []);
  const entryPositions = useRef(new Map<string, number>());
  const historyLocation = useRef<DraftHistoryLocation>({
    href: window.location.href,
    key: historyEntryKey(window.history.state),
    position: historyEntryPosition(window.history.state),
  });
  const restoreTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const cancelEntryRestore = useCallback(() => {
    clearTimeout(restoreTimer.current);
    restoreTimer.current = undefined;
    entryRestore.current = null;
  }, []);
  const reconcileInitialMarketLocation = useCallback(() => {
    const pending = entryRestore.current;
    const identity =
      pending?.fragment?.identity ??
      pending?.startup?.identity ??
      (pending?.navigation && !pending.secondary
        ? parseMarketUnfragmentedIdentity(pending.href)
        : null);
    if (
      !pending ||
      !identity ||
      historyEntryKey(window.history.state) !== pending.key ||
      !sameInitialMarketLocation(pending.href, identity, pending.fragment?.sectionId)
    )
      return false;
    if (pending.href !== window.location.href) {
      pending.href = window.location.href;
      historyLocation.current = {
        href: pending.href,
        key: pending.key,
        position: historyEntryPosition(window.history.state),
      };
      setLocationSearch(window.location.search);
    }
    return true;
  }, []);
  const [restoreEpoch, setRestoreEpoch] = useState(0);
  useEffect(() => {
    const key = ensureHistoryEntry();
    historyLocation.current = {
      href: window.location.href,
      key,
      position: historyEntryPosition(window.history.state),
    };
    const initial = initialMarketLocation.current;
    initialMarketLocation.current = null; // StrictMode must not create a second intent.
    const report = initialReportLocation.current;
    initialReportLocation.current = null;
    const identity = initial?.fragment?.identity ?? initial?.startup?.identity;
    if (
      initial &&
      identity &&
      (initial.fragment ||
        (initial.startup && (initial.entryTop !== undefined || initial.startup.position))) &&
      (initial.key === null || initial.key === key) &&
      sameInitialMarketLocation(initial.href, identity, initial.fragment?.sectionId)
    ) {
      entryRestore.current = {
        key,
        href: window.location.href,
        top: 0,
        fragment: initial.fragment ?? undefined,
        fragmentEntryTop: initial.fragment ? initial.entryTop : undefined,
        fragmentReading: initial.fragmentReading,
        startup: initial.startup ? { ...initial.startup, entryTop: initial.entryTop } : undefined,
        deadline: performance.now() + 5000,
      };
      unsettledReading.current = `${identity.scope}:${identity.instrumentId}`;
    }
    if (
      report &&
      report.href === window.location.href &&
      (report.key === null || report.key === key)
    ) {
      entryRestore.current = {
        key,
        href: report.href,
        top: 0,
        report: { intent: report.intent, savedTop: report.savedTop },
        secondary: true,
        deadline: performance.now() + 5000,
      };
    }
    let timer: ReturnType<typeof setTimeout> | undefined;
    let last = 0;
    const persist = (key: string, href: string) => {
      if (
        holdsDraftHistory() ||
        key !== historyEntryKey(window.history.state) ||
        href !== window.location.href ||
        entryRestore.current
      )
        return;
      const top = window.scrollY;
      if (!Number.isFinite(top) || top < 0 || top > 10_000_000) return;
      const active = currentPage();
      if (active === 'market') rememberReading(true);
      if (active !== 'strategies' || parseStrategyTarget(window.location.search).kind === 'none')
        savedScroll.current[active] = top;
      window.history.replaceState(
        {
          ...(typeof window.history.state === 'object' && window.history.state !== null
            ? window.history.state
            : {}),
          laicaiPageScroll: { ...savedScroll.current },
          laicaiEntryScroll: top,
          laicaiEntryScrollKey: key,
        },
        '',
        href,
      );
      last = performance.now();
    };
    const remember = () => {
      if (holdsDraftHistory()) return;
      clearTimeout(timer);
      const href = window.location.href;
      const key = ensureHistoryEntry();
      // Keep the last observed position synchronously; a native traversal may
      // happen before the throttled history-state write reaches its deadline.
      if (!entryRestore.current) {
        // A cancelled selection is not a read until a subsequent scroll. Merely
        // clicking another directory item must not capture its temporary layout.
        unsettledReading.current = null;
        if ((new URLSearchParams(window.location.search).get('page') ?? 'market') === 'market')
          rememberReading();
        entryPositions.current.set(key, window.scrollY);
        if (entryPositions.current.size > 100)
          entryPositions.current.delete(entryPositions.current.keys().next().value!);
      }
      if (performance.now() - last >= 150) persist(key, href);
      else timer = setTimeout(() => persist(key, href), 150);
    };
    const flush = () => {
      clearTimeout(timer);
      if (holdsDraftHistory()) return;
      persist(ensureHistoryEntry(), window.location.href);
    };
    window.addEventListener('scroll', remember, { passive: true });
    window.addEventListener('scrollend', flush);
    window.addEventListener('pagehide', flush);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('scroll', remember);
      window.removeEventListener('scrollend', flush);
      window.removeEventListener('pagehide', flush);
    };
  }, [rememberReading, holdsDraftHistory]);
  useEffect(() => {
    const target = entryRestore.current;
    if (!target) return;
    if (
      (target.reading ||
        target.fragment ||
        target.startup ||
        target.report?.intent.scope === 'real') &&
      mode !== 'real'
    )
      return cancelEntryRestore();
    const deadline = target.deadline ?? performance.now() + 5000;
    const restore = () => {
      if (entryRestore.current !== target) return;
      if ((target.fragment || target.startup) && !reconcileInitialMarketLocation())
        return cancelEntryRestore();
      if (
        target.navigation &&
        !target.secondary &&
        target.href !== window.location.href &&
        !reconcileInitialMarketLocation()
      )
        return cancelEntryRestore();
      if (
        window.location.href !== target.href ||
        historyEntryKey(window.history.state) !== target.key
      )
        return cancelEntryRestore();
      const expired = performance.now() >= deadline;
      if (target.navigation && expired) return cancelEntryRestore();
      if (target.secondary) {
        // Only the active secondary branch emits these closed markers. Hidden
        // market queries must not hold another page's entry restore open.
        if (expired || document.querySelector('[data-secondary-module-unavailable="true"]'))
          return cancelEntryRestore();
        if (document.querySelector('[data-secondary-module-pending="true"]')) {
          restoreTimer.current = setTimeout(restore, 50);
          return;
        }
      }
      if (target.report) {
        if (
          expired ||
          document.hidden ||
          !sameReleaseReportEntry(
            target.report.intent,
            window.location.href,
            target.report.savedTop,
          )
        )
          return cancelEntryRestore();
        const focuses = document.querySelectorAll('[data-release-focus-state]');
        const focus = focuses.length === 1 ? focuses[0] : null;
        const parentMatches =
          focus !== null &&
          releaseReportIdentityMatches(target.report.intent, {
            releaseId: focus.getAttribute('data-release-focus-release'),
            scope: focus.getAttribute('data-release-focus-scope'),
            instrumentId: focus.getAttribute('data-release-focus-instrument'),
          });
        if (parentMatches && focus.getAttribute('data-release-focus-state') === 'unavailable')
          return cancelEntryRestore();
        const selection = target.report.intent.report;
        const matches = document.querySelectorAll(
          selection ? '#release-backtest-report' : '#release-backtests',
        );
        const element = matches.length === 1 ? matches[0] : null;
        const state = element?.getAttribute('data-release-report-state');
        const reportMatches =
          element !== null &&
          releaseReportIdentityMatches(target.report.intent, {
            releaseId: element.getAttribute('data-release-report-release'),
            scope: element.getAttribute('data-release-report-scope'),
            instrumentId: element.getAttribute('data-release-report-instrument'),
          }) &&
          element.getAttribute('data-release-report-run') === selection?.runId &&
          element.getAttribute('data-release-report-id') === selection?.reportId;
        if (selection && reportMatches && state === 'unavailable') return cancelEntryRestore();
        const chartRequired = element?.getAttribute('data-release-report-chart-required');
        const canvas = element?.querySelector('.bt-chart canvas')?.getBoundingClientRect();
        const chartReady =
          chartRequired === 'false' ||
          (chartRequired === 'true' &&
            canvas !== undefined &&
            Number.isFinite(canvas.width) &&
            Number.isFinite(canvas.height) &&
            canvas.width > 0 &&
            canvas.height > 0);
        if (
          parentMatches &&
          focus.getAttribute('data-release-focus-state') === 'ready' &&
          element &&
          (!selection || (reportMatches && state === 'ready' && chartReady))
        ) {
          const rect = element.getBoundingClientRect();
          const margin = Number.parseFloat(getComputedStyle(element).scrollMarginTop);
          const top = releaseReportPosition({
            savedTop: target.report.savedTop,
            elementTop: rect.top,
            elementWidth: rect.width,
            scrollY: window.scrollY,
            headerBottom:
              document.querySelector('.site-header')?.getBoundingClientRect().bottom ?? 0,
            scrollMargin: Number.isFinite(margin) && margin >= 0 ? margin : 0,
            maximum: document.documentElement.scrollHeight - window.innerHeight,
          });
          if (top !== null) {
            window.scrollTo({ top, behavior: 'instant' });
            return cancelEntryRestore();
          }
        }
        restoreTimer.current = setTimeout(restore, 50);
        return;
      }
      if (target.fragment || target.startup) {
        // Missing/withdrawn initial targets never turn into a delayed fallback
        // jump. Explicit instrument selection retains its separate semantics.
        if (expired) return cancelEntryRestore();
        const identity = target.fragment?.identity ?? target.startup!.identity;
        const pending = queryClient.isFetching({
          predicate: (query) => query.queryKey.some((part) => part === identity.instrumentId),
        });
        const resolved = pending
          ? null
          : target.fragment
            ? resolveMarketFragmentPosition(target.fragment)
            : resolveMarketStartupReadingPosition(
                identity,
                target.startup!.position,
                target.startup!.entryTop,
              );
        if (resolved !== null) {
          const entryTop = target.fragment ? (target.fragmentEntryTop ?? resolved) : resolved;
          const bounded = constrainMarketQueryReadingPosition(
            identity,
            target.fragment
              ? target.fragmentEntryTop !== undefined
                ? (target.fragmentReading ?? null)
                : null
              : target.startup!.position,
            entryTop,
          );
          const clamped =
            bounded !== null && target.fragment
              ? Math.min(
                  bounded,
                  Math.max(0, document.documentElement.scrollHeight - window.innerHeight),
                )
              : bounded;
          if (clamped !== null) {
            unsettledReading.current = null;
            if (Math.abs(window.scrollY - clamped) > 1)
              window.scrollTo({ top: clamped, behavior: 'instant' });
            return cancelEntryRestore();
          }
        }
        restoreTimer.current = setTimeout(restore, 50);
        return;
      }
      const readingPending = target.reading
        ? queryClient.isFetching({
            predicate: (query) =>
              query.queryKey.some((part) => part === target.reading!.identity.instrumentId),
          }) > 0
        : false;
      let top = target.reading
        ? resolveMarketReadingPosition(
            target.reading.identity,
            readingPending && expired
              ? { sectionId: 'detail-start', offset: 0 }
              : target.reading.position,
            expired,
          )
        : target.top;
      if (top === null && expired) top = 0;
      if (target.reading && !readingPending && top !== null) {
        top = constrainMarketQueryReadingPosition(
          target.reading.identity,
          target.reading.position,
          top,
        );
        if (top === null && expired) return cancelEntryRestore();
      }
      const maximum = document.documentElement.scrollHeight - window.innerHeight;
      if (top !== null && ((!readingPending && maximum >= top) || expired)) {
        unsettledReading.current = null;
        window.scrollTo({ top, behavior: 'instant' });
        cancelEntryRestore();
      } else restoreTimer.current = setTimeout(restore, 50);
    };
    // History traversal and explicit instrument reading restore can precede the
    // asynchronous DOM. Keep their single bounded, entry-specific owner here.
    restoreTimer.current = setTimeout(restore, 0);
    window.addEventListener('wheel', cancelEntryRestore, { passive: true });
    window.addEventListener('pointerdown', cancelEntryRestore);
    window.addEventListener('keydown', cancelEntryRestore);
    const hidden = () => {
      if (target.report && document.hidden) cancelEntryRestore();
    };
    const pageHidden = () => {
      if (target.report) cancelEntryRestore();
    };
    document.addEventListener('visibilitychange', hidden);
    window.addEventListener('pagehide', pageHidden);
    return () => {
      clearTimeout(restoreTimer.current);
      restoreTimer.current = undefined;
      window.removeEventListener('wheel', cancelEntryRestore);
      window.removeEventListener('pointerdown', cancelEntryRestore);
      window.removeEventListener('keydown', cancelEntryRestore);
      document.removeEventListener('visibilitychange', hidden);
      window.removeEventListener('pagehide', pageHidden);
    };
  }, [
    locationSearch,
    restoreEpoch,
    cancelEntryRestore,
    reconcileInitialMarketLocation,
    mode,
    queryClient,
  ]);
  useEffect(() => {
    if (page !== 'market' || mode !== 'real') return;
    let pending:
      | {
          token: object;
          control: HTMLElement;
          href: string;
          key: string;
          deadline: number;
        }
      | undefined;
    const cancel = () => {
      pending = undefined;
    };
    const handle = (event: Event) => {
      const message = parseMarketQueryReadingFocus(event);
      if (!message) return;
      if (document.visibilityState !== 'visible') return cancel();
      if (message.phase === 'start') {
        const key = historyEntryKey(window.history.state);
        if (
          !key ||
          !message.control.isConnected ||
          !isMarketQueryReadingControl(message.control) ||
          document.activeElement !== message.control
        )
          return;
        cancelEntryRestore();
        pending = {
          token: message.token,
          control: message.control,
          href: window.location.href,
          key,
          deadline: performance.now() + 5000,
        };
        return;
      }
      if (!pending || message.token !== pending.token || message.control !== pending.control)
        return;
      const accepted = pending;
      cancel();
      if (
        message.phase !== 'settled' ||
        performance.now() >= accepted.deadline ||
        accepted.href !== window.location.href ||
        accepted.key !== historyEntryKey(window.history.state)
      )
        return;
      const top = resolveMarketQueryReadingFocus(accepted.control);
      if (top !== null) window.scrollTo({ top, behavior: 'instant' });
    };
    const focusChanged = () => {
      if (pending && document.activeElement !== pending.control) cancel();
    };
    const visibilityChanged = () => {
      if (document.visibilityState !== 'visible') cancel();
    };
    const inputs = ['wheel', 'pointerdown', 'keydown', 'popstate', 'hashchange'] as const;
    window.addEventListener(MARKET_QUERY_READING_FOCUS_EVENT, handle);
    inputs.forEach((name) => window.addEventListener(name, cancel));
    document.addEventListener('focusin', focusChanged);
    document.addEventListener('visibilitychange', visibilityChanged);
    return () => {
      cancel();
      window.removeEventListener(MARKET_QUERY_READING_FOCUS_EVENT, handle);
      inputs.forEach((name) => window.removeEventListener(name, cancel));
      document.removeEventListener('focusin', focusChanged);
      document.removeEventListener('visibilitychange', visibilityChanged);
    };
  }, [page, mode, cancelEntryRestore]);
  const navigateImmediately = (next: Page, target?: StrategyTarget, account?: AccountTarget) => {
    cancelEntryRestore();
    const currentKey = ensureHistoryEntry();
    entryPositions.current.set(currentKey, window.scrollY);
    // An exact read-only focus is not the strategy workspace's scroll position.
    if (page !== 'strategies' || parseStrategyTarget(locationSearch).kind === 'none')
      savedScroll.current[page] = window.scrollY;
    const navigationState = {
      ...(typeof window.history.state === 'object' && window.history.state !== null
        ? window.history.state
        : {}),
      laicaiPageScroll: { ...savedScroll.current },
    };
    window.history.replaceState(
      {
        ...navigationState,
        laicaiEntryScroll: window.scrollY,
        laicaiEntryScrollKey: currentKey,
      },
      '',
      window.location.href,
    );
    setPage(next);
    const url = new URL(
      account && next === 'simulation'
        ? accountTargetUrl(account)
        : target && next === 'strategies'
          ? strategyTargetUrl(target)
          : window.location.href,
      window.location.href,
    );
    if (!target || next !== 'strategies') clearStrategyFocus(url.searchParams);
    if (next === 'market' || next === 'monitor') clearAccountFocus(url.searchParams);
    url.searchParams.set('page', next);
    url.hash = '';
    setLocationSearch(url.search);
    const top =
      (target && next === 'strategies') || (account && next === 'simulation')
        ? 0
        : savedScroll.current[next];
    pushHistoryEntry(url, { ...navigationState, laicaiEntryScroll: top });
    historyLocation.current = {
      href: window.location.href,
      key: historyEntryKey(window.history.state),
      position: historyEntryPosition(window.history.state),
    };
    if (top > 0) {
      entryRestore.current = {
        key: ensureHistoryEntry(),
        href: window.location.href,
        top,
        secondary: next !== 'market',
        navigation: true,
        deadline: performance.now() + 5000,
      };
      setRestoreEpoch((epoch) => epoch + 1);
    } else {
      requestAnimationFrame(() => window.scrollTo({ top, behavior: 'instant' }));
    }
  };
  const navigate = (next: Page, target?: StrategyTarget, account?: AccountTarget) => {
    const run = () => navigateImmediately(next, target, account);
    // Clicking the workspace tab again does not replace the editor identity.
    if (page === 'strategies' && next === 'strategies' && !target) run();
    else requestDraftNavigation(run);
  };
  const selectReleaseReport = (
    owner: Extract<StrategyTarget, { kind: 'release' }>,
    report: ReleaseReportTarget | null,
  ) => {
    if (owner.scope === 'real' && mode !== 'real') return;
    const run = () => {
      const current = parseStrategyTarget(window.location.search);
      const href = releaseReportTargetUrl(owner, report);
      if (current.kind !== 'release' || href === null) return;
      if (
        (current.report?.runId ?? null) === (report?.runId ?? null) &&
        (current.report?.reportId ?? null) === (report?.reportId ?? null)
      )
        return;
      cancelEntryRestore();
      const currentKey = ensureHistoryEntry();
      const top = window.scrollY;
      entryPositions.current.set(currentKey, top);
      const state: Record<string, unknown> =
        typeof window.history.state === 'object' && window.history.state !== null
          ? { ...window.history.state }
          : {};
      window.history.replaceState(
        { ...state, laicaiEntryScroll: top, laicaiEntryScrollKey: currentKey },
        '',
        window.location.href,
      );
      // The old entry retains its reading. The new report entry has no saved
      // position until this document actually records one under its new key.
      delete state.laicaiEntryScroll;
      delete state.laicaiEntryScrollKey;
      pushHistoryEntry(href, state);
      const key = historyEntryKey(window.history.state)!;
      historyLocation.current = {
        href: window.location.href,
        key,
        position: historyEntryPosition(window.history.state),
      };
      setLocationSearch(window.location.search);
      entryRestore.current = {
        key,
        href: window.location.href,
        top: 0,
        report: { intent: { ...releaseReportEntry(current), report } },
        secondary: true,
        navigation: true,
        deadline: performance.now() + 5000,
      };
      setRestoreEpoch((epoch) => epoch + 1);
    };
    requestDraftNavigation(run);
  };
  useEffect(() => {
    const onPopState = (event: Event) => {
      if (instrumentChange.current) return;
      const params = new URLSearchParams(window.location.search);
      const sameEditor =
        params.get('page') === 'strategies' &&
        mode === 'real' &&
        parseStrategyTarget(window.location.search).kind === 'none' &&
        !['prediction_release', 'prediction_scope', 'prediction_mode'].some((key) =>
          params.has(key),
        ) &&
        strategyOverviewScope(window.location.search) !== null;
      const guarded = traverseDraftNavigation(
        historyLocation.current,
        !sameEditor,
        () => onPopState(event),
        entryPositions.current.get(historyLocation.current.key ?? '') ?? window.scrollY,
      );
      if (guarded.blocked) {
        cancelEntryRestore();
        if (guarded.restoreTop !== undefined) {
          const top = guarded.restoreTop;
          requestAnimationFrame(() => window.scrollTo({ top, behavior: 'instant' }));
        }
        return;
      }
      const initialPending =
        entryRestore.current?.fragment ||
        entryRestore.current?.startup ||
        (entryRestore.current?.navigation && !entryRestore.current.secondary);
      if (event.type === MARKET_STRATEGY_SELECTION_EVENT && !initialPending) return;
      if (
        (event.type === MARKET_EXPERIMENT_SELECTION_EVENT ||
          event.type === MARKET_STRATEGY_SELECTION_EVENT) &&
        initialPending &&
        reconcileInitialMarketLocation()
      )
        return;
      // Chromium can emit popstate(state: null) for reactivating the current
      // fragment while history.state retains this same entry. Do not replay
      // its pre-click position over the UA's fragment scroll. A different key
      // still restores normally, including entries with exactly equal URLs.
      if (
        event.type === 'popstate' &&
        historyLocation.current.href === window.location.href &&
        historyLocation.current.key !== null &&
        historyLocation.current.key === historyEntryKey(window.history.state)
      ) {
        cancelEntryRestore();
        return;
      }
      const nativeFragment =
        (event.type === 'popstate' || event.type === 'hashchange') &&
        isNativeFragmentEntry(historyLocation.current, window.location.href, window.history.state);
      // The hashchange following a handled traversal must not cancel that
      // distinct entry's restore. Browsers that emit only hashchange still work.
      if (event.type === 'hashchange' && !nativeFragment) return;
      cancelEntryRestore();
      const key = nativeFragment
        ? replaceFragmentHistoryEntry(historyLocation.current.position)
        : ensureHistoryEntry();
      historyLocation.current = {
        href: window.location.href,
        key,
        position: historyEntryPosition(window.history.state),
      };
      setLocationSearch(window.location.search);
      setPage(currentPage());
      if (event.type === 'popstate' && !nativeFragment) {
        const state = window.history.state;
        savedScroll.current = pageScrolls(state);
        const top =
          entryPositions.current.get(key) ??
          (typeof state === 'object' && state !== null ? state.laicaiEntryScroll : undefined);
        const ownedTop =
          boundedReleaseReportScroll(entryPositions.current.get(key)) ??
          reloadedReleaseReportScroll(state, 'back_forward');
        const parsedReport = initialReleaseReportEntry(window.location.href, ownedTop);
        const report =
          parsedReport && (parsedReport.scope === 'fixture' || mode === 'real')
            ? parsedReport
            : null;
        const strategy = parseStrategyTarget(window.location.search);
        const reportFragment =
          window.location.href.includes('#') &&
          strategy.kind === 'release' &&
          strategy.report !== undefined;
        if (report) {
          entryRestore.current = {
            key,
            href: window.location.href,
            top: 0,
            report: { intent: report, savedTop: ownedTop },
            secondary: true,
            deadline: performance.now() + 5000,
          };
          setRestoreEpoch((epoch) => epoch + 1);
        } else if (
          !reportFragment &&
          typeof top === 'number' &&
          Number.isFinite(top) &&
          top >= 0 &&
          top <= 10_000_000
        ) {
          const secondary = currentPage() !== 'market';
          entryRestore.current = {
            key,
            href: window.location.href,
            top,
            ...(secondary ? { secondary: true, deadline: performance.now() + 5000 } : {}),
          };
          setRestoreEpoch((epoch) => epoch + 1);
        } else entryRestore.current = null;
      }
    };
    const onInstrumentChange = (event: Event) => {
      if (!(event instanceof CustomEvent)) return;
      const intent = event.detail as MarketInstrumentChange | undefined;
      if (
        !intent ||
        (intent.phase !== 'before' && intent.phase !== 'after') ||
        typeof intent.token !== 'string' ||
        !(
          intent.target === null ||
          (typeof intent.target === 'object' &&
            intent.target !== null &&
            (intent.target.scope === 'real' || intent.target.scope === 'fixture') &&
            typeof intent.target.instrumentId === 'string' &&
            intent.target.instrumentId.length <= 80 &&
            /^[A-Z0-9]+:[A-Z0-9._-]+$/.test(intent.target.instrumentId) &&
            (intent.target.scope === 'fixture') === intent.target.instrumentId.startsWith('TEST:'))
        )
      )
        return;
      if (intent.phase === 'before') {
        rememberReading(true);
        cancelEntryRestore();
        const root = document.querySelector<HTMLElement>(
          '.real-market [data-market-reading-instrument]',
        );
        const location = parseMarketExperimentLocation(window.location.search);
        const current =
          location.kind === 'selection'
            ? location.selection
            : location.kind === 'instrument'
              ? location
              : null;
        const from = root
          ? `${root.dataset.marketReadingScope}:${root.dataset.marketReadingInstrument}`
          : current
            ? `${current.scope}:${current.instrumentId}`
            : null;
        instrumentChange.current = { token: intent.token, from };
        const currentKey = ensureHistoryEntry();
        entryPositions.current.set(currentKey, window.scrollY);
        window.history.replaceState(
          {
            ...window.history.state,
            laicaiEntryScroll: window.scrollY,
            laicaiEntryScrollKey: currentKey,
          },
          '',
          window.location.href,
        );
        return;
      }
      const before = instrumentChange.current;
      if (!before || before.token !== intent.token) return;
      instrumentChange.current = null;
      const href = window.location.href;
      const key = ensureHistoryEntry();
      const params = new URLSearchParams(window.location.search);
      const active = params.get('page');
      historyLocation.current = {
        href,
        key,
        position: historyEntryPosition(window.history.state),
      };
      setLocationSearch(window.location.search);
      setPage(currentPage());
      if ((active !== null && active !== 'market') || mode !== 'real') return;
      const identity = intent.target;
      if (!identity) {
        entryRestore.current = { key, href, top: 0 };
        setRestoreEpoch((epoch) => epoch + 1);
        return;
      }
      const name = `${identity.scope}:${identity.instrumentId}`;
      if (
        before.from === name ||
        params.get('market_experiment_instrument') !== identity.instrumentId ||
        params.get('market_experiment_scope') !== identity.scope ||
        params.get('market_observation_instrument') !== identity.instrumentId ||
        params.get('market_observation_scope') !== identity.scope
      )
        return;
      const position = readings.current.get(name) ??
        readMarketReadingPosition(identity) ?? {
          sectionId: 'detail-start',
          offset: 0,
        };
      unsettledReading.current = name;
      entryRestore.current = {
        key,
        href,
        top: 0,
        reading: { identity, position },
      };
      setRestoreEpoch((epoch) => epoch + 1);
    };
    const onFragmentClick = (event: MouseEvent) => {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      )
        return;
      const anchor = event.target instanceof Element ? event.target.closest('a[href]') : null;
      if (
        !(anchor instanceof HTMLAnchorElement) ||
        anchor.hasAttribute('download') ||
        (anchor.target && anchor.target.toLowerCase() !== '_self')
      )
        return;
      const target = new URL(anchor.href);
      if (
        anchor.href.includes('#') &&
        target.origin === window.location.origin &&
        target.pathname === window.location.pathname &&
        target.search === window.location.search
      )
        // Re-clicking the current hash need not emit any location event. Cancel
        // its old restore now, but leave navigation and scrolling to the UA.
        cancelEntryRestore();
    };
    window.addEventListener('popstate', onPopState);
    window.addEventListener('hashchange', onPopState);
    window.addEventListener('click', onFragmentClick);
    window.addEventListener(MARKET_EXPERIMENT_SELECTION_EVENT, onPopState);
    window.addEventListener(MARKET_STRATEGY_SELECTION_EVENT, onPopState);
    window.addEventListener(ACCOUNT_LOCATION_EVENT, onPopState);
    window.addEventListener(MARKET_INSTRUMENT_CHANGE_EVENT, onInstrumentChange);
    return () => {
      window.removeEventListener('popstate', onPopState);
      window.removeEventListener('hashchange', onPopState);
      window.removeEventListener('click', onFragmentClick);
      window.removeEventListener(MARKET_EXPERIMENT_SELECTION_EVENT, onPopState);
      window.removeEventListener(MARKET_STRATEGY_SELECTION_EVENT, onPopState);
      window.removeEventListener(ACCOUNT_LOCATION_EVENT, onPopState);
      window.removeEventListener(MARKET_INSTRUMENT_CHANGE_EVENT, onInstrumentChange);
    };
  }, [
    cancelEntryRestore,
    reconcileInitialMarketLocation,
    rememberReading,
    mode,
    traverseDraftNavigation,
  ]);
  const asset = ASSETS[assetId] ?? ASSETS['demo-stock'];
  const locationParams = new URLSearchParams(locationSearch);
  const strategyTarget = parseStrategyTarget(locationSearch);
  const overviewScope = strategyOverviewScope(locationSearch);
  const backFromStrategy = () => {
    if (strategyTarget.kind === 'release' || strategyTarget.kind === 'market-rule')
      navigate(strategyReturnPage(locationSearch, strategyTarget.kind));
  };
  const predictionKeys = ['prediction_release', 'prediction_scope', 'prediction_mode'];
  const predictionRequested = predictionKeys.some((key) => locationParams.has(key));
  const predictionRelease = locationParams.get('prediction_release') ?? '';
  const predictionScope = locationParams.get('prediction_scope');
  const predictionMode = locationParams.get('prediction_mode');
  const predictionValid =
    locationParams.getAll('page').length === 1 &&
    locationParams.get('page') === 'strategies' &&
    predictionKeys.every((key) => locationParams.getAll(key).length === 1) &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(predictionRelease) &&
    (predictionScope === 'formal' || predictionScope === 'backfill') &&
    (predictionMode === 'real' || predictionMode === 'fixture');
  const fixtureAccount =
    locationParams.getAll('page').length === 1 &&
    locationParams.get('page') === 'simulation' &&
    locationParams.getAll('simulation_scope').length === 1 &&
    locationParams.get('simulation_scope') === 'fixture' &&
    locationParams.getAll('account').length === 1 &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(
      locationParams.get('account') ?? '',
    );
  return (
    <>
      <a className="skip-link" href="#main-content">
        跳转到主要内容
      </a>
      <header className="site-header">
        <div className="header-inner">
          <button
            className="brand"
            aria-label="策略观察台首页"
            onClick={() => navigate(restorePreviewMode ? 'market' : 'monitor')}
          >
            <span className="brand-mark">
              <TrendingUp size={25} strokeWidth={2.25} />
            </span>
            <span>
              策略观察台<small>LAICAI</small>
            </span>
          </button>
          <nav className="primary-nav" aria-label="主导航">
            {(
              [
                ['monitor', '盯盘'],
                ['market', '市场'],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                disabled={restorePreviewMode && value !== 'market'}
                onClick={() => navigate(value)}
                className={page === value ? 'active' : ''}
                aria-current={page === value ? 'page' : undefined}
              >
                {label}
              </button>
            ))}
            {!restorePreviewMode && (
              <details
                className="advanced-tools"
                open={page === 'strategies' || page === 'simulation' ? true : undefined}
              >
                <summary className={page === 'strategies' || page === 'simulation' ? 'active' : ''}>
                  高级工具 <ChevronDown size={14} aria-hidden="true" />
                </summary>
                <div className="advanced-tools-menu">
                  <span>研究与模拟</span>
                  <button
                    onClick={() => navigate('strategies')}
                    aria-current={page === 'strategies' ? 'page' : undefined}
                  >
                    策略
                  </button>
                  <button
                    onClick={() => navigate('simulation')}
                    aria-current={page === 'simulation' ? 'page' : undefined}
                  >
                    模拟盘
                  </button>
                  <p>历史研究和模拟记录继续保留。</p>
                </div>
              </details>
            )}
          </nav>
          <div className="header-actions">
            <Badge tone={mode === 'demo' ? 'amber' : 'neutral'}>
              <span className="badge-dot" />
              {mode === 'demo' ? '视觉预览 · 演示数据' : '本地服务'}
            </Badge>
            {!restorePreviewMode && <SystemAlerts scope={mode === 'demo' ? 'fixture' : 'real'} />}
            <Button
              variant="ghost"
              size="icon"
              aria-label="预览设置"
              aria-expanded={settings}
              aria-controls="preview-settings"
              onClick={() => setSettings(!settings)}
            >
              <Settings2 size={18} />
            </Button>
          </div>
        </div>
      </header>
      <main id="main-content" className="main-container">
        <RestorePreviewBoundary enabled={restorePreviewMode}>
          <div className="context-bar">
            <div className="breadcrumb">
              <span>{page === 'monitor' ? '盯盘' : page === 'market' ? '市场' : '高级工具'}</span>
              <ChevronRight size={13} />
              <strong>
                {page === 'monitor'
                  ? '行情快照与条件提醒'
                  : page === 'market'
                    ? mode === 'real'
                      ? '品种与自选'
                      : asset.kind === 'stock'
                        ? 'A 股观察'
                        : 'ETF 观察'
                    : page === 'strategies'
                      ? '规则与依据'
                      : '能力准备'}
              </strong>
            </div>
            {page === 'market' && mode === 'demo' && (
              <label className="asset-select-label">
                <span>预览品种</span>
                <select
                  aria-label="预览品种"
                  value={assetId}
                  onChange={(event) => {
                    setAssetId(event.target.value as AssetId);
                    window.history.replaceState(
                      null,
                      '',
                      window.location.pathname + window.location.search,
                    );
                    window.scrollTo({ top: 0, behavior: 'instant' });
                  }}
                >
                  <option value="demo-stock">示例股份 · 个股</option>
                  <option value="demo-etf">宽基 ETF · 基金</option>
                </select>
              </label>
            )}
          </div>
          {settings && (
            <section id="preview-settings" className="preview-settings" aria-label="预览设置">
              <div>
                <FlaskConical size={18} />
                <strong>数据与预览</strong>
                <span>真实服务与演示夹具隔离，切换不会修改自选</span>
              </div>
              <label>
                数据模式
                <select
                  aria-label="数据模式"
                  value={mode}
                  disabled={restorePreviewMode}
                  onChange={(event) => {
                    const next = event.target.value as DataMode;
                    if (next !== mode) requestDraftNavigation(() => setMode(next));
                  }}
                >
                  <option value="demo">演示模式</option>
                  <option value="real">真实模式（连接本地服务）</option>
                </select>
              </label>
              {mode === 'demo' && (
                <label>
                  演示状态
                  <select
                    aria-label="演示状态"
                    value={scenario}
                    onChange={(event) => setScenario(event.target.value as Scenario)}
                  >
                    <option value="normal">正常展示</option>
                    <option value="loading">首次加载</option>
                    <option value="empty">空记录（已验证无分红）</option>
                    <option value="error">分红区块失败</option>
                    <option value="stale">行情过期 / 观察落后</option>
                    <option value="insufficient">策略样本不足</option>
                  </select>
                </label>
              )}
              <ApiRuntimeStatus />
              {!restorePreviewMode && <BackupScheduleStatus />}
              {!restorePreviewMode && <SecurityAuditHistory />}
              {!restorePreviewMode && <OperationAuditPanel />}
              {!restorePreviewMode && <AccessAuditPanel />}
              {!restorePreviewMode && <HostJournalPanel />}
              <AccessSessionControl />
            </section>
          )}
          {page === 'monitor' && !restorePreviewMode && (
            <DeferredPage name="盯盘首页" onBack={() => navigate('market')}>
              <MonitorWorkspace
                key={mode}
                mode={mode}
                draftOwner={{ drafts: monitorDrafts, setDrafts: setMonitorDrafts }}
                onBrowseMarket={() => navigate('market')}
              />
            </DeferredPage>
          )}
          <Activity mode={page === 'market' ? 'visible' : 'hidden'}>
            <div>
              {mode === 'demo' ? (
                <Market
                  assetId={asset.id}
                  scenario={scenario}
                  onStrategy={() => navigate('strategies')}
                />
              ) : (
                <CatalogWatchlist
                  readOnly={restorePreviewMode}
                  onStrategy={(target) => navigate('strategies', target)}
                  onAccount={(target) => navigate('simulation', undefined, target)}
                />
              )}
            </div>
          </Activity>
          {page === 'strategies' &&
            (strategyTarget.kind === 'invalid' ? (
              <section className="panel sw-panel" role="alert">
                <h2>策略上下文链接无效</h2>
                <p>
                  策略类型、品种、版本和数据范围必须完整且唯一；未读取其他策略，也不会回退到工作区。
                </p>
                <a href={strategyWorkspaceUrl()}>返回策略工作区</a>
              </section>
            ) : strategyTarget.kind === 'release' || strategyTarget.kind === 'market-rule' ? (
              strategyTarget.scope === 'real' && mode !== 'real' ? (
                <section className="panel sw-panel" role="alert">
                  <h2>策略链接与当前模式不匹配</h2>
                  <p>
                    演示模式不会读取真实策略上下文。请明确选择真实模式后重新打开链接；未自动切换模式或数据范围。
                  </p>
                  <a href={strategyWorkspaceUrl()}>返回策略工作区</a>
                </section>
              ) : strategyTarget.kind === 'release' ? (
                <DeferredPage
                  key={`release:${strategyTarget.releaseId}:${strategyTarget.scope}:${strategyTarget.instrumentId}`}
                  name="指定策略版本"
                  onBack={backFromStrategy}
                  backLabel="返回原页面"
                >
                  <ReleaseFocus
                    releaseId={strategyTarget.releaseId}
                    scope={strategyTarget.scope}
                    instrumentId={strategyTarget.instrumentId}
                    report={strategyTarget.report}
                    onReportChange={(report: ReleaseReportTarget | null) =>
                      selectReleaseReport(strategyTarget, report)
                    }
                    onBack={backFromStrategy}
                  />
                </DeferredPage>
              ) : (
                <DeferredPage
                  key={`market-rule:${strategyTarget.instrumentId}:${strategyTarget.scope}:${strategyTarget.context ?? 'rules'}`}
                  name="指定行情策略"
                  onBack={backFromStrategy}
                  backLabel="返回原页面"
                >
                  <MarketRuleFocus
                    instrumentId={strategyTarget.instrumentId}
                    scope={strategyTarget.scope}
                    context={strategyTarget.context}
                    onBack={backFromStrategy}
                  />
                </DeferredPage>
              )
            ) : predictionRequested ? (
              !predictionValid ? (
                <section className="panel sw-panel" role="alert">
                  <h2>预测记录链接无效</h2>
                  <p>
                    发布版本、记录类型与数据范围必须完整且唯一；未读取预测，也不会回退到其他版本。
                  </p>
                  <a href={strategyWorkspaceUrl()}>返回策略工作区</a>
                </section>
              ) : predictionMode === 'real' && mode !== 'real' ? (
                <section className="panel sw-panel" role="alert">
                  <h2>预测链接与当前模式不匹配</h2>
                  <p>
                    演示模式不会读取真实预测。请明确选择真实模式后重新打开链接；未自动切换模式或数据范围。
                  </p>
                  <a href={strategyWorkspaceUrl()}>返回策略工作区</a>
                </section>
              ) : (
                <DeferredPage
                  key={`${predictionRelease}:${predictionScope}:${predictionMode}`}
                  name="指定预测记录"
                  onBack={() => navigate('strategies')}
                  backLabel="返回策略工作区"
                >
                  <PredictionFocus
                    releaseId={predictionRelease}
                    scope={predictionScope as 'formal' | 'backfill'}
                    mode={predictionMode as 'real' | 'fixture'}
                  />
                </DeferredPage>
              )
            ) : restorePreviewMode ? (
              <section className="panel sw-panel" role="status">
                <h2>恢复副本只读</h2>
                <p>请从行情打开已有固定发布和报告；本次预览不挂载草稿编辑、创建或调度工作区。</p>
              </section>
            ) : mode === 'real' ? (
              overviewScope === null ? (
                <section className="panel sw-panel" role="alert">
                  <h2>策略总览范围无效</h2>
                  <p>请使用单一明确的真实或 TEST 范围；未自动切换或读取其他范围。</p>
                </section>
              ) : (
                <DeferredPage
                  key="strategy-workspace"
                  name="策略工作区"
                  onBack={() => navigate('market')}
                  backLabel="返回市场观察"
                >
                  <StrategyWorkspace
                    onBack={() => navigate('market')}
                    overviewScope={overviewScope}
                    onLeaveGuard={registerDraftLeaveGuard}
                  />
                </DeferredPage>
              )
            ) : (
              <Strategies asset={asset} mode={mode} onBack={() => navigate('market')} />
            ))}
          {page === 'simulation' && restorePreviewMode && (
            <section className="panel sw-panel" role="status">
              <h2>账户操作在恢复预览中不可用</h2>
              <p>可从行情查看已有实验报告；本页不执行账户锁定、开户、启用或交易。</p>
            </section>
          )}
          {page === 'simulation' && !restorePreviewMode && (
            <Simulation
              mode={mode}
              fixtureAccount={fixtureAccount}
              onLeaveGuard={registerDraftLeaveGuard}
              onBack={() => navigate('market')}
            />
          )}
        </RestorePreviewBoundary>
        <div id="system-alerts-host" />
        {draftNavigation.dialog}
        <footer className="site-footer">
          <span className="footer-brand">
            <TrendingUp size={14} />
            策略观察台
          </span>
          <span>
            {mode === 'demo'
              ? '固定演示数据 · 仅用于产品预览 · 不构成投资建议'
              : '数据状态与截至日期以各区块为准 · 不使用演示数值兜底'}
          </span>
          <span>静心观察，有据可循。</span>
        </footer>
      </main>
    </>
  );
}
