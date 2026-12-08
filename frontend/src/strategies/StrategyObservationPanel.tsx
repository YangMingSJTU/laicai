import { useState } from 'react';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { Activity, ChevronDown, FlaskConical, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import {
  StrategyApiError,
  strategyError,
  type Command,
  type CommandResult,
  type Release,
} from './api';
import { backtestTime as stamp } from './backtest-format';
import { ReadonlyFields, WorkspaceNotice, WorkspaceSection } from './WorkspaceParts';
import {
  getObservationRuntime,
  getStrategyObservationPage,
  observationRuntimeKey,
  type ObservationCursor,
  type StrategyObservation,
} from './observation-api';
import './observation.css';

type Perform = (command: Command) => Promise<CommandResult | null>;
const direction = { bullish: '偏多', bearish: '偏空', neutral: '中性' };
const intent = { disabled: '未启用', running: '希望启用', paused: '已暂停', stopped: '已停止' };
const actual = { ...intent, running: '观察调度已就绪', blocked: '前置条件未满足' };
const worker = { online: '后台在线', late: '后台心跳延迟', unknown: '后台状态未知' };
const runStatus = {
  queued: '已登记，等待执行',
  running: '正在计算',
  retry_wait: '等待重试',
  succeeded: '计算完成',
  failed: '计算失败',
  missed: '已错过窗口',
  blocked: '运行被阻断',
};
const ratio = (value: string | null) =>
  value === null
    ? '—'
    : new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 }).format(
        Number(value),
      );
function metricValue(metric: StrategyObservation['metrics'][number]) {
  if (metric.unit === 'ratio') return ratio(metric.value);
  return new Intl.NumberFormat('zh-CN', {
    maximumFractionDigits: metric.unit === 'integer' ? 0 : 4,
  }).format(Number(metric.value));
}
function referenceUrl(value: string) {
  if (
    !/^https?:\/\//i.test(value) ||
    Array.from(value).some(
      (character) => character.charCodeAt(0) <= 32 || character.charCodeAt(0) === 127,
    )
  )
    return null;
  try {
    const url = new URL(value);
    return !url.username && !url.password && (url.protocol === 'https:' || url.protocol === 'http:')
      ? url.href
      : null;
  } catch {
    return null;
  }
}
function ObservationRecord({ row }: { row: StrategyObservation }) {
  return (
    <article className="so-record" aria-label={`观察记录 ${row.decision_date} ${row.id}`}>
      <div className="so-record-heading">
        <div>
          <strong>{row.decision_date}</strong>
          <span className="so-kind">{row.kind === 'formal' ? '正式观察' : '初始化观察'}</span>
        </div>
        <span
          className={`badge ${row.direction === 'bullish' ? 'badge-positive' : row.direction === 'bearish' ? 'badge-green' : 'badge-neutral'}`}
        >
          {row.status === 'insufficient' ? '样本不足' : direction[row.direction!]}
        </span>
      </div>
      <p className="so-explanation">
        {row.status === 'insufficient'
          ? '输入历史不足，暂不形成方向或目标仓位。'
          : row.metrics.length
            ? `${row.metrics.map((item) => `${item.label} ${metricValue(item)}`).join('；')}。`
            : '按此发布版本的固定规则形成判断；完整计算说明与来源可在下方展开。'}
      </p>
      <dl className="so-metrics">
        <div>
          <dt>目标仓位</dt>
          <dd>{ratio(row.target_weight)}</dd>
        </div>
        <div>
          <dt>现金比例</dt>
          <dd>{ratio(row.cash_weight)}</dd>
        </div>
        {row.metrics.map((item) => (
          <div key={item.key}>
            <dt>{item.label}</dt>
            <dd>{metricValue(item)}</dd>
          </div>
        ))}
      </dl>
      <details className="so-details">
        <summary>展开本条依据与来源</summary>
        <h4 className="so-calculation-heading">完整计算说明</h4>
        <p className="so-explanation">{row.explanation}</p>
        <div className="so-sources">
          <h4 className="so-calculation-heading">行情来源与审核引用</h4>
          {row.inputs.sources.map((source) => (
            <div key={`${source.source_id}:${source.evidence_hash}`} className="so-source">
              <strong>{source.source_id}</strong>
              <ul>
                {source.evidence_refs.map((reference, index) => {
                  const url = referenceUrl(reference);
                  return (
                    <li key={index}>
                      {url ? (
                        <a href={url} target="_blank" rel="noopener noreferrer">
                          {reference}
                        </a>
                      ) : (
                        <span>{reference}</span>
                      )}
                    </li>
                  );
                })}
              </ul>
              <small>
                来源证据哈希 <code>{source.evidence_hash}</code>
              </small>
            </div>
          ))}
        </div>
        {row.kind === 'initialization' && (
          <p className="so-boundary-note">
            初始化只建立当前基线，不补发过去的正式观察，不作为当时已发出的判断。
          </p>
        )}
        <ReadonlyFields
          fields={[
            ['信息截点（UTC）', stamp(row.inputs.cutoff)],
            ['生成 / 记录（UTC）', `${stamp(row.generated_at)} / ${stamp(row.recorded_at)}`],
            ['记录有效至（UTC）', stamp(row.valid_until)],
            ['输入样本数', row.inputs.sample_count],
            ['来源快照', <code>{row.inputs.snapshot_id}</code>],
            ['原始行情观察', <code>{row.inputs.source_observation_id}</code>],
            ['输入哈希', <code>{row.inputs.input_hash}</code>],
            ['交易日历', <code>{row.inputs.calendar_id}</code>],
            [
              '日历快照 / 证据',
              <code>
                {row.inputs.calendar_snapshot_id} / {row.inputs.calendar_evidence_hash}
              </code>,
            ],
            [
              '发布 / 策略版本',
              <code>
                {row.release_id} / {row.strategy_version_id}
              </code>,
            ],
            [
              '配置 / 实现哈希',
              <code>
                {row.config_hash} / {row.code_hash}
              </code>,
            ],
            ['计算契约', <code>{row.contract_hash}</code>],
            [
              '运行证据',
              <code>
                {row.run_id} · 尝试 {row.attempt} · 调度修订 {row.instance_revision}
              </code>,
            ],
          ]}
        />
        {row.reason_code && (
          <p className="sw-note">
            原因：<code>{row.reason_code}</code>
          </p>
        )}
        {row.limitations.length > 0 && (
          <ul className="so-limitations">
            {row.limitations.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        )}
      </details>
    </article>
  );
}
function ObservationRecords({
  release,
  latest,
  readonly = false,
}: {
  release: Release;
  latest?: StrategyObservation | null;
  readonly?: boolean;
}) {
  const [reader] = useState(() => crypto.randomUUID());
  const [refresh, setRefresh] = useState(0);
  const [visible, setVisible] = useState(3);
  const query = useInfiniteQuery({
    queryKey: [
      readonly ? 'release-focus-observation' : 'strategy-observation',
      'records',
      release.id,
      release.strategy_version_id,
      release.config.instrument_ids[0],
      release.config.algorithm_id,
      release.config.instrument_ids[0].startsWith('TEST:') ? 'fixture' : 'real',
      release.config_hash,
      release.code_hash,
      ...(readonly ? [reader] : []),
      refresh,
    ],
    initialPageParam: null as ObservationCursor | null,
    queryFn: ({ pageParam, signal }) =>
      getStrategyObservationPage(release, pageParam ?? undefined, signal),
    getNextPageParam: (page) =>
      page.next_cursor
        ? { context: page.context, cursor: page.next_cursor, asOf: page.as_of }
        : undefined,
    staleTime: Infinity,
    gcTime: readonly ? 0 : undefined,
    retry: false,
  });
  const withdrawn =
    readonly &&
    query.isError &&
    query.error instanceof StrategyApiError &&
    ([403, 404].includes(query.error.status) || query.error.code === 'INVALID_RESPONSE');
  const first = withdrawn ? undefined : query.data?.pages[0];
  const rows = Array.from(
    new Map(
      (query.data?.pages.flatMap((page) => page.items) ?? []).map((row) => [row.id, row]),
    ).values(),
  );
  const changed =
    first &&
    latest &&
    !rows.some((row) => row.id === latest.id) &&
    (!first.items[0] || Date.parse(latest.recorded_at) >= Date.parse(first.items[0].recorded_at));
  return (
    <div className="so-history">
      <div className="so-history-heading">
        <div>
          <h3>本版本观察记录</h3>
          <p className="sw-note">
            {first
              ? `固定快照 ${stamp(first.as_of)} · 按记录时间倒序`
              : '独立读取，不随后台状态自动翻页或替换。'}
          </p>
        </div>
        <Button
          variant="ghost"
          size="small"
          disabled={query.isFetching}
          onClick={() => {
            setVisible(3);
            setRefresh((value) => value + 1);
          }}
        >
          <RefreshCw size={13} />
          刷新观察记录
        </Button>
      </div>
      {changed && (
        <p className="so-new-record" role="status">
          后台已有新观察。点击“刷新观察记录”载入，当前展开内容保持不变。
        </p>
      )}
      {query.isPending ? (
        <WorkspaceNotice title="正在读取本版本观察" pending>
          只读取当前发布版本的记录，不触发计算或补跑。
        </WorkspaceNotice>
      ) : query.isError && !first ? (
        <WorkspaceNotice title="观察记录读取失败" error retry={() => void query.refetch()}>
          {strategyError(query.error)}
        </WorkspaceNotice>
      ) : (
        first && (
          <>
            {!rows.length && (
              <WorkspaceNotice title="尚无本版本观察">
                发布不会生成观察。启用后仍需完成来源、日历与任务登记；无记录不等于中性或零仓位。
              </WorkspaceNotice>
            )}
            <div className="so-records">
              {rows.slice(0, visible).map((row) => (
                <ObservationRecord key={`${first.context}:${row.id}`} row={row} />
              ))}
            </div>
            {rows.length > visible && (
              <Button variant="link" size="small" onClick={() => setVisible(rows.length)}>
                <ChevronDown size={14} />
                展开已读取的其余 {rows.length - visible} 条
              </Button>
            )}
            {query.isFetchNextPageError && (
              <WorkspaceNotice
                title="更多观察读取失败"
                error
                retry={() => void query.fetchNextPage()}
              >
                {strategyError(query.error)} 已显示的记录仍属于原快照。
              </WorkspaceNotice>
            )}
            {query.hasNextPage && (
              <Button
                variant="link"
                size="small"
                disabled={query.isFetchingNextPage}
                onClick={() => {
                  setVisible((value) => value + 20);
                  void query.fetchNextPage();
                }}
              >
                <ChevronDown size={14} />
                再读取 20 条观察
              </Button>
            )}
            <details className="so-details">
              <summary>查看观察快照上下文</summary>
              <code>{first.context}</code>
              <p className="sw-note">
                品种、发布版本、数据模式与实现哈希固定。分页沿用此快照；刷新会整组替换，不混入后来的记录。
              </p>
            </details>
          </>
        )
      )}
    </div>
  );
}
/** A true mount starts a new fixed first page; no workspace selector or write owner. */
export function ReadonlyObservationRecords({
  release,
  latest,
}: {
  release: Release;
  latest?: StrategyObservation | null;
}) {
  return <ObservationRecords release={release} latest={latest} readonly />;
}
function ReleaseObservation({
  release,
  pending,
  perform,
}: {
  release: Release;
  pending: boolean;
  perform: Perform;
}) {
  const client = useQueryClient();
  const runtime = useQuery({
    queryKey: observationRuntimeKey(release),
    queryFn: ({ signal }) => getObservationRuntime(release, signal),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: false,
  });
  const [confirm, setConfirm] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const current = !runtime.isError ? runtime.data : undefined;
  // A failed poll invalidates online evidence, not the last acknowledged intent revision.
  const instance = runtime.data?.instance ?? release.instance;
  const latest = current?.latest_observation;
  const setState = async (desired: 'running' | 'paused' | 'stopped') => {
    if (pending) return;
    setError(null);
    try {
      const result = await perform({
        kind: 'instance',
        id: release.id,
        revision: instance.revision,
        desired,
      });
      if (result) {
        setConfirm(false);
        setAccepted(false);
        await client.invalidateQueries({ queryKey: observationRuntimeKey(release) });
      }
    } catch (caught) {
      setError(caught);
    }
  };
  return (
    <>
      {release.config.instrument_ids[0].startsWith('TEST:') && (
        <div className="so-fixture">
          <FlaskConical size={17} />
          <span>
            <strong>合成夹具观察 · 非真实市场结果</strong>只验证研究链路，与真实行情和正式业绩隔离。
          </span>
        </div>
      )}
      <div className="so-runtime" aria-label="策略运行摘要">
        <div>
          <span>你的调度设置</span>
          <strong>{intent[instance.desired_state]}</strong>
          <p>只代表保存的意图，不代表已开始运行。</p>
        </div>
        <div>
          <span>
            <Activity size={13} />
            服务实际状态
          </span>
          <strong>{current ? actual[instance.actual_state] : '尚未确认'}</strong>
          <p>
            {current
              ? instance.reason || worker[current.worker_status]
              : '等待本版本独立运行证据，不使用发布状态推断。'}
          </p>
        </div>
        <div>
          <span>最近一次观察</span>
          <strong>
            {latest
              ? latest.status === 'insufficient'
                ? '样本不足'
                : direction[latest.direction!]
              : '尚无可确认记录'}
          </strong>
          <p>
            {latest
              ? `${latest.decision_date} · ${latest.kind === 'formal' ? '正式观察' : '初始化观察'} · 目标仓位 ${ratio(latest.target_weight)}`
              : '不填中性、不填零仓位。'}
          </p>
          {latest &&
            current &&
            Date.parse(latest.valid_until) <= Date.parse(current.checked_at) && (
              <small>历史记录已过有效期，非当前有效信号</small>
            )}
        </div>
      </div>
      {runtime.isError && (
        <WorkspaceNotice title="运行状态读取失败" error retry={() => void runtime.refetch()}>
          {strategyError(runtime.error)} 上次状态不作为当前在线证据；草稿与观察快照仍保留。
        </WorkspaceNotice>
      )}
      {runtime.isPending && (
        <p className="sw-note" role="status">
          正在核对本版本运行状态…
        </p>
      )}
      <div className="sw-action-row so-controls">
        {instance.desired_state !== 'running' ? (
          <Button
            variant="outline"
            disabled={pending || runtime.isPending}
            onClick={() => {
              setConfirm(true);
              setAccepted(false);
            }}
          >
            启用观察调度
          </Button>
        ) : (
          <Button variant="outline" disabled={pending} onClick={() => void setState('paused')}>
            暂停观察
          </Button>
        )}
        {instance.desired_state !== 'disabled' && instance.desired_state !== 'stopped' && (
          <Button variant="ghost" disabled={pending} onClick={() => void setState('stopped')}>
            停止观察
          </Button>
        )}
        <small>不创建账户，不提交交易订单。</small>
      </div>
      {confirm && (
        <div className="sw-confirm">
          <h3>确认启用此版本的观察意图</h3>
          <p>
            只有来源、日历和专用后台任务就绪，才会产生观察；初始化不补发历史正式信号。此操作不创建账户，也不提交交易订单。
          </p>
          <label>
            <input
              type="checkbox"
              checked={accepted}
              onChange={(event) => setAccepted(event.target.checked)}
              disabled={pending}
            />
            我理解启用意图不等于已开始采集或交易。
          </label>
          <div className="sw-action-row">
            <Button disabled={!accepted || pending} onClick={() => void setState('running')}>
              确认启用观察
            </Button>
            <Button variant="ghost" disabled={pending} onClick={() => setConfirm(false)}>
              取消
            </Button>
          </div>
        </div>
      )}
      {error !== null && (
        <WorkspaceNotice title="调度设置未更新" error>
          {strategyError(error)}
        </WorkspaceNotice>
      )}
      {current && (
        <details className="so-details">
          <summary>展开运行时点与证据</summary>
          <ReadonlyFields
            fields={[
              ['后台状态', worker[current.worker_status]],
              ['本版本任务登记', current.registered ? '已核对登记' : '尚未核对登记'],
              ['检查时点（UTC）', stamp(current.checked_at)],
              [
                '后台最近扫描（UTC）',
                current.worker_last_scan ? stamp(current.worker_last_scan) : '—',
              ],
              [
                '最近任务',
                current.last_run
                  ? `${runStatus[current.last_run.status]} · ${current.last_run.decision_date} · ${current.last_run.kind === 'formal' ? '正式' : '初始化'}`
                  : '尚无任务证据',
              ],
              [
                '下个观察窗口（UTC）',
                current.next_window
                  ? `${current.next_window.decision_date} · ${stamp(current.next_window.window_start)} → ${stamp(current.next_window.window_end)}`
                  : '尚不可确定',
              ],
              ['下次重试（UTC）', current.next_retry_at ? stamp(current.next_retry_at) : '—'],
              ['状态修订', `${instance.revision} · ${stamp(instance.updated_at)}`],
              ['运行原因', instance.reason_code ?? '—'],
              ['任务原因', current.last_run?.reason_code ?? '—'],
            ]}
          />
          <p className="sw-note">
            状态每分钟独立检查。实际就绪不保证本次计算成功，观察结果也不是成交或收益。
          </p>
        </details>
      )}
      <ObservationRecords release={release} latest={latest} />
    </>
  );
}
export function StrategyObservationPanel({
  releases,
  pending,
  perform,
}: {
  releases: Release[];
  pending: boolean;
  perform: Perform;
}) {
  const [selection, setSelection] = useState('');
  const release =
    releases.find((item) => item.id === selection) ??
    releases.find((item) => !item.archived) ??
    releases[0];
  return (
    <WorkspaceSection
      number="05"
      title="运行与策略观察"
      description="把调度意图、真实运行与判断依据放在一起。观察只属于固定发布版本，不随草稿修改。"
    >
      {!release ? (
        <WorkspaceNotice title="尚无可启用版本">
          先发布一个固定版本，再单独决定是否启用观察调度。当前没有关联账户或运行收益可展示。
        </WorkspaceNotice>
      ) : (
        <>
          <label className="sw-field so-release">
            观察版本
            <select
              aria-label="观察版本"
              value={release.id}
              onChange={(event) => setSelection(event.target.value)}
              disabled={pending}
            >
              {releases.map((item) => (
                <option key={item.id} value={item.id}>
                  v{item.version} · {item.config.name}
                  {item.archived ? '（已归档）' : ''}
                </option>
              ))}
            </select>
          </label>
          <ReleaseObservation
            key={`${release.id}:${release.strategy_version_id}:${release.config.instrument_ids[0]}:${release.config_hash}:${release.code_hash}`}
            release={release}
            pending={pending}
            perform={perform}
          />
        </>
      )}
    </WorkspaceSection>
  );
}
