import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import {
  ArrowRight,
  Bookmark,
  Check,
  ChevronRight,
  CircleHelp,
  History,
  Laptop,
  ListFilter,
  Radio,
  RefreshCw,
  Settings2,
  TrendingUp,
} from 'lucide-react';
import { Button } from '../components/ui/button';
import { WholePageUpdate } from '../components/WholePageUpdate';
import { AiConnectionPanel } from '../ai-connection/AiConnectionPanel';
import {
  listFavorites,
  removeFavorite,
  saveFavorite,
  subscribeFavorites,
  type LocalFavorite,
} from '../local-ai/storage';
import { PublicMonitor } from '../public-monitor/PublicMonitor';
import { PublicThemeToggle } from '../public-monitor/PublicThemeToggle';
import { PersonalConfigDialog } from '../personal-config/PersonalConfigDialog';
import { StockTags } from '../stock-tags/StockTags';
import { OpportunitySparkline } from './OpportunitySparkline';
import { OpportunityDetails, type OpportunityDetailSelection } from './OpportunityDetails';
import { useOpportunityCharts } from './use-opportunity-charts';
import {
  findOpportunityChart,
  type OpportunityChart,
  type OpportunityCharts,
} from './charts-contract';
import { validatedPublicMonitorConfig, type PublicMonitorConfig } from '../public-monitor/config';
import type { Opportunities, Opportunity, OpportunityHistory } from './contract';
import {
  getOpportunities,
  getOpportunityHistory,
  useOpportunities,
  type OpportunitiesReadErrorCode,
} from './use-opportunities';
import './opportunities.css';

const readErrorReason: Record<OpportunitiesReadErrorCode, string> = {
  OPPORTUNITIES_NETWORK: '无法连接公开数据接口。请检查网络，或打开接口检查页确认是否能访问。',
  OPPORTUNITIES_TIMEOUT: '读取超过10秒，已取消本次请求。请重新读取。',
  OPPORTUNITIES_HTTP: '公开数据接口暂时未能提供结果，请稍后重新读取。',
  OPPORTUNITIES_REJECTED: '返回的数据未通过完整校验，已撤下当前入手机会。请重新读取。',
};

const stamp = (value: string) =>
  new Date(value).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
const reasonLabels: Record<string, string> = {
  TREND_ABOVE_MA60: '收盘价位于 60 日均线上方',
  MA20_ABOVE_MA60: '20 日均线高于 60 日均线',
  POSITIVE_20_SESSION_RETURN: '近 20 个交易日价格动量为正',
  LIQUIDITY_SCREEN_PASSED: '成交活跃度达到筛选条件',
  RISK_SCREEN_PASSED: '通过日线风险筛选',
  UNADJUSTED_PRICES: '使用不复权价格，除权除息可能影响比较',
  RULE_BASED_NOT_PROBABILITY: '规则筛选结果不代表上涨概率',
  SAMPLED_QUOTES_NOT_TICKS: '五分钟采样可能遗漏期间波动',
};
function stateLabel(item: Opportunity, expired: boolean, now: number) {
  if (expired || item.state === 'expired') return '历史推荐 · 已到期';
  if (item.state === 'invalidated') return '入手条件已失效';
  if (!item.state_valid_until || now >= Date.parse(item.state_valid_until)) return '等待新报价';
  return {
    watch: '等待入手条件',
    entry_condition_met: '入手条件已满足',
    invalidated: '当前条件已失效',
    waiting_quote: '等待新报价',
    expired: '历史推荐 · 已到期',
  }[item.state];
}
function quoteClock(checkedAt: string, validUntil: string | null) {
  const until = validUntil ? Date.parse(validUntil) : 0;
  const remaining = Math.max(0, Math.min(until - Date.now(), until - Date.parse(checkedAt)));
  const deadline = performance.now() + remaining;
  return {
    getSnapshot: () => performance.now() < deadline,
    subscribe(notify: () => void) {
      const timer = setTimeout(
        notify,
        Math.min(Math.max(0, deadline - performance.now()) + 1, 2_147_483_647),
      );
      return () => clearTimeout(timer);
    },
  };
}
function OpportunityCard({
  item,
  checkedAt,
  expired,
  saved,
  busy,
  onSave,
  chart,
  asOf,
  chartPending,
  onDetails,
}: {
  item: Opportunity;
  checkedAt: string;
  expired: boolean;
  saved: boolean;
  busy: boolean;
  onSave: () => void;
  chart?: OpportunityChart;
  asOf: string;
  chartPending: boolean;
  onDetails: (button: HTMLButtonElement) => void;
}) {
  const clock = useMemo(
    () => quoteClock(checkedAt, item.state_valid_until),
    [checkedAt, item.state_valid_until],
  );
  const quoteCurrent = useSyncExternalStore(clock.subscribe, clock.getSnapshot);
  const current = !expired && quoteCurrent;
  const state = stateLabel(item, expired, quoteCurrent ? Date.parse(checkedAt) : Infinity);
  return (
    <article className="opp-card" data-instrument={item.instrument_id}>
      <div className="opp-card-top">
        <span className="opp-rank">{String(item.rank).padStart(2, '0')}</span>
        <span className="opp-state" data-active={current && item.state === 'entry_condition_met'}>
          {state}
        </span>
      </div>
      <div className="opp-stock">
        <h3>{item.name}</h3>
        <span>{item.instrument_id.replace('STOCK:', '')}</span>
      </div>
      <StockTags instrumentId={item.instrument_id} name={item.name} />
      <div className="opp-price">
        <strong>{current && item.quote ? item.quote.price : '—'}</strong>
        <span>
          {current && item.quote ? `采样 ${stamp(item.quote.quote_at)}` : '当前价格待核对'}
        </span>
      </div>
      <OpportunitySparkline chart={chart} asOf={asOf} pending={chartPending} />
      <ul className="opp-reasons">
        {item.reasons.map((reason, i) => (
          <li key={i}>
            <Check size={15} />
            {reasonLabels[reason] ?? reason}
          </li>
        ))}
      </ul>
      <div className="opp-entry">
        <div>
          <span>考虑入手区间</span>
          <strong>
            {item.entry_low} – {item.entry_high}
          </strong>
        </div>
        <div>
          <span>跌破后重新评估</span>
          <strong>{item.invalidation_below}</strong>
        </div>
      </div>
      <p className="opp-risk">
        {item.risk_flags.length
          ? item.risk_flags.map((s) => reasonLabels[s] ?? s).join('；')
          : '价格条件不能保证后续上涨；采样之间的变化可能未被记录。'}
      </p>
      <button
        type="button"
        className="opp-chart-open"
        onClick={(event) => onDetails(event.currentTarget)}
      >
        走势与依据 <ChevronRight size={15} aria-hidden="true" />
      </button>
      <div className="opp-card-actions">
        <Button disabled={busy} onClick={onSave}>
          {saved ? <Check size={16} /> : <Bookmark size={16} />} {saved ? '已加入观察' : '加入观察'}
        </Button>
      </div>
    </article>
  );
}

function RecommendationHistory({ config }: { config: PublicMonitorConfig }) {
  const [history, setHistory] = useState<OpportunityHistory>();
  const [detail, setDetail] = useState<Opportunities>();
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const owner = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    owner.current = controller;
    const timeout = setTimeout(() => controller.abort(), 10_000);
    getOpportunityHistory(config, controller.signal)
      .then((value) => {
        if (owner.current === controller && !controller.signal.aborted) setHistory(value);
      })
      .catch(() => {
        if (owner.current === controller) setError('推荐记录暂时无法读取，请重新打开此页。');
      })
      .finally(() => clearTimeout(timeout));
    return () => {
      clearTimeout(timeout);
      owner.current?.abort();
      owner.current = null;
    };
  }, [config]);
  async function select(id: string) {
    owner.current?.abort();
    const controller = new AbortController();
    owner.current = controller;
    setPending(true);
    setDetail(undefined);
    setError('');
    const timeout = setTimeout(() => controller.abort(), 10_000);
    try {
      const value = await getOpportunities(config, controller.signal, id);
      if (owner.current === controller && !controller.signal.aborted) setDetail(value);
    } catch {
      if (owner.current === controller) setError('这份原始推荐暂时无法读取，请重新选择。');
    } finally {
      clearTimeout(timeout);
      if (owner.current === controller) setPending(false);
    }
  }
  return (
    <section className="opp-section">
      <div className="opp-section-title">
        <div>
          <h2>推荐记录</h2>
          <p>保留当时的理由与条件，观察之后的表现。</p>
        </div>
        <History size={22} />
      </div>
      {error && (
        <p role="alert" className="opp-notice">
          {error}
        </p>
      )}
      {!history && !error && <p role="status">正在读取推荐记录…</p>}
      {history && !history.items.length && (
        <div className="opp-empty">
          <History size={30} />
          <h3>还没有已保存的推荐</h3>
          <p>每次完成筛选后保留原始结果；没有候选的交易日也会记录。</p>
        </div>
      )}
      {history && history.items.length > 0 && (
        <div className="opp-history-list">
          {history.items.map((item) => (
            <button key={item.id} onClick={() => void select(item.id)} disabled={pending}>
              <span>
                <b>{item.as_of}</b>
                <small>
                  候选 {item.candidate_count} 只 · 已检查 {item.coverage.evaluated_count} 只
                </small>
              </span>
              <ChevronRight size={20} />
            </button>
          ))}
        </div>
      )}
      {history?.has_more && (
        <p className="opp-muted">仅显示最近 20 次推荐，完整原始记录仍由后台保留。</p>
      )}
      {pending && <p role="status">正在读取原始依据…</p>}
      {detail && (
        <div className="opp-history-detail">
          <h3>{detail.analysis?.as_of} 的原始推荐</h3>
          <p>历史记录用于复盘，不表示当前可以入手。收益评估仍待后续完整行情。</p>
          {detail.candidates.map((item) => (
            <div key={item.id}>
              <b>{item.name}</b>
              <p>
                原入手区间 {item.entry_low} – {item.entry_high}；原失效价 {item.invalidation_below}
              </p>
              <p>{item.reasons.map((s) => reasonLabels[s] ?? s).join('；')}</p>
            </div>
          ))}
          {!detail.candidates.length && <p>这次没有可展示的推荐候选。</p>}
        </div>
      )}
    </section>
  );
}

export function OpportunityHome({ config }: { config: PublicMonitorConfig }) {
  const read = useOpportunities(config);
  const healthUrl = useMemo(() => {
    try {
      return `${validatedPublicMonitorConfig(config).public_api_origin}/health`;
    } catch {
      return undefined;
    }
  }, [config]);
  const [tab, setTab] = useState<'today' | 'watch' | 'monitor' | 'history' | 'ai'>('today');
  const [favorites, setFavorites] = useState<LocalFavorite[]>([]);
  const [storageError, setStorageError] = useState('');
  const [saving, setSaving] = useState<string | null>(null);
  const [settingsTrigger, setSettingsTrigger] = useState<HTMLButtonElement | null>(null);
  const favoriteRead = useRef(0);
  const snapshot = read.data;
  const candidates = snapshot?.candidates ?? [];
  const usable = !read.expired && snapshot?.status === 'ready';
  const [detail, setDetail] = useState<OpportunityDetailSelection | null>(null);
  const acceptCharts = useCallback((charts: OpportunityCharts) => {
    setDetail((old) =>
      old && findOpportunityChart(charts, old.analysis, old.item) ? { ...old, charts } : old,
    );
  }, []);
  const withdrawCharts = useCallback(() => {
    setDetail((old) => (old?.charts ? { ...old, charts: undefined } : old));
  }, []);
  const charts = useOpportunityCharts(
    config,
    snapshot?.analysis ?? null,
    candidates,
    read.visible && !read.error,
    acceptCharts,
    withdrawCharts,
  );
  function refresh() {
    charts.refresh();
    read.refresh();
  }
  const refreshFavorites = useCallback(async () => {
    const id = ++favoriteRead.current;
    try {
      const rows = await listFavorites();
      if (id === favoriteRead.current) {
        setFavorites(rows);
        setStorageError((previous) =>
          previous === '浏览器本地存储不可用，收藏暂时无法保存。' ? '' : previous,
        );
      }
    } catch {
      if (id === favoriteRead.current) setStorageError('浏览器本地存储不可用，收藏暂时无法保存。');
    }
  }, []);
  useEffect(() => {
    const reads = favoriteRead;
    void refreshFavorites();
    const unsubscribe = subscribeFavorites(() => void refreshFavorites());
    return () => {
      reads.current++;
      unsubscribe();
    };
  }, [refreshFavorites]);
  async function toggleFavorite(item: { instrument_id: string; name: string }) {
    if (saving) return;
    setSaving(item.instrument_id);
    setStorageError('');
    try {
      if (favorites.some((v) => v.instrument_id === item.instrument_id))
        await removeFavorite(item.instrument_id);
      else await saveFavorite({ instrument_id: item.instrument_id, name: item.name });
      await refreshFavorites();
    } catch {
      setStorageError('收藏未能保存，请检查浏览器存储权限或收藏数量。');
    } finally {
      setSaving(null);
    }
  }
  const cards = (rows: Opportunity[]) => (
    <div className="opp-grid">
      {rows.map((item) => (
        <OpportunityCard
          key={item.id}
          item={item}
          checkedAt={snapshot!.checked_at}
          expired={!usable}
          asOf={snapshot!.analysis!.as_of}
          chart={charts.data?.items.find((row) => row.candidate_id === item.id)}
          chartPending={charts.pending}
          onDetails={(trigger) =>
            setDetail({
              analysis: { ...snapshot!.analysis! },
              item: structuredClone(item),
              charts: charts.data,
              trigger,
            })
          }
          saved={favorites.some((v) => v.instrument_id === item.instrument_id)}
          busy={saving !== null}
          onSave={() => void toggleFavorite(item)}
        />
      ))}
    </div>
  );
  const nav = [
    { id: 'today', label: '今日机会', icon: TrendingUp },
    { id: 'watch', label: '我的观察', icon: Bookmark },
    { id: 'monitor', label: '五分钟盯盘', icon: Radio },
    { id: 'history', label: '推荐记录', icon: History },
    { id: 'ai', label: 'AI 连接', icon: Laptop },
  ] as const;
  return (
    <div className="opp-shell">
      <a className="public-skip" href="#opportunity-content">
        跳转到主要内容
      </a>
      <header className="opp-header">
        <div className="opp-header-inner">
          <a className="opp-brand" href={config.base_path} aria-label="来财首页">
            <span>
              <TrendingUp size={23} />
            </span>
            <b>来财</b>
            <small>让入手更有依据</small>
          </a>
          <div className="opp-header-actions">
            <span className="opp-local-badge">
              <span />
              免登录 · 个人数据留在本地
            </span>
            <PublicThemeToggle />
            <button
              type="button"
              className="personal-config-open"
              aria-haspopup="dialog"
              onClick={(event) => {
                setDetail(null);
                setSettingsTrigger(event.currentTarget);
              }}
            >
              <Settings2 size={17} aria-hidden="true" />
              个人配置
            </button>
          </div>
        </div>
        <nav className="opp-nav" aria-label="主要导航">
          {nav.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              aria-current={tab === id ? 'page' : undefined}
              onClick={() => setTab(id)}
            >
              <Icon size={17} />
              {label}
              {id === 'watch' && favorites.length > 0 && <small>{favorites.length}</small>}
            </button>
          ))}
        </nav>
      </header>
      <main id="opportunity-content" className="opp-main">
        {storageError && (
          <p role="alert" className="opp-notice">
            {storageError}
          </p>
        )}
        {tab === 'today' && (
          <>
            <section className="opp-hero">
              <div>
                <span className="opp-eyebrow">有依据的选股 · 有条件的入手</span>
                <h1>先选对，再等机会。</h1>
                <p>
                  从趋势、成交活跃度和风险中筛选候选，
                  <br className="opp-desktop-break" />
                  用五分钟检查跟踪入手条件。
                </p>
              </div>
              <div className="opp-hero-note">
                <ListFilter size={23} />
                <strong>宁可等待，也不凑数</strong>
                <span>
                  每天至多 5 个候选
                  <br />
                  适合几天到几周的观察周期
                </span>
              </div>
            </section>
            <section className="opp-section">
              <div className="opp-section-title">
                <div>
                  <h2>今日值得关注</h2>
                  <p>
                    {snapshot?.analysis
                      ? `${snapshot.analysis.universe_id === 'sse50' ? '上证50范围 · ' : ''}依据 ${snapshot.analysis.as_of} 日线 · 已检查 ${snapshot.analysis.coverage.evaluated_count} / ${snapshot.analysis.coverage.universe_count} 只`
                      : '先完成数据核对，再给出推荐。'}
                  </p>
                  {snapshot?.analysis?.universe_id === 'sse50' && (
                    <p>ST、停牌及价格风险依据已完成日线核对；盘中变化等待后续数据确认。</p>
                  )}
                </div>
                <Button
                  variant="outline"
                  disabled={read.pending || !read.visible}
                  onClick={refresh}
                >
                  <RefreshCw size={15} />
                  更新结果
                </Button>
              </div>
              {read.error ? (
                <div className="opp-empty" role="status">
                  <CircleHelp size={31} />
                  <h3>推荐结果暂时无法读取</h3>
                  <p>{readErrorReason[read.errorCode ?? 'OPPORTUNITIES_REJECTED']}</p>
                  <Button disabled={read.pending || !read.visible} onClick={refresh}>
                    重新读取
                  </Button>
                  {healthUrl && (
                    <a href={healthUrl} target="_blank" rel="noopener noreferrer">
                      检查公开接口
                    </a>
                  )}
                  {read.errorCode && (
                    <details>
                      <summary>查看错误代码</summary>
                      <code>{read.errorCode}</code>
                    </details>
                  )}
                  <WholePageUpdate />
                  <Button onClick={() => setTab('monitor')}>
                    查看已有行情
                    <ArrowRight size={15} />
                  </Button>
                </div>
              ) : !snapshot ? (
                <div className="opp-empty" role="status">
                  <ListFilter size={30} />
                  <h3>{read.visible ? '正在核对推荐依据' : '页面隐藏期间已暂停读取'}</h3>
                  <p>行情数据和推荐结果分别检查。</p>
                </div>
              ) : snapshot.status === 'not_ready' ||
                snapshot.status === 'restricted' ||
                snapshot.status === 'unavailable' ? (
                <div className="opp-empty" role="status">
                  <ListFilter size={31} />
                  <h3>选股数据尚未齐备</h3>
                  <p>
                    股票池的日线、风险信息及可公开使用的数据仍需完成核对。现有价格提醒继续独立运行。
                  </p>
                  <Button onClick={() => setTab('monitor')}>
                    继续查看五分钟盯盘
                    <ArrowRight size={15} />
                  </Button>
                </div>
              ) : snapshot.status === 'no_candidates' ? (
                <div className="opp-empty">
                  <Check size={31} />
                  <h3>本次没有符合条件的股票</h3>
                  <p>
                    已经完成本次筛选，没有候选也是一个有效结果。可以回看推荐记录，或继续观察行情。
                  </p>
                </div>
              ) : (
                <>
                  {!usable && (
                    <p className="opp-notice">
                      这份推荐已到期或尚待更新，下方保留原始依据，不代表当前入手机会。
                    </p>
                  )}
                  {charts.error && (
                    <div className="opp-chart-status">
                      <span>日线走势暂不可用，推荐与行情仍可独立查看。</span>
                      <button type="button" onClick={charts.refresh} disabled={!read.visible}>
                        重新读取日线
                      </button>
                    </div>
                  )}
                  {cards(candidates)}
                </>
              )}
            </section>
            <div className="opp-flow">
              <span>
                <b>01</b>规则选出候选
              </span>
              <ChevronRight size={15} />
              <span>
                <b>02</b>等待入手条件
              </span>
              <ChevronRight size={15} />
              <span>
                <b>03</b>记录与复盘
              </span>
            </div>
          </>
        )}
        {tab === 'watch' && (
          <section className="opp-section">
            <div className="opp-section-title">
              <div>
                <h2>我的观察</h2>
                <p>仅保存在当前浏览器；收藏不会增加服务器采集或创建个人提醒。</p>
              </div>
              <Bookmark size={22} />
            </div>
            {!favorites.length ? (
              <div className="opp-empty">
                <Bookmark size={30} />
                <h3>留意值得等待的机会</h3>
                <p>在推荐卡片上点击“加入观察”，下次打开此浏览器仍可查看。</p>
                <Button onClick={() => setTab('today')}>浏览今日机会</Button>
              </div>
            ) : (
              <>
                {cards(
                  candidates.filter((v) =>
                    favorites.some((f) => f.instrument_id === v.instrument_id),
                  ),
                )}
                {favorites
                  .filter((v) => !candidates.some((c) => c.instrument_id === v.instrument_id))
                  .map((item) => (
                    <div className="opp-watch-row" key={item.instrument_id}>
                      <div>
                        <b>{item.name}</b>
                        <span>{item.instrument_id} · 当前没有可核对的推荐</span>
                        <StockTags instrumentId={item.instrument_id} name={item.name} />
                      </div>
                      <Button
                        variant="ghost"
                        disabled={saving !== null}
                        onClick={() => void toggleFavorite(item)}
                      >
                        移除观察
                      </Button>
                    </div>
                  ))}
              </>
            )}
          </section>
        )}
        {tab === 'monitor' && (
          <div className="opp-monitor">
            <PublicMonitor config={config} embedded />
          </div>
        )}
        {tab === 'history' && <RecommendationHistory config={config} />}
        {tab === 'ai' && <AiConnectionPanel />}
      </main>
      {settingsTrigger && (
        <PersonalConfigDialog trigger={settingsTrigger} onClose={() => setSettingsTrigger(null)} />
      )}
      {detail && (
        <OpportunityDetails
          key={detail.item.id}
          selection={detail}
          latestAnalysisId={snapshot?.analysis?.id}
          onClose={() => setDetail(null)}
        />
      )}
      <footer className="opp-footer">
        <span>共享推荐 · 五分钟采集 · 不连接实盘交易</span>
        <span>个人收藏与连接设置仅保存在此浏览器</span>
        <WholePageUpdate />
      </footer>
    </div>
  );
}
