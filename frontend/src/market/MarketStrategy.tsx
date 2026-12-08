import {
  createContext,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefCallback,
} from 'react';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { StrategyTarget } from '../strategies/strategy-links';
import type { StrategyObservation } from '../strategies/observation-api';
import {
  getMarketStrategyDirectory,
  getMarketStrategyHistory,
  getMarketStrategySummary,
  validateMarketStrategyDirectoryPages,
  validateMarketStrategyHistoryPages,
  MarketStrategyApiError,
  strategyMicros,
  type MarketStrategyDirectory,
  type MarketStrategyHistory as HistoryPage,
  type MarketStrategyScope,
  type MarketStrategySelection,
} from './market-strategy-api';
import { RememberedMarketDetails, useMarketDisclosure } from './market-disclosures';
import { useMarketQueryIntent } from './market-query-intents';
import {
  useMarketAppendReading,
  useOwnedMarketReader,
  useRemovedMarketFocus,
} from './market-query-reader';
import './market-strategy.css';

type ProviderProps = {
  scope: MarketStrategyScope;
  instrumentId: string;
  selection: MarketStrategySelection;
  selectionInvalid: boolean;
  onSelectionChange: (selection: Exclude<MarketStrategySelection, null>) => void;
  researchEnabled?: boolean;
  readingReady?: boolean;
  children: ReactNode;
};
function message(error: unknown) {
  if (error instanceof MarketStrategyApiError) {
    if (error.status === 403) return '此范围或所选发布不允许读取；已撤下旧策略内容。';
    if (error.status === 404) return '所选发布或接口不可读取；不会替换成其他版本。';
    if (error.code === 'INVALID_RESPONSE')
      return '策略响应未通过核验；已撤下旧内容，未采用替代数据。';
    if (error.status === 409) return '固定读取上下文已变化，请刷新本区块重新核对。';
  }
  return '策略信息暂不可读取；未使用其他版本或演示结果替代。';
}
const ratio = (value: string | null) =>
  value === null
    ? '—'
    : new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 }).format(
        Number(value),
      );
const direction = { bullish: '偏多', bearish: '偏空', neutral: '中性' };
function metric(row: StrategyObservation['metrics'][number]) {
  return row.unit === 'ratio'
    ? ratio(row.value)
    : new Intl.NumberFormat('zh-CN', {
        maximumFractionDigits: row.unit === 'integer' ? 0 : 4,
      }).format(Number(row.value));
}
function stamp(value: string) {
  return (
    <time dateTime={value} title={value}>
      {new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(new Date(value))}
    </time>
  );
}
function Notice({
  children,
  error = false,
  retry,
}: {
  children: ReactNode;
  error?: boolean;
  retry?: () => void;
}) {
  return (
    <div className="msc-notice" role={error ? 'alert' : 'status'}>
      <p>{children}</p>
      {retry && (
        <Button variant="link" size="small" onClick={retry}>
          重新核对策略
        </Button>
      )}
    </div>
  );
}
function useController({
  scope,
  instrumentId,
  selection,
  selectionInvalid,
  onSelectionChange,
  researchEnabled = true,
  readingReady = true,
}: ProviderProps) {
  const client = useQueryClient();
  const reader = useId();
  const includeArchived = selection?.kind === 'release' ? selection.includeArchived : false;
  const directoryPreferenceKey = `${scope}:${instrumentId}:${includeArchived}`;
  const [directoryOpen, rememberDirectoryOpen] = useMarketQueryIntent('strategy.directory');
  const [directoryPreference, setDirectoryPreference] = useState({
    key: directoryPreferenceKey,
    archived: includeArchived,
  });
  const archived =
    directoryPreference.key === directoryPreferenceKey
      ? directoryPreference.archived
      : includeArchived;
  const setArchived = (value: boolean) => {
    setDirectoryPreference({ key: directoryPreferenceKey, archived: value });
    setDirectoryGeneration((n) => n + 1);
  };
  const [generation, setGeneration] = useState(0),
    [historyGeneration, setHistoryGeneration] = useState(0),
    [directoryGeneration, setDirectoryGeneration] = useState(0);
  const [historyRequestedFor, setHistoryRequestedFor] = useState('');
  const setDirectoryOpen = (value: boolean) => {
    if (!value && directoryOpen) setDirectoryGeneration((n) => n + 1);
    rememberDirectoryOpen(value);
  };
  const releaseId = selection?.kind === 'release' ? selection.releaseId : null;
  const subject = `${scope}:${instrumentId}:${releaseId ?? selection?.kind ?? 'invalid'}:${includeArchived}`;
  const family = useMemo(
    () => ['service', 'market-strategies', scope, instrumentId] as const,
    [scope, instrumentId],
  );
  const target = { scope, instrumentId, includeArchived, releaseId: releaseId! };
  const historyAllowed = researchEnabled || historyRequestedFor === subject;
  const withdraw = (error: unknown, signal: AbortSignal, currentKey: readonly unknown[]) => {
    if (
      signal.aborted ||
      !(error instanceof MarketStrategyApiError) ||
      !(error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE')
    )
      return;
    for (const query of client.getQueryCache().findAll({ queryKey: family })) {
      if (JSON.stringify(query.queryKey) !== JSON.stringify(currentKey))
        void query.cancel({ silent: true, revert: false });
      query.setState({
        data: undefined,
        dataUpdatedAt: 0,
        status: 'error',
        error,
        fetchStatus: 'idle',
      });
    }
  };
  const summary = useQuery({
    queryKey: [...family, 'summary', releaseId, includeArchived, reader, generation],
    queryFn: async ({ signal, queryKey }) => {
      const readStartedAt = performance.now();
      try {
        return { data: await getMarketStrategySummary(target, signal), readStartedAt };
      } catch (error) {
        withdraw(error, signal, queryKey);
        throw error;
      }
    },
    enabled: readingReady && !selectionInvalid && releaseId !== null && historyAllowed,
    staleTime: 0,
    refetchInterval: researchEnabled ? 60_000 : false,
    retry: false,
  });
  const sealed = summary.data?.data;
  const historyKey = useMemo(
    () => [
      ...family,
      'history',
      releaseId,
      includeArchived,
      sealed?.release.config_hash,
      sealed?.release.code_hash,
      reader,
      generation,
      historyGeneration,
    ],
    [
      family,
      releaseId,
      includeArchived,
      sealed?.release.config_hash,
      sealed?.release.code_hash,
      reader,
      generation,
      historyGeneration,
    ],
  );
  const historyEnabled =
    readingReady &&
    !selectionInvalid &&
    releaseId !== null &&
    historyAllowed &&
    sealed !== undefined &&
    !summary.isError &&
    !summary.isFetching;
  const history = useInfiniteQuery({
    queryKey: historyKey,
    initialPageParam: { previous: [] } as {
      previous: HistoryPage[];
      context?: string;
      cursor?: string;
    },
    queryFn: async ({ signal, pageParam, queryKey }) => {
      try {
        const page = await getMarketStrategyHistory(
          { ...target, limit: 20, context: pageParam.context, cursor: pageParam.cursor },
          sealed!.release,
          signal,
        );
        validateMarketStrategyHistoryPages([...pageParam.previous, page]);
        return page;
      } catch (error) {
        withdraw(error, signal, queryKey);
        throw error;
      }
    },
    getNextPageParam: (last, pages) =>
      last.next_cursor
        ? { previous: pages, context: last.context, cursor: last.next_cursor }
        : undefined,
    enabled: historyEnabled,
    staleTime: Infinity,
    retry: false,
  });
  useOwnedMarketReader(client, historyKey, historyEnabled);
  const directoryKey = useMemo(
    () => [...family, 'directory', archived, reader, generation, directoryGeneration],
    [family, archived, reader, generation, directoryGeneration],
  );
  const directory = useInfiniteQuery({
    queryKey: directoryKey,
    initialPageParam: { previous: [] } as {
      previous: MarketStrategyDirectory[];
      context?: string;
      cursor?: string;
    },
    queryFn: async ({ signal, pageParam, queryKey }) => {
      try {
        const page = await getMarketStrategyDirectory(
          {
            scope,
            instrumentId,
            includeArchived: archived,
            limit: 20,
            context: pageParam.context,
            cursor: pageParam.cursor,
          },
          signal,
        );
        validateMarketStrategyDirectoryPages([...pageParam.previous, page]);
        return page;
      } catch (error) {
        withdraw(error, signal, queryKey);
        throw error;
      }
    },
    getNextPageParam: (last, pages) =>
      last.next_cursor
        ? { previous: pages, context: last.context, cursor: last.next_cursor }
        : undefined,
    enabled: readingReady && directoryOpen,
    staleTime: Infinity,
    retry: false,
  });
  useOwnedMarketReader(client, directoryKey, readingReady && directoryOpen);
  const change = (value: Exclude<MarketStrategySelection, null>) => {
    setGeneration((n) => n + 1);
    setDirectoryOpen(false);
    onSelectionChange(value);
  };
  const reload = () => setGeneration((n) => n + 1);
  return {
    scope,
    instrumentId,
    selection,
    selectionInvalid,
    researchEnabled,
    readingReady,
    summary,
    history,
    directory,
    directoryOpen,
    setDirectoryOpen,
    archived,
    setArchived,
    change,
    reload,
    refreshHistory: () => setHistoryGeneration((n) => n + 1),
    refreshDirectory: () => setDirectoryGeneration((n) => n + 1),
    readHistory: () => setHistoryRequestedFor(subject),
    historyAllowed,
    historyEnabled,
    subject,
  };
}
type State = ReturnType<typeof useController>;
const Context = createContext<State | null>(null);
function useStrategy() {
  const value = useContext(Context);
  if (!value) throw new Error('MarketStrategyProvider required');
  return value;
}
export function MarketStrategyProvider(props: ProviderProps) {
  const value = useController(props);
  return <Context.Provider value={value}>{props.children}</Context.Provider>;
}
function Selector() {
  const state = useStrategy(),
    { selection, directory, archived } = state;
  const directoryId = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const appendControl = useRef<HTMLButtonElement>(null);
  const returnFocus = useRemovedMarketFocus(toggle);
  const invalidDirectory =
    directory.isError &&
    directory.error instanceof MarketStrategyApiError &&
    (directory.error.status === 409 ||
      directory.error.status === 403 ||
      directory.error.status === 404 ||
      directory.error.code === 'INVALID_RESPONSE');
  const choices = invalidDirectory
    ? []
    : (directory.data?.pages.flatMap((page) => page.items) ?? []);
  const current = !state.summary.isError ? state.summary.data?.data.release : undefined;
  const selectedId =
    selection?.kind === 'release'
      ? selection.releaseId
      : selection?.kind === 'fixed'
        ? 'fixed'
        : '';
  const append = useMarketAppendReading({
    control: appendControl,
    context: directory.data?.pages[0]?.context ?? '',
    enabled: state.readingReady && state.directoryOpen && !invalidDirectory,
    pageCount: directory.data?.pages.length ?? 0,
    fetching: directory.isFetching,
    nextError: directory.isFetchNextPageError,
    next: !!directory.hasNextPage,
    error: directory.isError,
    fetchingNow: () => directory.isFetching,
  });
  return (
    <div className="msc-selector">
      <label htmlFor={`market-strategy-${state.scope}-${state.instrumentId}`}>策略观察</label>
      <select
        id={`market-strategy-${state.scope}-${state.instrumentId}`}
        aria-label="选择市场策略"
        value={selectedId}
        onFocus={() => state.setDirectoryOpen(true)}
        onPointerDown={() => state.setDirectoryOpen(true)}
        onChange={(event) => {
          const id = event.target.value;
          state.change(
            id === 'fixed'
              ? { kind: 'fixed' }
              : {
                  kind: 'release',
                  releaseId: id,
                  includeArchived:
                    archived || choices.find((r) => r.release_id === id)?.archived === true,
                },
          );
        }}
      >
        {!selectedId && (
          <option value="" disabled>
            所选策略尚未核验
          </option>
        )}
        <option value="fixed">固定价格观察 · MA5 / MA20</option>
        {selection?.kind === 'release' &&
          !choices.some((r) => r.release_id === selection.releaseId) && (
            <option value={selection.releaseId}>
              {current
                ? `${current.config.name} · v${current.version}${current.archived ? '（已归档）' : ''}`
                : '正在核对所选发布'}
            </option>
          )}
        {choices.map((r) => (
          <option key={r.release_id} value={r.release_id}>
            {r.name} · v{r.version}
            {r.archived ? '（已归档）' : ''}
          </option>
        ))}
      </select>
      <Button
        ref={toggle}
        variant="link"
        size="small"
        aria-expanded={state.directoryOpen}
        aria-controls={directoryId}
        onClick={() => {
          append.cancel();
          state.setDirectoryOpen(!state.directoryOpen);
        }}
      >
        {state.directoryOpen ? '收起策略目录' : '展开策略目录'}
      </Button>
      {state.directoryOpen && (
        <div
          id={directoryId}
          className="msc-directory"
          ref={returnFocus}
          data-market-layout-pending={directory.isFetching ? '' : undefined}
        >
          <label className="msc-check">
            <input
              type="checkbox"
              checked={archived}
              onChange={(event) => {
                append.cancel();
                state.setArchived(event.target.checked);
              }}
            />
            包含已归档策略
          </label>
          <Button
            variant="link"
            size="small"
            aria-disabled={directory.isFetching || !state.readingReady}
            onClick={() => {
              if (directory.isFetching || !state.readingReady) return;
              append.cancel();
              state.refreshDirectory();
            }}
          >
            重新读取策略目录
          </Button>
          {directory.isPending && <p>正在读取注册策略…</p>}
          {directory.isError && (
            <Notice
              error
              retry={
                directory.isFetchNextPageError && !invalidDirectory
                  ? () => void directory.fetchNextPage()
                  : state.refreshDirectory
              }
            >
              {message(directory.error)}
            </Notice>
          )}
          {directory.data && !invalidDirectory && (
            <p>
              {directory.isError ? '仅保留已核前缀' : '已载入'} {choices.length} /{' '}
              {directory.data.pages[0].total_count} 个注册发布
            </p>
          )}
          {append.show && (
            <Button
              ref={appendControl}
              variant="link"
              size="small"
              data-market-strategy-append="directory"
              aria-disabled={directory.isFetching || append.completed || invalidDirectory}
              tabIndex={append.completed ? -1 : undefined}
              onClick={() => append.append(() => directory.fetchNextPage())}
            >
              {directory.isFetchingNextPage
                ? '正在读取更多策略'
                : append.completed
                  ? '已读完本批策略'
                  : directory.isFetchNextPageError && !invalidDirectory
                    ? '重试本批策略下一页'
                    : invalidDirectory
                      ? '本批策略不可继续'
                      : '加载更多策略'}
              <ChevronDown size={13} />
            </Button>
          )}
          {!invalidDirectory && directory.data?.pages[0].total_count === 0 && (
            <p>此品种没有可选注册发布，固定价格观察仍独立保留。</p>
          )}
        </div>
      )}
    </div>
  );
}
function useAge(state: State) {
  const [tick, setTick] = useState(0),
    reading = state.summary.data;
  useEffect(() => {
    if (!reading) return;
    const row = reading.data.runtime.latest_observation;
    const anchors = [reading.readStartedAt + 180_000];
    const scan = reading.data.runtime.worker_last_scan;
    if (scan)
      anchors.push(
        reading.readStartedAt +
          180_000 -
          Number(strategyMicros(reading.data.as_of)! - strategyMicros(scan)!) / 1000,
      );
    if (row)
      anchors.push(
        reading.readStartedAt +
          Number(strategyMicros(row.valid_until)! - strategyMicros(reading.data.as_of)!) / 1000,
      );
    const remaining = anchors.map((deadline) => deadline - performance.now()).filter((n) => n > 0);
    if (!remaining.length) return;
    const timer = setTimeout(() => setTick((n) => n + 1), Math.ceil(Math.min(...remaining)) + 1);
    return () => clearTimeout(timer);
  }, [reading, tick]);
  if (!reading) return { fresh: false, now: 0n };
  const now =
    strategyMicros(reading.data.as_of)! +
    BigInt(Math.floor(Math.max(0, performance.now() - reading.readStartedAt) * 1000));
  const wall = BigInt(Date.now()) * 1000n;
  return {
    fresh: performance.now() - reading.readStartedAt < 180_000,
    now: now > wall ? now : wall,
  };
}
export function MarketStrategyCard({
  onStrategy,
  fixedSlot,
}: {
  onStrategy: (target: StrategyTarget) => void;
  fixedSlot: (selector: ReactNode) => ReactNode;
}) {
  const state = useStrategy(),
    { summary, selection } = state;
  const age = useAge(state),
    data = !summary.isError ? summary.data?.data : undefined;
  if (selection?.kind === 'fixed' && !state.selectionInvalid) return fixedSlot(<Selector />);
  const row = data?.runtime.latest_observation;
  const runtime = data?.runtime;
  const heartbeatFresh = !!(
    runtime?.worker_last_scan &&
    age.fresh &&
    age.now - strategyMicros(runtime.worker_last_scan)! <= 180_000_000n
  );
  const active = !!(
    row &&
    runtime &&
    state.readingReady &&
    state.researchEnabled &&
    data?.instrument_research_enabled &&
    !summary.isFetching &&
    age.fresh &&
    row.status === 'valid' &&
    row.kind === 'formal' &&
    row.instance_revision === runtime.instance.revision &&
    strategyMicros(row.valid_until)! > age.now &&
    runtime.instance.desired_state === 'running' &&
    runtime.instance.actual_state === 'running' &&
    runtime.registered &&
    runtime.worker_status === 'online' &&
    heartbeatFresh
  );
  let status = '尚无本版本观察';
  if (row)
    status = summary.isFetching
      ? '正在重新核对，旧观察非当前结果'
      : row.status === 'insufficient'
        ? '样本不足'
        : row.kind === 'initialization'
          ? '初始化参考，非正式信号'
          : row.instance_revision !== runtime!.instance.revision
            ? '旧调度修订的观察'
            : strategyMicros(row.valid_until)! <= age.now
              ? '观察已过有效期'
              : !age.fresh
                ? '运行依据已过期，待重新核对'
                : active
                  ? '当前有效观察'
                  : '保留的观察，非当前有效信号';
  return (
    <aside className="panel strategy-card msc-card" aria-label="所选注册策略观察">
      <Selector />
      {state.selectionInvalid || !selection ? (
        <Notice>策略选择无效或与当前范围不符；请显式选择，不会自动替换版本。</Notice>
      ) : !state.historyAllowed ? (
        <>
          <Notice>本品种当前研究输出未开放，可显式读取所选版本的只读历史。</Notice>
          <Button variant="outline" onClick={state.readHistory}>
            查看所选策略只读历史
          </Button>
        </>
      ) : summary.isError ? (
        <Notice error retry={state.reload}>
          {message(summary.error)}
        </Notice>
      ) : !data ? (
        <Notice>正在核对所选发布与观察…</Notice>
      ) : (
        <>
          <div className="msc-title">
            <h2>{data.release.config.name}</h2>
            <span className="badge badge-neutral">
              v{data.release.version}
              {data.release.archived ? ' · 已归档' : ''}
            </span>
          </div>
          <p className="msc-caption">
            {state.instrumentId} · 方向与目标权重 ·{' '}
            {state.scope === 'fixture' ? 'TEST 隔离观察' : '真实研究范围'}
          </p>
          <p className="msc-status" role="status">
            {status}
          </p>
          {(!state.researchEnabled || !data.instrument_research_enabled) && (
            <p className="msc-warning">仅行情能力；以下为既有历史记录，不是当前研究输出。</p>
          )}
          <dl className="msc-core" aria-label="所选策略核心判断">
            <div>
              <dt>{active ? '方向' : '记录方向'}</dt>
              <dd>{row?.direction ? direction[row.direction] : '—'}</dd>
            </div>
            <div>
              <dt>{active ? '目标仓位' : '记录目标仓位'}</dt>
              <dd>{ratio(row?.target_weight ?? null)}</dd>
              {row && <small className="msc-caption">现金 {ratio(row.cash_weight)}</small>}
            </div>
            {row?.metrics.slice(0, 2).map((item) => (
              <div key={item.key}>
                <dt>{item.label}</dt>
                <dd>{metric(item)}</dd>
              </div>
            ))}
          </dl>
          <p className="msc-explanation">
            {row?.status === 'insufficient'
              ? '输入历史不足，不填中性或零仓位。'
              : row
                ? '按所选发布的冻结规则形成判断，完整计算说明在下方原地展开。'
                : '发布与调度设置不等于已经形成判断。'}
          </p>
          <dl className="msc-times">
            <div>
              <dt>判断交易日</dt>
              <dd>{row?.decision_date ?? '—'}</dd>
            </div>
            <div>
              <dt>输入截止</dt>
              <dd>{row ? stamp(row.inputs.cutoff) : '—'}</dd>
            </div>
            <div>
              <dt>实际生成</dt>
              <dd>{row ? stamp(row.generated_at) : '—'}</dd>
            </div>
            <div>
              <dt>记录有效至</dt>
              <dd>{row ? stamp(row.valid_until) : '—'}</dd>
            </div>
          </dl>
          <p className="msc-caption">
            时间为北京时间。调度：
            {runtime!.instance.desired_state === 'running'
              ? '希望运行'
              : runtime!.instance.desired_state === 'paused'
                ? '已暂停'
                : runtime!.instance.desired_state === 'stopped'
                  ? '已停止'
                  : '未启用'}
            ；
            {!summary.isFetching && runtime!.worker_status === 'online' && heartbeatFresh
              ? '本次后台心跳已核对'
              : '后台状态待核对'}
            。
          </p>
          <p className="msc-caption">
            本次检查 {stamp(data.as_of)}；当时说明：{runtime!.instance.reason || '未提供运行说明'}。
          </p>
          {runtime!.last_run && (
            <p
              className={
                ['failed', 'blocked', 'missed'].includes(runtime!.last_run.status)
                  ? 'msc-warning'
                  : 'msc-caption'
              }
            >
              最近任务：
              {
                {
                  queued: '已排队',
                  running: '正在计算',
                  retry_wait: '等待重试',
                  succeeded: '计算已完成',
                  failed: '计算失败',
                  missed: '错过窗口',
                  blocked: '任务受阻',
                }[runtime!.last_run.status]
              }
              {runtime!.last_run.reason_code ? ` · ${runtime!.last_run.reason_code}` : ''}。
            </p>
          )}
          <Button
            variant="outline"
            onClick={() =>
              onStrategy({
                kind: 'release',
                releaseId: data.release.id,
                scope: state.scope,
                instrumentId: state.instrumentId,
              })
            }
          >
            查看此发布策略
            <ArrowRight size={14} />
          </Button>
          <Button
            variant="link"
            size="small"
            disabled={summary.isFetching}
            onClick={() => void summary.refetch()}
          >
            <RefreshCw size={13} />
            刷新所选观察
          </Button>
        </>
      )}
      <p className="msc-caption">
        策略观察与下方所选实验独立；目标仓位不是账户持仓或成交，不代表收益。
      </p>
    </aside>
  );
}
function Observation({
  row,
  removedRef,
}: {
  row: StrategyObservation;
  removedRef?: RefCallback<HTMLLIElement>;
}) {
  return (
    <li className="msc-observation" ref={removedRef}>
      <div className="msc-record-heading">
        <strong>{row.decision_date}</strong>
        <span className="badge badge-neutral">
          {row.kind === 'initialization' ? '初始化' : '正式观察'}
        </span>
        <span>{row.status === 'insufficient' ? '样本不足' : direction[row.direction!]}</span>
      </div>
      <p>
        记录目标仓位 {ratio(row.target_weight)} · 实际生成 {stamp(row.generated_at)} · 北京时间
      </p>
      <p>
        {row.metrics.map((m) => `${m.label} ${metric(m)}`).join(' · ') ||
          '没有可展示指标，不填零。'}
      </p>
      <RememberedMarketDetails disclosureKey={`strategy.observation:${row.id}`}>
        <summary>
          展开本条观察依据
          <ChevronDown size={13} />
        </summary>
        <p>{row.explanation}</p>
        <dl className="msc-evidence">
          <div>
            <dt>发布 / 策略版本</dt>
            <dd>
              <code>
                {row.release_id} · {row.strategy_version_id}
              </code>
            </dd>
          </div>
          <div>
            <dt>输入截止 / 有效至</dt>
            <dd>
              {stamp(row.inputs.cutoff)} — {stamp(row.valid_until)} · 北京时间
            </dd>
          </div>
          <div>
            <dt>记录时点</dt>
            <dd>{stamp(row.recorded_at)} · 北京时间</dd>
          </div>
          <div>
            <dt>样本 / 调度修订</dt>
            <dd>
              {row.inputs.sample_count} 个交易日 · 修订 {row.instance_revision}
            </dd>
          </div>
          <div>
            <dt>输入 / 计算指纹</dt>
            <dd>
              <code>
                {row.inputs.input_hash} · {row.contract_hash}
              </code>
            </dd>
          </div>
          <div>
            <dt>配置 / 实现指纹</dt>
            <dd>
              <code>
                {row.config_hash} · {row.code_hash}
              </code>
            </dd>
          </div>
          <div>
            <dt>来源快照 / 原始观察</dt>
            <dd>
              <code>
                {row.inputs.snapshot_id} · {row.inputs.source_observation_id}
              </code>
            </dd>
          </div>
          <div>
            <dt>日历 / 证据</dt>
            <dd>
              <code>
                {row.inputs.calendar_id} · {row.inputs.calendar_snapshot_id} ·{' '}
                {row.inputs.calendar_evidence_hash}
              </code>
            </dd>
          </div>
          <div>
            <dt>运行 / 尝试</dt>
            <dd>
              <code>{row.run_id}</code> · 第 {row.attempt} 次
            </dd>
          </div>
        </dl>
        {row.inputs.sources.map((source) => (
          <div key={`${source.source_id}:${source.evidence_hash}`} className="msc-source">
            <strong>{source.source_id}</strong>
            {source.evidence_refs.map((ref, i) => (
              <p key={i}>{ref}</p>
            ))}
            <code>{source.evidence_hash}</code>
          </div>
        ))}
        {row.limitations.map((text, index) => (
          <p className="msc-caption" key={index}>
            {text}
          </p>
        ))}
        <p className="msc-caption">
          此记录保留当时依据；初始化不补发历史正式信号，历史有效期限不代表当前有效。
        </p>
      </RememberedMarketDetails>
    </li>
  );
}
export function MarketStrategyHistory({ fixedSlot }: { fixedSlot: ReactNode }) {
  const state = useStrategy(),
    { selection, history, summary } = state;
  const [expanded, setExpanded] = useMarketDisclosure(
    `strategy.history-expanded:${selection?.kind === 'release' ? selection.releaseId : 'invalid'}:${selection?.kind === 'release' && selection.includeArchived ? '1' : '0'}`,
  );
  const appendControl = useRef<HTMLButtonElement>(null);
  const previewControl = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const removedFocus = useRemovedMarketFocus(previewControl);
  const removedContentFocus = useRemovedMarketFocus(heading);
  const previewId = useId();
  const first = history.data?.pages[0],
    rows = history.data?.pages.flatMap((p) => p.items) ?? [];
  const key = `${state.subject}:${first?.context ?? 'pending'}`;
  const visible = expanded ? rows.length : 3;
  const newer = summary.data?.data.runtime.latest_observation;
  const changed =
    history.isError &&
    history.error instanceof MarketStrategyApiError &&
    history.error.status === 409;
  const withdrawn = [summary.error, history.error].some(
    (error) =>
      error instanceof MarketStrategyApiError &&
      (error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE'),
  );
  const readableHistory =
    !state.selectionInvalid &&
    selection?.kind === 'release' &&
    state.historyAllowed &&
    state.readingReady &&
    !withdrawn &&
    (first !== undefined || (!summary.isError && !history.isError));
  const append = useMarketAppendReading({
    control: appendControl,
    context: first?.context ?? '',
    enabled: state.historyEnabled && !changed,
    pageCount: history.data?.pages.length ?? 0,
    fetching: history.isFetching,
    nextError: history.isFetchNextPageError,
    next: !!history.hasNextPage,
    error: history.isError,
    fetchingNow: () => history.isFetching,
  });
  const preview = useMarketAppendReading({
    control: previewControl,
    context: key,
    enabled: state.historyEnabled,
    pageCount: Math.min(visible, rows.length),
    fetching: false,
    nextError: false,
    next: rows.length > visible,
    error: false,
    fetchingNow: () => false,
  });
  if (selection?.kind === 'fixed' && !state.selectionInvalid) return fixedSlot;
  return (
    <section
      id="real-observations"
      className="panel detail-section real-detail msc-history"
      aria-label="所选策略观察记录"
      data-market-strategy-history={readableHistory ? 'registered' : undefined}
      data-market-layout-pending={
        readableHistory && (summary.isFetching || history.isFetching) ? '' : undefined
      }
    >
      <div className="section-heading">
        <div>
          <h2 ref={heading} tabIndex={-1} data-market-strategy-reading-start="">
            所选策略观察记录
          </h2>
          <p className="msc-caption">固定同一发布和读取上下文；历史不自动成为当前信号。</p>
        </div>
        <Button
          variant="ghost"
          size="small"
          disabled={!state.historyEnabled || history.isFetching}
          onClick={() => {
            append.cancel();
            preview.cancel();
            state.refreshHistory();
          }}
        >
          <RefreshCw size={13} />
          刷新所选历史
        </Button>
      </div>
      {state.selectionInvalid || !selection ? (
        <Notice>请先核对或显式选择策略。</Notice>
      ) : !state.historyAllowed ? (
        <Button variant="outline" onClick={state.readHistory}>
          读取所选版本只读历史
        </Button>
      ) : summary.isError && !history.data ? (
        <Notice error retry={state.reload}>
          {message(summary.error)}
        </Notice>
      ) : history.isError && !first ? (
        <Notice error retry={state.refreshHistory}>
          {message(history.error)}
        </Notice>
      ) : !first ? (
        <Notice>正在读取此发布的观察历史…</Notice>
      ) : (
        <div ref={removedContentFocus}>
          <p className="msc-caption">
            固定读取截至 {stamp(first.as_of)} · 北京时间 · 已显示 {Math.min(visible, rows.length)} /{' '}
            {first.total_count} 条
          </p>
          {newer && strategyMicros(newer.recorded_at)! > strategyMicros(first.as_of)! && (
            <p role="status" className="msc-warning">
              已有新的观察，刷新历史可载入；当前展开内容保持不变。
            </p>
          )}
          {!rows.length && <Notice>此发布没有观察记录；无记录不等于中性或零仓位。</Notice>}
          <ul className="msc-records" id={previewId}>
            {rows.slice(0, visible).map((row, index) => (
              <Observation
                key={`${first.context}:${row.id}`}
                row={row}
                removedRef={index >= 3 ? removedFocus : undefined}
              />
            ))}
          </ul>
          {rows.length > 3 && (
            <Button
              ref={previewControl}
              variant="link"
              data-market-strategy-append="preview"
              aria-controls={previewId}
              aria-expanded={expanded}
              onClick={() => {
                if (expanded) {
                  preview.cancel();
                  setExpanded(false);
                } else preview.append(() => setExpanded(true));
              }}
            >
              {expanded ? '收起已读取的其余观察' : `展开已读取的其余 ${rows.length - 3} 条`}
            </Button>
          )}
          {changed && (
            <div className="msc-notice" role="alert">
              <p>历史上下文已变化；仅保留此前固定时点的已读前缀，不继续拼接。</p>
              <Button variant="link" onClick={state.refreshHistory}>
                重新读取本版本历史
              </Button>
            </div>
          )}
          {history.isFetchNextPageError && !changed && (
            <Notice error retry={() => void history.fetchNextPage()}>
              {message(history.error)} 原固定历史未替换。
            </Notice>
          )}
          {append.show && (
            <Button
              ref={appendControl}
              variant="outline"
              data-market-strategy-append="history"
              aria-disabled={
                history.isFetching || append.completed || changed || !state.historyEnabled
              }
              tabIndex={append.completed ? -1 : undefined}
              onClick={() =>
                append.append(() => {
                  setExpanded(true);
                  return history.fetchNextPage();
                })
              }
            >
              {history.isFetchingNextPage
                ? '正在读取更多所选观察'
                : append.completed
                  ? '已读完本批所选观察'
                  : changed
                    ? '本批观察不可继续'
                    : history.isFetchNextPageError
                      ? '重试本批所选观察下一页'
                      : '再加载 20 条所选观察'}
              <ChevronDown size={14} />
            </Button>
          )}
          <RememberedMarketDetails
            disclosureKey={`strategy.history-context:${first.release_id}:${first.include_archived ? '1' : '0'}`}
            className="msc-context"
          >
            <summary>查看本次观察上下文</summary>
            <code>{first.context}</code>
            <p>所选发布、配置、实现与数据范围固定；不与行情固定 MA 记录或账户报告混合。</p>
          </RememberedMarketDetails>
        </div>
      )}
    </section>
  );
}
