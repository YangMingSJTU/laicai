import { useQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { strategyError, type Release } from './api';
import { backtestTime as stamp } from './backtest-format';
import { getObservationRuntime, observationRuntimeKey } from './observation-api';
import { ReadonlyObservationRecords } from './StrategyObservationPanel';
import { ReadonlyFields, WorkspaceNotice } from './WorkspaceParts';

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
    ? '未形成目标'
    : new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 }).format(
        Number(value),
      );

export function ReleaseObservationView({ release }: { release: Release }) {
  return (
    <ExactReleaseObservation
      key={`${release.id}:${release.strategy_version_id}:${release.config.instrument_ids[0]}:${release.config_hash}:${release.code_hash}`}
      release={release}
    />
  );
}

function ExactReleaseObservation({ release }: { release: Release }) {
  const runtime = useQuery({
    queryKey: observationRuntimeKey(release),
    queryFn: ({ signal }) => getObservationRuntime(release, signal),
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchOnMount: 'always',
    retry: false,
  });
  const current = !runtime.isError && !runtime.isFetching ? runtime.data : undefined;
  const instance = current?.instance;
  const latest = current?.latest_observation;
  return (
    <>
      {release.config.instrument_ids[0].startsWith('TEST:') && (
        <p className="so-fixture">合成夹具观察 · 非真实市场结果</p>
      )}
      <div className="so-history-heading">
        <p className="sw-note">只读取本发布版本。调度意图、后台核验和历史观察相互独立。</p>
        <Button
          variant="ghost"
          size="small"
          disabled={runtime.isFetching}
          onClick={() => void runtime.refetch()}
        >
          <RefreshCw size={13} className={runtime.isFetching ? 'spin' : undefined} />
          刷新运行核验
        </Button>
      </div>
      <div className="so-runtime" aria-label="本发布版本运行与观察摘要">
        <div>
          <span>调度意图</span>
          <strong>{instance ? intent[instance.desired_state] : '尚未确认'}</strong>
          <p>保存的意图不是后台在线、已计算或成交。</p>
        </div>
        <div>
          <span>本次核验的调度状态</span>
          <strong>{instance ? actual[instance.actual_state] : '尚未确认'}</strong>
          <p>{current ? worker[current.worker_status] : '等待本版本独立核验。'}</p>
          {current && <p>核验时点（UTC）：{stamp(current.checked_at)}</p>}
        </div>
        <div>
          <span>最近记录的观察</span>
          <strong>
            {latest
              ? latest.status === 'insufficient'
                ? '样本不足'
                : direction[latest.direction!]
              : '尚无可确认记录'}
          </strong>
          {latest ? (
            <>
              <p>
                {latest.decision_date} · {latest.kind === 'formal' ? '正式观察' : '初始化观察'} ·
                目标仓位 {ratio(latest.target_weight)}
              </p>
              <p>生成（UTC）：{stamp(latest.generated_at)}</p>
              <p>原有效至（UTC）：{stamp(latest.valid_until)}</p>
              <small>历史观察不是当前有效信号或交易许可；不随读取延长有效期。</small>
            </>
          ) : (
            <p>无记录不填中性或零仓位。</p>
          )}
        </div>
      </div>
      {runtime.isFetching && (
        <WorkspaceNotice title="正在核对本版本运行状态" pending>
          旧核验不作为这次读取的在线证明；观察历史独立保留。
        </WorkspaceNotice>
      )}
      {runtime.isError && (
        <WorkspaceNotice title="运行状态读取失败" error retry={() => void runtime.refetch()}>
          {strategyError(runtime.error)} 未使用发布状态或旧核验补作当前在线证据。
        </WorkspaceNotice>
      )}
      {current && instance && (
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
                  ? `${runStatus[current.last_run.status]} · ${current.last_run.decision_date} · 尝试 ${current.last_run.attempt}`
                  : '尚无任务证据',
              ],
              ['任务更新时间（UTC）', current.last_run ? stamp(current.last_run.updated_at) : '—'],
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
          <p className="sw-note">每分钟独立核验；以上只表示所列检查时点，不证明持续在线或收益。</p>
        </details>
      )}
      <ReadonlyObservationRecords release={release} latest={latest} />
    </>
  );
}
