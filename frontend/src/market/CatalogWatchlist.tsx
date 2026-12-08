import { useEffect, useState, type ReactNode } from 'react';
import {
  useIsMutating,
  useMutation,
  useMutationState,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronUp,
  Database,
  LoaderCircle,
  RefreshCw,
  Search,
  ShieldCheck,
  Star,
} from 'lucide-react';
import { Button } from '../components/ui/button';
import {
  categoryDefaults,
  useMarketBrowserPreferences,
  type CategoryPreferences,
} from './browser-preferences';
import { PublishedMarket } from './PublishedMarket';
import { MarketExperimentSummary } from './MarketExperimentSummary';
import {
  MarketStrategyCard,
  MarketStrategyHistory,
  MarketStrategyProvider,
} from './MarketStrategy';
import { useMarketExperimentLocation } from './experiment-selection';
import {
  activateMarketInstrument,
  clearMarketInstrumentLocation,
} from './market-context-selection';
import { useMarketStrategyLocation, useMarketStrategySelection } from './market-strategy-selection';
import type { StrategyTarget } from '../strategies/strategy-links';
import type { AccountTarget } from '../execution/account-links';
import { QuoteOnlyNotice } from './QuoteOnlyNotice';
import { CollectionStatus } from './CollectionStatus';
import { FundDistributions } from './FundDistributions';
import { FundProfile } from './FundProfile';
import { StockMarket } from './StockMarket';
import { MarketDisclosureProvider } from './market-disclosures';
import { MarketQueryIntentProvider } from './market-query-intents';
import { useMarketSummaries } from './use-market-summaries';
import { MARKET_SUMMARY_IDS } from './market-summaries-api';
import {
  CatalogQuoteEvidence,
  CatalogQuoteStatus,
  CatalogQuoteSummary,
} from './CatalogQuoteSummary';
import { summaryForInstrument } from './catalog-summary-identity';
import { useMarketAnalysisMarkers } from './use-analysis-markers';
import { analysisForInstrument } from './catalog-analysis-identity';
import {
  CatalogAnalysisEvidence,
  CatalogAnalysisStatus,
  CatalogAnalysisSummary,
} from './CatalogAnalysisMarkers';
import {
  apiErrorMessage,
  getInstruments,
  getMarketCategories,
  getOverview,
  getSection,
  getWatchlist,
  updateWatchlist,
  type Instrument,
  type SectionName,
} from './api';

const SERVICE_KEY = ['service', 'v1'] as const;
const WATCHLIST_KEY = [...SERVICE_KEY, 'watchlist'] as const;
const WATCHLIST_WRITE_KEY = [...WATCHLIST_KEY, 'write'] as const;
type WatchlistWrite = { id: string; add: boolean };
const CAPABILITY_LABELS: Record<string, string> = {
  daily_bars: '日线行情',
  profile: '基金资料',
  distributions: '收益分配',
  research: '策略观察',
  simulation: '模拟交易',
};

function Notice({
  title,
  message,
  onRetry,
  pending = false,
  error = false,
}: {
  title: string;
  message: string;
  onRetry?: () => void;
  pending?: boolean;
  error?: boolean;
}) {
  return (
    <div
      className={`service-notice ${error ? 'service-notice-error' : ''}`}
      role={error ? 'alert' : 'status'}
    >
      {pending ? <LoaderCircle size={19} className="spin" /> : <Database size={19} />}
      <div>
        <h3>{title}</h3>
        <p>{message}</p>
        {onRetry && (
          <Button variant="link" size="small" onClick={onRetry} disabled={pending}>
            <RefreshCw size={14} /> 重试此区块
          </Button>
        )}
      </div>
    </div>
  );
}

function RemoteSection({
  id,
  section,
  title,
  subtitle,
  viewContext,
}: {
  id: string;
  section: SectionName;
  title: string;
  subtitle: string;
  viewContext?: string;
}) {
  const query = useQuery({
    queryKey: [...SERVICE_KEY, id, section, viewContext ?? null],
    queryFn: ({ signal }) => getSection(id, section, viewContext, signal),
    enabled: !['bars', 'observations'].includes(section) || Boolean(viewContext),
    staleTime: 30_000,
    retry: false,
  });
  return (
    <section className="panel detail-section real-detail" id={`real-${section}`} aria-label={title}>
      <div className="section-heading">
        <div>
          <h2>{title}</h2>
          <p className="real-section-caption">{subtitle}</p>
        </div>
        <span className="badge badge-neutral">{query.isError ? '读取失败' : '等待接入'}</span>
      </div>
      {query.isError ? (
        <Notice
          title={`${title}读取失败`}
          message={apiErrorMessage(query.error)}
          error
          onRetry={() => void query.refetch()}
          pending={query.isFetching}
        />
      ) : query.isPending ? (
        <Notice
          title={section === 'bars' && !viewContext ? '等待行情上下文' : '正在读取资料'}
          message={
            section === 'bars' && !viewContext
              ? '总览成功返回后，再读取对应版本的日线。'
              : '正在向服务确认当前数据状态。'
          }
          pending={query.isFetching}
        />
      ) : (
        <Notice title={`${title}尚未接入`} message={query.data.quality.reason} />
      )}
    </section>
  );
}

function UnpublishedStrategySurface({
  id,
  researchEnabled,
  readingReady,
  children,
}: {
  id: string;
  researchEnabled: boolean;
  readingReady: boolean;
  children: ReactNode;
}) {
  const scope = id.startsWith('TEST:') ? 'fixture' : 'real';
  const selection = useMarketStrategySelection(scope, id);
  return (
    <MarketStrategyProvider
      scope={scope}
      instrumentId={id}
      selection={selection.selection}
      selectionInvalid={selection.selectionInvalid}
      onSelectionChange={selection.setSelection}
      researchEnabled={researchEnabled}
      readingReady={readingReady}
    >
      <div
        className="unpublished-market"
        data-mode="unavailable"
        data-market-reading-scope={scope}
        data-market-reading-instrument={id}
      >
        {children}
      </div>
    </MarketStrategyProvider>
  );
}

function SelectedMarket({
  id,
  fallback,
  comparisonInstruments,
  onStrategy,
  onAccount,
  readOnly = false,
}: {
  id: string;
  fallback?: Instrument;
  comparisonInstruments: readonly Instrument[];
  onStrategy: (target: StrategyTarget) => void;
  onAccount?: (target: AccountTarget) => void;
  readOnly?: boolean;
}) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: [...SERVICE_KEY, id, 'overview'],
    queryFn: ({ signal }) => getOverview(id, signal),
    staleTime: 30_000,
    retry: false,
  });
  const item = query.data?.instrument ?? fallback;
  const quoteOnly =
    item?.capabilities.research?.status === 'disabled' ||
    fallback?.capabilities.research?.status === 'disabled';
  const profileDisabled =
    item?.capabilities.profile?.status === 'disabled' ||
    fallback?.capabilities.profile?.status === 'disabled';
  // A stock profile is a separate display-only contract, never an ETF quote or strategy surface.
  const stockItem =
    item?.asset_type === 'stock' ? item : fallback?.asset_type === 'stock' ? fallback : undefined;
  if (stockItem) {
    return (
      <StockMarket
        instrument={stockItem}
        disabled={profileDisabled}
        comparisonInstruments={comparisonInstruments}
      />
    );
  }
  if (query.data && query.data.data_mode !== 'unavailable') {
    return (
      <PublishedMarket
        key={`${id}:${query.data.data_mode}`}
        overview={query.data}
        onRefresh={() => void query.refetch()}
        refreshing={query.isFetching}
        refreshError={query.isError ? apiErrorMessage(query.error) : undefined}
        onStrategy={onStrategy}
        onAccount={onAccount}
        researchDisabled={quoteOnly}
        profileDisabled={profileDisabled}
        readOnly={readOnly}
        comparisonInstruments={comparisonInstruments}
      />
    );
  }
  return (
    <UnpublishedStrategySurface
      id={id}
      researchEnabled={!quoteOnly}
      readingReady={!query.isPending}
    >
      <section
        className="panel quote-panel real-quote"
        aria-label="当前品种"
        data-market-layout-pending={query.isPending ? '' : undefined}
      >
        <div className="quote-heading">
          <div className="asset-identity">
            <span className="asset-monogram">基</span>
            <div>
              <div className="asset-name-row">
                <h1>{item?.name ?? id}</h1>
                <span className="badge badge-neutral">ETF · 身份待核验</span>
              </div>
              <p>
                {item
                  ? `${item.id} · ${item.venue === 'XSHG' ? '上交所' : item.venue} · ${item.currency} · ${item.timezone}`
                  : id}
              </p>
            </div>
          </div>
          <Button
            variant="ghost"
            size="small"
            onClick={() =>
              void queryClient.invalidateQueries({
                queryKey: [...SERVICE_KEY, id],
              })
            }
            disabled={query.isFetching}
          >
            <RefreshCw size={14} className={query.isFetching ? 'spin' : ''} /> 刷新品种
          </Button>
        </div>
        {query.isError ? (
          <Notice
            title="行情总览读取失败"
            message={apiErrorMessage(query.error)}
            error
            onRetry={() => void query.refetch()}
            pending={query.isFetching}
          />
        ) : query.isPending ? (
          <Notice title="正在连接行情服务" message="报价与接入状态以服务返回结果为准。" pending />
        ) : (
          <Notice title="真实行情还没有就绪" message={query.data.quality.reason} />
        )}
        {item && (
          <div className="real-capability-strip" aria-label="数据能力">
            {Object.entries(item.capabilities).map(([key, capability]) => (
              <div key={key}>
                <span>{CAPABILITY_LABELS[key] ?? key}</span>
                <strong>
                  {capability.status === 'available'
                    ? '已接入'
                    : capability.status === 'disabled'
                      ? '尚未开放'
                      : '未接入'}
                </strong>
              </div>
            ))}
          </div>
        )}
      </section>
      <nav className="real-section-nav" aria-label="真实品种本页内容">
        <a href="#real-bars">日线走势</a>
        <a href="#market-experiment">所选实验</a>
        <a href="#real-profile">基金资料</a>
        <a href="#real-distributions">收益分配</a>
        {!quoteOnly && <a href="#real-observations">策略观察</a>}
      </nav>
      <RemoteSection
        id={id}
        section="bars"
        title="日线走势"
        subtitle="仅展示已完成交易日，不以示例价格补齐"
        viewContext={query.isSuccess ? query.data.view_context.id : undefined}
      />
      <MarketStrategyCard
        onStrategy={onStrategy}
        fixedSlot={(selector) =>
          quoteOnly ? (
            <QuoteOnlyNotice selector={selector} />
          ) : (
            <aside className="panel strategy-card" aria-label="当前策略观察">
              {selector}
              <div className="eyebrow">STRATEGY / 固定 MA5 / MA20</div>
              <h2>等待有效观察</h2>
              <p className="strategy-description">行情尚未就绪；不将缺失输出填成中性或零仓位。</p>
              <Button
                variant="outline"
                onClick={() =>
                  onStrategy({
                    kind: 'market-rule',
                    instrumentId: id,
                    scope: id.startsWith('TEST:') ? 'fixture' : 'real',
                  })
                }
              >
                查看策略规则 <ArrowRight size={14} />
              </Button>
            </aside>
          )
        }
      />
      {!query.isPending && (
        <MarketExperimentSummary
          instrumentId={id}
          scope={id.startsWith('TEST:') ? 'fixture' : 'real'}
          onStrategy={onStrategy}
          onAccount={onAccount}
        />
      )}
      <div className="real-detail-grid fund-information-layout">
        {!query.isPending && <FundProfile id={id} disabled={profileDisabled} />}
        {!query.isPending && <FundDistributions id={id} />}
      </div>
      <MarketStrategyHistory
        fixedSlot={
          !quoteOnly && (
            <RemoteSection
              id={id}
              section="observations"
              title="策略观察"
              subtitle="MA5 / MA20 · 等待有效、完整的行情输入"
              viewContext={query.isSuccess ? query.data.view_context.id : undefined}
            />
          )
        }
      />
      {!readOnly && !quoteOnly && !query.isPending && <CollectionStatus id={id} />}
      <p className="real-boundary">
        <ShieldCheck size={16} />
        资料与策略沿同一页面展开；真实模式不会回退到演示数据。
      </p>
    </UnpublishedStrategySurface>
  );
}

export function CatalogWatchlist({
  onStrategy,
  onAccount,
  readOnly = false,
}: {
  onStrategy: (target: StrategyTarget) => void;
  onAccount?: (target: AccountTarget) => void;
  readOnly?: boolean;
}) {
  const queryClient = useQueryClient();
  const [preferences, setPreferences] = useMarketBrowserPreferences();
  const experimentLocation = useMarketExperimentLocation();
  const strategyLocation = useMarketStrategyLocation();
  const requestedInstrument =
    experimentLocation.kind === 'selection'
      ? experimentLocation.selection.instrumentId
      : experimentLocation.kind === 'instrument'
        ? experimentLocation.instrumentId
        : strategyLocation.kind === 'selection'
          ? strategyLocation.instrumentId
          : null;
  const [fallbackNotice, setFallbackNotice] = useState('');
  const [directoryExpanded, setDirectoryExpanded] = useState(false);
  const categories = useQuery({
    queryKey: [...SERVICE_KEY, 'market-categories'],
    queryFn: ({ signal }) => getMarketCategories(signal),
    staleTime: 30_000,
    retry: false,
  });
  const catalog = useQuery({
    queryKey: [...SERVICE_KEY, 'catalog', ''],
    queryFn: ({ signal }) => getInstruments('', signal),
    staleTime: 30_000,
    retry: false,
  });
  const directoryConsistent =
    !categories.data ||
    !catalog.data ||
    categories.data.items.every((category) =>
      category.instrument_ids.every((id) => catalog.data.items.some((item) => item.id === id)),
    );
  const directoryReady = categories.isSuccess && catalog.isSuccess && directoryConsistent;
  const hasSummaryInstruments =
    catalog.data?.items.some((item) => MARKET_SUMMARY_IDS.some((id) => id === item.id)) ?? false;
  // Only discovery needs the batch. Collapsing is not permission withdrawal.
  const summaries = useMarketSummaries(
    directoryExpanded && directoryReady && hasSummaryInstruments,
  );
  const analysisMarkers = useMarketAnalysisMarkers(
    directoryExpanded && directoryReady && hasSummaryInstruments,
  );
  const requestedCategory = catalog.data?.items.some((item) => item.id === requestedInstrument)
    ? categories.data?.items.find((item) => item.instrument_ids.includes(requestedInstrument!))
    : undefined;
  const requestedUnavailable = directoryReady && requestedInstrument !== null && !requestedCategory;
  const activeCategory =
    requestedCategory ??
    categories.data?.items.find((item) => item.id === preferences.categoryId) ??
    (directoryReady
      ? (categories.data.items.find((item) =>
          item.instrument_ids.some((id) =>
            catalog.data.items.some((instrument) => instrument.id === id),
          ),
        ) ?? categories.data.items[0])
      : undefined);
  const categoryId = activeCategory?.id ?? preferences.categoryId;
  const savedPreferences =
    categoryId && Object.hasOwn(preferences.categories, categoryId)
      ? preferences.categories[categoryId]
      : categoryDefaults();
  const currentPreferences = requestedCategory
    ? { ...savedPreferences, instrumentId: requestedInstrument }
    : savedPreferences;
  const { scope, query: search } = currentPreferences;
  const [debounced, setDebounced] = useState({
    categoryId,
    query: search.trim(),
  });
  const debouncedSearch = debounced.categoryId === categoryId ? debounced.query : search.trim();
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced({ categoryId, query: search.trim() }), 250);
    return () => window.clearTimeout(timer);
  }, [categoryId, search]);
  const updatePreferences = (change: Partial<CategoryPreferences>) => {
    if (!categoryId) return;
    setPreferences((previous) => ({
      ...previous,
      categoryId,
      categories: {
        ...previous.categories,
        [categoryId]: { ...currentPreferences, ...change },
      },
    }));
  };
  // Only a successful, current directory can retire a saved selection. Network errors
  // must not overwrite browser context or turn a temporarily unreadable market into empty.
  if (directoryReady && activeCategory && !requestedUnavailable) {
    const saved = Object.hasOwn(preferences.categories, activeCategory.id)
      ? preferences.categories[activeCategory.id]
      : categoryDefaults();
    const available = catalog.data.items.filter((item) =>
      activeCategory.instrument_ids.includes(item.id),
    );
    const nextId = requestedCategory
      ? requestedInstrument
      : available.some((item) => item.id === saved.instrumentId)
        ? saved.instrumentId
        : (available[0]?.id ?? null);
    const nextFilter =
      saved.watchlistCategory === 'all' ||
      saved.watchlistCategory === 'current' ||
      categories.data.items.some((item) => item.id === saved.watchlistCategory)
        ? saved.watchlistCategory
        : 'current';
    if (
      preferences.categoryId !== activeCategory.id ||
      saved.instrumentId !== nextId ||
      saved.watchlistCategory !== nextFilter
    ) {
      if (
        !requestedCategory &&
        preferences.categoryId &&
        preferences.categoryId !== activeCategory.id
      )
        setFallbackNotice('原分类已不可用，已切换到当前可浏览分类。');
      else if (!requestedCategory && saved.instrumentId && saved.instrumentId !== nextId)
        setFallbackNotice(
          nextId
            ? '原品种已停用或移出本分类，已切换到可用品种。'
            : '原品种已停用或移出本分类，当前没有可用品种。',
        );
      setPreferences((previous) => ({
        ...previous,
        categoryId: activeCategory.id,
        categories: {
          ...previous.categories,
          [activeCategory.id]: {
            ...saved,
            instrumentId: nextId,
            watchlistCategory: nextFilter,
          },
        },
      }));
    }
  }
  const searchResults = useQuery({
    queryKey: [...SERVICE_KEY, 'catalog', debouncedSearch],
    queryFn: ({ signal }) => getInstruments(debouncedSearch, signal),
    staleTime: 30_000,
    enabled: scope === 'all',
    retry: false,
  });
  const watchlist = useQuery({
    queryKey: WATCHLIST_KEY,
    queryFn: ({ signal }) => getWatchlist(signal),
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: false,
  });
  const mutation = useMutation({
    mutationKey: WATCHLIST_WRITE_KEY,
    mutationFn: ({ id, add }: WatchlistWrite) => updateWatchlist(id, add),
    onSettled: () => queryClient.invalidateQueries({ queryKey: WATCHLIST_KEY }),
    retry: false,
  });
  // Mode switches unmount this view, but not an already submitted server write.
  // Use the shared mutation cache for both the lock and its correctly identified feedback.
  const writesPending = useIsMutating({ mutationKey: WATCHLIST_WRITE_KEY });
  const writes = useMutationState({
    filters: { mutationKey: WATCHLIST_WRITE_KEY },
    select: (entry) => ({
      status: entry.state.status,
      error: entry.state.error,
      variables: entry.state.variables as WatchlistWrite | undefined,
    }),
  });
  const writeFeedback = writes.at(-1);
  const categoryItems =
    catalog.data?.items.filter((item) => activeCategory?.instrument_ids.includes(item.id)) ?? [];
  const selectedItem = requestedInstrument
    ? categoryItems.find((item) => item.id === requestedInstrument)
    : (categoryItems.find((item) => item.id === currentPreferences.instrumentId) ??
      (directoryReady ? categoryItems[0] : undefined));
  const selectedId = selectedItem?.id;
  const savedIds = new Set(watchlist.data?.items.map((item) => item.instrument.id));
  const watching = scope === 'watchlist';
  const currentQuery = watching ? watchlist : searchResults;
  const canCompact = Boolean(
    selectedItem && directoryReady && !watchlist.isError && !currentQuery.isError,
  );
  const compact = canCompact && !directoryExpanded;
  const searchPending = search.trim() !== debouncedSearch;
  const watchlistKnown = watchlist.isSuccess && !watchlist.isFetching;
  const watchlistCategory =
    currentPreferences.watchlistCategory === 'all'
      ? undefined
      : categories.data?.items.find(
          (item) =>
            item.id ===
            (currentPreferences.watchlistCategory === 'current'
              ? categoryId
              : currentPreferences.watchlistCategory),
        );
  const results = watching
    ? (watchlist.data?.items.map((item) => item.instrument) ?? []).filter(
        (item) =>
          (currentPreferences.watchlistCategory === 'all' ||
            watchlistCategory?.instrument_ids.includes(item.id)) &&
          `${item.id} ${item.name} ${item.symbol}`
            .toLocaleLowerCase()
            .includes(debouncedSearch.toLocaleLowerCase()),
      )
    : (searchResults.data?.items ?? []).filter((item) =>
        activeCategory?.instrument_ids.includes(item.id),
      );
  const busy = writesPending > 0 || !watchlistKnown;
  const choose = (id: string) => {
    const target = activeCategory?.instrument_ids.includes(id)
      ? activeCategory
      : categories.data?.items.find((item) => item.instrument_ids.includes(id));
    if (!target || !catalog.data?.items.some((item) => item.id === id)) return;
    activateMarketInstrument(id.startsWith('TEST:') ? 'fixture' : 'real', id);
    setPreferences((previous) => ({
      ...previous,
      categoryId: target.id,
      categories: {
        ...previous.categories,
        [target.id]: {
          ...(Object.hasOwn(previous.categories, target.id)
            ? previous.categories[target.id]
            : categoryDefaults()),
          instrumentId: id,
        },
      },
    }));
    setFallbackNotice('');
    setDirectoryExpanded(false);
    // Selection is independent of writes. Resetting here detaches the active mutation
    // observer, drops its pending lock, and hides its eventual acknowledgement/error.
  };
  const star = (item: Instrument) => {
    const saved = savedIds.has(item.id);
    return (
      <button
        type="button"
        className={`watchlist-star ${saved ? 'is-saved' : ''}`}
        disabled={busy || readOnly}
        aria-label={`${watchlistKnown ? (saved ? '移出自选' : '加入自选') : '自选状态待确认'} ${item.name}`}
        aria-pressed={watchlistKnown ? saved : undefined}
        onClick={() => {
          if (readOnly) return;
          if (queryClient.isMutating({ mutationKey: WATCHLIST_WRITE_KEY }) > 0) return;
          mutation.mutate({ id: item.id, add: !saved });
        }}
      >
        {writes.some((write) => write.status === 'pending' && write.variables?.id === item.id) ? (
          <LoaderCircle size={19} className="spin" />
        ) : (
          <Star size={19} fill={saved && watchlistKnown ? 'currentColor' : 'none'} />
        )}
      </button>
    );
  };
  return (
    <div className="real-market">
      <nav className="market-categories" aria-label="市场分类">
        {categories.data?.items.map((item) => (
          <button
            type="button"
            key={item.id}
            aria-pressed={activeCategory?.id === item.id}
            onClick={() => {
              const savedId = preferences.categories[item.id]?.instrumentId;
              const nextId =
                savedId && item.instrument_ids.includes(savedId) ? savedId : item.instrument_ids[0];
              if (nextId) {
                activateMarketInstrument(nextId.startsWith('TEST:') ? 'fixture' : 'real', nextId);
              } else {
                clearMarketInstrumentLocation();
              }
              setPreferences((previous) => ({
                ...previous,
                categoryId: item.id,
              }));
              setFallbackNotice('');
              setDirectoryExpanded(false);
            }}
          >
            {item.label}
            <span>{item.instrument_ids.length ? item.instrument_ids.length : '未接入'}</span>
          </button>
        ))}
      </nav>
      {categories.isError && (
        <Notice
          title="市场分类读取失败"
          message={apiErrorMessage(categories.error)}
          error
          onRetry={() => void categories.refetch()}
          pending={categories.isFetching}
        />
      )}
      {categories.isPending && (
        <Notice title="正在读取市场分类" message="分类与覆盖范围以当前服务配置为准。" pending />
      )}
      {!directoryConsistent && (
        <Notice
          title="分类配置与目录不一致"
          message="分类包含当前目录未登记的品种；暂不展示行情，请刷新目录确认。"
          error
          onRetry={() => {
            void categories.refetch();
            void catalog.refetch();
          }}
          pending={categories.isFetching || catalog.isFetching}
        />
      )}
      {fallbackNotice && (
        <p className="market-context-notice" role="status">
          {fallbackNotice}
        </p>
      )}
      <section
        className={`panel catalog-panel ${compact ? 'catalog-compact' : ''}`}
        aria-label="品种目录与自选"
      >
        {compact && selectedItem ? (
          <div className="catalog-compact-row">
            <div className="catalog-compact-identity">
              <span className="catalog-monogram">
                {selectedItem.asset_type === 'stock' ? '股' : '基'}
              </span>
              <span className="catalog-instrument">
                <strong title={selectedItem.name}>{selectedItem.name}</strong>
                <small>
                  {selectedItem.id} · {selectedItem.asset_type === 'stock' ? '股票' : 'ETF'}
                </small>
              </span>
            </div>
            {star(selectedItem)}
            <div className="catalog-compact-actions">
              <Button
                variant="ghost"
                size="small"
                onClick={() => {
                  updatePreferences({ scope: 'watchlist' });
                  setDirectoryExpanded(true);
                }}
              >
                <Star size={14} /> 我的自选{' '}
                <span>{watchlist.isSuccess ? watchlist.data.total : '—'}</span>
              </Button>
              <Button
                variant="link"
                size="small"
                aria-expanded={false}
                aria-controls="market-catalog-discovery"
                onClick={() => setDirectoryExpanded(true)}
              >
                展开品种与自选 <ChevronDown size={14} />
              </Button>
            </div>
          </div>
        ) : (
          <div id="market-catalog-discovery">
            <div className="catalog-heading">
              <div>
                <span className="eyebrow">YOUR MARKET / 市场目录</span>
                <h2>从关注一个品种开始</h2>
                <p>收进自选，持续观察行情与每一次策略判断。</p>
              </div>
              <div className="catalog-heading-actions">
                {canCompact && (
                  <Button
                    variant="link"
                    size="small"
                    aria-expanded={true}
                    aria-controls="market-catalog-discovery"
                    onClick={() => setDirectoryExpanded(false)}
                  >
                    收起品种与自选 <ChevronUp size={14} />
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="small"
                  onClick={() => {
                    setDirectoryExpanded(true);
                    void categories.refetch();
                    void catalog.refetch();
                    void searchResults.refetch();
                    void watchlist.refetch();
                  }}
                  disabled={catalog.isFetching || watchlist.isFetching}
                >
                  <RefreshCw size={14} />
                  刷新
                </Button>
              </div>
            </div>
            <div className="catalog-toolbar">
              <div className="catalog-tabs" role="group" aria-label="品种范围">
                <button
                  type="button"
                  aria-pressed={!watching}
                  onClick={() => {
                    updatePreferences({ scope: 'all' });
                    setDirectoryExpanded(true);
                  }}
                >
                  全部品种 <span>{catalog.isSuccess ? categoryItems.length : '—'}</span>
                </button>
                <button
                  type="button"
                  aria-pressed={watching}
                  onClick={() => {
                    updatePreferences({ scope: 'watchlist' });
                    setDirectoryExpanded(true);
                  }}
                >
                  <Star size={14} />
                  我的自选 <span>{watchlist.isSuccess ? watchlist.data.total : '—'}</span>
                </button>
              </div>
              <label className="catalog-search">
                <Search size={17} />
                <input
                  aria-label="搜索代码或名称"
                  type="search"
                  maxLength={80}
                  value={search}
                  placeholder="搜索代码或名称"
                  onChange={(event) => {
                    updatePreferences({ query: event.target.value });
                    setDirectoryExpanded(true);
                  }}
                />
              </label>
            </div>
            <div className="catalog-filter-caption">
              <span>
                {activeCategory?.label ?? '市场'} ·{' '}
                {watching ? '服务端自选' : '仅搜索当前分类已登记品种'}
              </span>
              {watching && (
                <label>
                  自选分类{' '}
                  <select
                    aria-label="自选分类"
                    value={currentPreferences.watchlistCategory}
                    onChange={(event) =>
                      updatePreferences({
                        watchlistCategory: event.target.value,
                      })
                    }
                  >
                    <option value="current">当前分类</option>
                    <option value="all">全部分类</option>
                    {categories.data?.items.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>
            {catalog.isError && !currentQuery.isError ? (
              <Notice
                title="品种目录读取失败"
                message={apiErrorMessage(catalog.error)}
                error
                onRetry={() => void catalog.refetch()}
                pending={catalog.isFetching}
              />
            ) : currentQuery.isError ? (
              <Notice
                title={watching ? '自选列表读取失败' : '品种目录读取失败'}
                message={apiErrorMessage(currentQuery.error)}
                error
                onRetry={() => {
                  setDirectoryExpanded(true);
                  void currentQuery.refetch();
                }}
                pending={currentQuery.isFetching}
              />
            ) : currentQuery.isPending ||
              searchPending ||
              categories.isPending ||
              catalog.isPending ? (
              <Notice
                title={searchPending ? '正在搜索品种' : '正在读取品种'}
                message="等待服务确认，不以缓存示例代替。"
                pending
              />
            ) : results.length === 0 ? (
              <Notice
                title={
                  debouncedSearch
                    ? '没有匹配的品种'
                    : watching
                      ? '还没有自选品种'
                      : '目录暂未收录品种'
                }
                message={
                  debouncedSearch
                    ? '试试代码、名称，或清空搜索条件。'
                    : watching
                      ? readOnly
                        ? '恢复副本当前没有自选，可从全部品种阅读已有数据。'
                        : '在全部品种中点击星标，关注会保存到当前服务。'
                      : '服务已连接，等待目录收录。'
                }
              />
            ) : (
              <>
                {hasSummaryInstruments && <CatalogQuoteStatus state={summaries} />}
                {hasSummaryInstruments && <CatalogAnalysisStatus state={analysisMarkers} />}
                <ul
                  className={`catalog-results ${hasSummaryInstruments ? 'catalog-results-quotes' : ''}`}
                >
                  {results.map((item) => {
                    return (
                      <li className={item.id === selectedId ? 'selected' : ''} key={item.id}>
                        <button
                          type="button"
                          className="instrument-choice"
                          aria-label={`查看 ${item.name} ${item.id}`}
                          aria-pressed={item.id === selectedId}
                          disabled={!catalog.data?.items.some((entry) => entry.id === item.id)}
                          onClick={() => choose(item.id)}
                        >
                          <span className="catalog-monogram">
                            {item.asset_type === 'stock' ? '股' : '基'}
                          </span>
                          <span className="catalog-instrument">
                            <strong>{item.name}</strong>
                            <small>
                              {item.id} · {item.currency} ·{' '}
                              {item.asset_type === 'stock' ? '股票' : 'ETF'}
                            </small>
                            {hasSummaryInstruments && (
                              <small className="catalog-identity-note">
                                {item.verification_status === 'fixture'
                                  ? '测试身份'
                                  : item.verification_status === 'verified'
                                    ? '身份已核验'
                                    : '身份待核验'}
                              </small>
                            )}
                            {hasSummaryInstruments && (
                              <CatalogAnalysisSummary
                                item={analysisForInstrument(analysisMarkers.snapshot, item)}
                                current={analysisMarkers.current}
                              />
                            )}
                          </span>
                          {hasSummaryInstruments ? (
                            <CatalogQuoteSummary
                              item={summaryForInstrument(summaries.snapshot, item)}
                              current={summaries.current}
                              pending={summaries.query.isFetching}
                            />
                          ) : (
                            <span className="catalog-status">
                              {item.verification_status === 'fixture'
                                ? '测试身份'
                                : item.verification_status === 'verified'
                                  ? '已核验'
                                  : '身份待核验'}
                            </span>
                          )}
                          <span className="catalog-current">
                            {item.id === selectedId ? (
                              <Check size={17} />
                            ) : (
                              <ArrowRight size={17} />
                            )}
                          </span>
                        </button>
                        {star(item)}
                      </li>
                    );
                  })}
                </ul>
                {hasSummaryInstruments && (
                  <CatalogQuoteEvidence state={summaries} instruments={results} />
                )}
                {hasSummaryInstruments && (
                  <CatalogAnalysisEvidence state={analysisMarkers} instruments={results} />
                )}
              </>
            )}
            {!watching && watchlist.isError && (
              <Notice
                title="自选状态暂不可用"
                message={apiErrorMessage(watchlist.error)}
                error
                onRetry={() => {
                  setDirectoryExpanded(true);
                  void watchlist.refetch();
                }}
                pending={watchlist.isFetching}
              />
            )}
            <div className="catalog-footnote">
              <Database size={13} />
              <span>
                各项资料以当前品种的数据状态和截至日期为准。
                {readOnly ? '恢复副本中的自选仅供阅读。' : '自选保存在当前服务。'}
              </span>
            </div>
          </div>
        )}
        {writeFeedback?.status === 'error' && writeFeedback.variables && (
          <div className="catalog-feedback catalog-feedback-error" role="alert">
            {writeFeedback.variables.id} 自选保存未确认。
            {apiErrorMessage(writeFeedback.error)}
            请确认该品种当前星标状态后重试。
          </div>
        )}
        {writeFeedback?.status === 'pending' && writeFeedback.variables && (
          <p className="catalog-feedback" role="status">
            <LoaderCircle size={14} className="spin" />
            正在保存 {writeFeedback.variables.id} 的自选状态，等待服务确认。
          </p>
        )}
        {writeFeedback?.status === 'success' && writeFeedback.variables && watchlist.isSuccess && (
          <p className="catalog-feedback" role="status">
            <Check size={14} />
            {writeFeedback.variables.id} ·{' '}
            {writeFeedback.variables.add ? '已加入自选' : '已移出自选'} · 已保存到当前服务
          </p>
        )}
      </section>
      {directoryReady && activeCategory && !categoryItems.length && (
        <section className="panel empty-market" aria-label={`${activeCategory.label}接入状态`}>
          <span className="eyebrow">{activeCategory.label} / 尚未接入</span>
          <h1>该市场尚未接入行情</h1>
          <p>{activeCategory.description}</p>
          <p>当前无法生成策略预测或启用模拟。切换已接入分类即可继续浏览，不使用示例价格填补。</p>
        </section>
      )}
      {requestedUnavailable && (
        <Notice
          title="所选实验品种当前不可浏览"
          message={`保留了 ${requestedInstrument} 的原实验引用；不会切换另一账户。请从品种目录明确选择可用品种。`}
          error
        />
      )}
      {selectedId && directoryConsistent && !requestedUnavailable ? (
        <MarketDisclosureProvider
          key={selectedId}
          scope={selectedId.startsWith('TEST:') ? 'fixture' : 'real'}
          instrumentId={selectedId}
        >
          <MarketQueryIntentProvider
            scope={selectedId.startsWith('TEST:') ? 'fixture' : 'real'}
            instrumentId={selectedId}
          >
            <SelectedMarket
              id={selectedId}
              fallback={selectedItem}
              comparisonInstruments={catalog.data?.items ?? []}
              onStrategy={onStrategy}
              onAccount={onAccount}
              readOnly={readOnly}
            />
          </MarketQueryIntentProvider>
        </MarketDisclosureProvider>
      ) : null}
    </div>
  );
}
