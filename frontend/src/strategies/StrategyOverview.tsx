import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUpRight, ChevronDown, LoaderCircle, RefreshCw, Search } from 'lucide-react';
import { Button } from '../components/ui/button';
import {
  getStrategyOverview,
  normalizeOverviewOptions,
  overviewFamily,
  overviewKey,
  OverviewApiError,
  OVERVIEW_DEFAULTS,
  type OverviewFilters,
  type OverviewItem,
  type OverviewScope,
} from './overview-api';
import { strategyTargetUrl } from './strategy-links';
import './overview.css';

const intent = {
  disabled: '未启用',
  running: '已配置运行',
  paused: '已配置暂停',
  stopped: '已配置停止',
};
const actual = {
  disabled: '未启用',
  running: '观察调度就绪',
  paused: '已暂停',
  stopped: '已停止',
  blocked: '前置条件受阻',
};
const taskStatus = {
  queued: '排队',
  running: '运行',
  retry_wait: '等待重试',
  succeeded: '成功',
  failed: '失败',
  missed: '错过窗口',
  blocked: '受阻',
};
const algorithm = { 'dual-ma': '双均线趋势', 'price-momentum': '价格动量' };
const visible = () => document.visibilityState === 'visible';
const subscribeVisible = (notify: () => void) => {
  document.addEventListener('visibilitychange', notify);
  return () => document.removeEventListener('visibilitychange', notify);
};
function expiryStore(deadline: number | undefined) {
  let expired = deadline !== undefined && performance.now() >= deadline;
  return {
    getSnapshot: () => expired,
    getServerSnapshot: () => deadline !== undefined,
    subscribe(notify: () => void) {
      if (deadline === undefined) return () => {};
      let active = true,
        timer: ReturnType<typeof setTimeout> | undefined;
      const tick = () => {
        if (!active) return;
        const remaining = deadline - performance.now();
        if (remaining <= 0) {
          if (!expired) {
            expired = true;
            notify();
          }
        } else timer = setTimeout(tick, Math.ceil(remaining));
      };
      tick();
      return () => {
        active = false;
        clearTimeout(timer);
      };
    },
  };
}
function useOverview(scope: OverviewScope, filters: OverviewFilters) {
  const client = useQueryClient(),
    family = useMemo(() => overviewFamily(scope), [scope]);
  const isVisible = useSyncExternalStore(subscribeVisible, visible, () => false);
  const query = useQuery({
    queryKey: overviewKey({ scope, ...filters }),
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getStrategyOverview({ scope, ...filters }, signal);
      } catch (error) {
        if (
          !signal.aborted &&
          error instanceof OverviewApiError &&
          (error.status === 403 || error.code === 'INVALID_RESPONSE')
        )
          for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
            if (JSON.stringify(cached.queryKey) !== JSON.stringify(queryKey))
              void cached.cancel({ silent: true, revert: false });
            cached.setState({ data: undefined, dataUpdatedAt: 0 });
          }
        throw error;
      }
    },
    enabled: isVisible,
    retry: false,
    staleTime: 0,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
    structuralSharing: false,
  });
  useEffect(
    () => () => {
      void client.cancelQueries({ queryKey: family });
      client.removeQueries({ queryKey: family });
    },
    [client, family],
  );
  useEffect(() => {
    if (!isVisible) void client.cancelQueries({ queryKey: family });
  }, [client, family, isVisible]);
  const store = useMemo(
    () => expiryStore(query.data?.expiresAtMonotonic),
    [query.data?.expiresAtMonotonic],
  );
  const expired = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  return {
    query,
    expired,
    fresh: Boolean(query.data) && isVisible && !expired && !query.isError && !query.isFetching,
    response: query.data?.response,
  };
}
const stamp = (value: string) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    dateStyle: 'short',
    timeStyle: 'medium',
    hour12: false,
  }).format(new Date(value));
function OverviewRow({
  item,
  fresh,
  locked,
}: {
  item: OverviewItem;
  fresh: boolean;
  locked: boolean;
}) {
  const { release, instrument, runtime } = item,
    run = runtime.last_run;
  const href = strategyTargetUrl({
    kind: 'release',
    releaseId: release.id,
    scope: runtime.data_mode,
    instrumentId: instrument.id,
  });
  return (
    <li className="strategy-overview-row" data-release-id={release.id} data-current={fresh}>
      <div className="sov-row-heading">
        <div className="sov-identity">
          <h3>{release.config.name}</h3>
          <span className="sov-version">发布 v{release.version}</span>
          {release.archived && <span className="sov-archived">已归档</span>}
        </div>
        {locked ? (
          <Button variant="link" size="small" disabled>
            查看固定版本 <ArrowUpRight size={13} />
          </Button>
        ) : (
          <Button asChild variant="link" size="small">
            <a href={href}>
              查看固定版本 <ArrowUpRight size={13} />
            </a>
          </Button>
        )}
      </div>
      <p className="sov-hypothesis">{release.config.hypothesis}</p>
      <div className="sov-description">
        <span>
          {instrument.name} · {instrument.venue === 'TEST' ? 'TEST' : instrument.symbol}
        </span>
        <span>
          {instrument.asset_type === 'stock' ? '股票' : 'ETF'} ·{' '}
          {algorithm[release.config.algorithm_id]}
        </span>
        <span>输出：方向与目标权重</span>
      </div>
      <dl className="sov-summary">
        <div>
          <dt>{fresh ? '配置意图' : '原快照配置意图'}</dt>
          <dd>{intent[runtime.instance.desired_state]}</dd>
        </div>
        <div>
          <dt>核验状态</dt>
          <dd className={fresh && runtime.instance.actual_state === 'running' ? 'sov-ready' : ''}>
            {fresh ? actual[runtime.instance.actual_state] : '当前状态待核对'}
          </dd>
        </div>
        <div>
          <dt>可见账户</dt>
          <dd>
            {fresh ? (
              <>
                {item.visible_account_count}
                <small> 个</small>
              </>
            ) : (
              '数量待核对'
            )}
          </dd>
        </div>
        <div>
          <dt>最近任务更新</dt>
          <dd>
            {run ? (
              <>
                <span>
                  {fresh ? '' : '原快照 · '}
                  {taskStatus[run.status]}
                </span>
                <time dateTime={run.updated_at}>{stamp(run.updated_at)} · 北京时间</time>
              </>
            ) : (
              '尚无任务记录'
            )}
          </dd>
        </div>
      </dl>
      <details className="sov-details">
        <summary>
          展开此版本配置与运行依据 <ChevronDown size={14} />
        </summary>
        <p>
          一行只对应这个发布版本；归档不停止调度，发布不代表盈利认证。只计本范围未归档的可见策略账户，不含隐藏基准。不将任务更新时间解释为执行开始、完成或成交。
        </p>
        <dl>
          <div>
            <dt>完整研究假设</dt>
            <dd>{release.config.hypothesis}</dd>
          </div>
          <div>
            <dt>品种完整标识</dt>
            <dd>{instrument.id}</dd>
          </div>
          <div>
            <dt>发布时点 · UTC</dt>
            <dd>
              <time dateTime={release.published_at}>{release.published_at}</time>
            </dd>
          </div>
          <div>
            <dt>观察调度说明</dt>
            <dd>{fresh ? runtime.instance.reason : '仅保留原快照，当前状态尚未重新核对。'}</dd>
          </div>
          <div>
            <dt>原配置意图时点 · UTC</dt>
            <dd>
              {runtime.instance.updated_at} · 修订 {runtime.instance.revision}
            </dd>
          </div>
          <div>
            <dt>本次检查 · UTC</dt>
            <dd>{runtime.checked_at}</dd>
          </div>
          <div>
            <dt>独立后台扫描 · UTC</dt>
            <dd>{runtime.worker_last_scan ?? '尚无扫描依据'}</dd>
          </div>
          <div>
            <dt>后台依据 / 登记</dt>
            <dd>
              {fresh
                ? { online: '独立心跳近期', late: '独立心跳延迟', unknown: '后台状态未知' }[
                    runtime.worker_status
                  ]
                : '当前待核对'}{' '}
              · {runtime.registered ? (fresh ? '本次已核对登记' : '原快照已登记') : '尚未核对登记'}
            </dd>
          </div>
          <div>
            <dt>最近观察</dt>
            <dd>
              {runtime.latest_observation
                ? `${runtime.latest_observation.decision_date} · ${runtime.latest_observation.kind === 'formal' ? '正式观察' : '初始化'} · ${runtime.latest_observation.status === 'insufficient' ? '样本不足' : '规则判断记录'}`
                : '尚无观察，不填中性或零值'}
            </dd>
          </div>
          <div>
            <dt>观察生成 / 记录 · UTC</dt>
            <dd>
              {runtime.latest_observation
                ? `${runtime.latest_observation.generated_at} / ${runtime.latest_observation.recorded_at}`
                : '—'}
            </dd>
          </div>
          <div>
            <dt>下个窗口 · UTC</dt>
            <dd>
              {runtime.next_window
                ? `${runtime.next_window.decision_date} · ${runtime.next_window.window_start} 至 ${runtime.next_window.window_end}`
                : '尚不可确定'}
            </dd>
          </div>
          <div>
            <dt>下次重试 · UTC</dt>
            <dd>{runtime.next_retry_at ?? '未登记重试时点'}</dd>
          </div>
          <div>
            <dt>运行 / 任务原因</dt>
            <dd>
              {runtime.instance.reason_code ?? '无'} / {run?.reason_code ?? '无'}
            </dd>
          </div>
          <div>
            <dt>固定发布</dt>
            <dd>
              <code>{release.id}</code>
            </dd>
          </div>
          <div>
            <dt>实现版本</dt>
            <dd>
              <code>{release.strategy_version_id}</code>
            </dd>
          </div>
          <div>
            <dt>配置 / 代码指纹</dt>
            <dd>
              <code>{release.config_hash}</code>
              <code>{release.code_hash}</code>
            </dd>
          </div>
        </dl>
      </details>
    </li>
  );
}
function OverviewContent({
  scope,
  navigationLocked,
}: {
  scope: OverviewScope;
  navigationLocked: boolean;
}) {
  const [form, setForm] = useState<OverviewFilters>({ ...OVERVIEW_DEFAULTS });
  const [filters, setFilters] = useState<OverviewFilters>({ ...OVERVIEW_DEFAULTS });
  const [limit, setLimit] = useState(4),
    [inputError, setInputError] = useState(false);
  const reading = useOverview(scope, filters),
    { query, response, fresh } = reading;
  const apply = () => {
    try {
      setFilters(normalizeOverviewOptions({ scope, ...form }).filters);
      setLimit(4);
      setInputError(false);
    } catch {
      setInputError(true);
    }
  };
  const select = (name: keyof OverviewFilters, label: string, choices: [string, string][]) => (
    <label>
      <span>{label}</span>
      <select
        aria-label={`总览${label}`}
        value={String(form[name] ?? '')}
        onChange={(event) => setForm({ ...form, [name]: event.target.value || null })}
      >
        <option value="">全部</option>
        {choices.map(([value, text]) => (
          <option key={value} value={value}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <section
      className="panel strategy-overview"
      aria-label="已发布策略运行总览"
      data-testid="strategy-overview"
      data-current={fresh}
    >
      <div className="sov-heading">
        <div>
          <span className="eyebrow">PUBLISHED / 已发布版本</span>
          <h2>策略运行总览</h2>
          <p>逐个核对固定版本，不替你选择最新或表现最好的策略。</p>
        </div>
        <Button
          variant="ghost"
          size="small"
          aria-label="刷新运行总览"
          className="sov-refresh"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          {query.isFetching ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}
          <span>刷新运行总览</span>
        </Button>
      </div>
      {scope === 'fixture' && (
        <p className="sov-fixture" role="status">
          显式 TEST 夹具范围 · 非真实运行或业绩
        </p>
      )}
      <details className="sov-filter-panel">
        <summary>
          筛选与排序 <ChevronDown size={14} />
        </summary>
        <form
          className="sov-filters"
          onSubmit={(event) => {
            event.preventDefault();
            apply();
          }}
        >
          <label className="sov-search">
            <span>搜索策略或品种</span>
            <div>
              <Search size={15} />
              <input
                aria-label="搜索策略或品种"
                type="search"
                maxLength={160}
                value={form.q}
                placeholder="名称、研究假设或品种"
                onChange={(event) => setForm({ ...form, q: event.target.value })}
              />
            </div>
          </label>
          {select('algorithm_id', '算法类型', Object.entries(algorithm))}
          {select('actual_state', '核验状态', Object.entries(actual))}
          <div className="sov-filter-actions">
            <Button variant="outline" size="small" type="submit">
              应用筛选
            </Button>
          </div>
          <details className="sov-more-filters">
            <summary>
              更多筛选 <ChevronDown size={14} />
            </summary>
            <div className="sov-extra-filters">
              {select(
                'category_id',
                '市场分类',
                response?.categories.map(({ id, label }) => [id, label]) ?? [],
              )}
              {select('asset_type', '工具类型', [
                ['etf', 'ETF'],
                ['stock', '股票'],
              ])}
              {select('desired_state', '配置意图', Object.entries(intent))}
              <label>
                <span>排序</span>
                <select
                  aria-label="总览排序"
                  value={form.sort}
                  onChange={(event) =>
                    setForm({ ...form, sort: event.target.value as OverviewFilters['sort'] })
                  }
                >
                  <option value="published">发布时间</option>
                  <option value="name">名称</option>
                </select>
              </label>
              <label className="sov-archive">
                <input
                  type="checkbox"
                  checked={form.include_archived}
                  onChange={(event) => setForm({ ...form, include_archived: event.target.checked })}
                />
                含已归档
              </label>
            </div>
          </details>
        </form>
      </details>
      {inputError && (
        <p className="sov-error" role="alert">
          搜索词最多80个字符；请核对筛选条件。
        </p>
      )}
      <div className="sov-context" role="status">
        {response ? (
          <>
            <span>{response.total} 个发布版本 · 完整结果</span>
            <span>
              {fresh ? '核验于' : '原快照'}{' '}
              <time dateTime={response.checked_at}>{stamp(response.checked_at)} · 北京时间</time>
              {!fresh && '；当前状态未确认'}
            </span>
          </>
        ) : (
          <span>
            {query.isFetching
              ? '正在读取已发布版本，不影响草稿编辑。'
              : '尚未取得可核对的发布总览。'}
          </span>
        )}
      </div>
      {query.isError && (
        <p className="sov-error" role="alert">
          {query.error instanceof OverviewApiError && query.error.code === 'CAPACITY_EXCEEDED'
            ? '候选超过有界容量，请收窄筛选后重新读取。'
            : query.error instanceof OverviewApiError && query.error.status === 403
              ? '总览读取权限已撤回，旧总览已撤下。'
              : query.error instanceof OverviewApiError && query.error.code === 'INVALID_RESPONSE'
                ? '总览响应未通过核验，旧总览已撤下。'
                : '总览读取未完成；旧目录仅保留原时点，不作为当前运行依据。'}
        </p>
      )}
      {response && (
        <>
          {response.items.length ? (
            <ul className="sov-list">
              {response.items.slice(0, limit).map((item) => (
                <OverviewRow
                  key={item.release.id}
                  item={item}
                  fresh={fresh}
                  locked={navigationLocked}
                />
              ))}
            </ul>
          ) : (
            <p className="sov-empty">
              这个范围尚无匹配的已发布版本。草稿仍可在下方编辑；不会改选其他版本。
            </p>
          )}
          {limit < response.items.length && (
            <Button variant="link" size="small" onClick={() => setLimit((value) => value + 4)}>
              展开更多发布版本（{response.items.length - limit}）<ChevronDown size={14} />
            </Button>
          )}
        </>
      )}
      <p className="sov-boundary">
        发布版本、配置意图与单次任务分别展示；配置启用不代表后台在线，任务成功不代表成交或盈利。总览只读，不会启停调度、创建账户或提交交易。每次完整查询最多200个候选，超限需收窄筛选，不截断冒充完整。
      </p>
      {navigationLocked && (
        <p className="sov-locked">
          草稿有未保存修改或操作尚未结束；版本跳转已锁定，筛选与展开不影响当前输入。
        </p>
      )}
    </section>
  );
}
export function StrategyOverview({
  scope = 'real',
  navigationLocked = false,
}: {
  scope?: OverviewScope;
  navigationLocked?: boolean;
}) {
  return <OverviewContent key={scope} scope={scope} navigationLocked={navigationLocked} />;
}
