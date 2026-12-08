import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import {
  apiErrorMessage,
  type CollectionStatus as CollectionState,
  getCollectionStatus,
  getResearchRuns,
  MarketApiError,
} from './api';
import { useMarketQueryIntent } from './market-query-intents';
import './published.css';

const RUN_STATUS = {
  queued: '等待处理',
  running: '执行中',
  retry_wait: '等待重试',
  succeeded: '已完成',
  failed: '失败',
  missed: '已错过窗口',
  blocked: '核验未通过',
};
const BLOCKED_STATUS: Record<string, string> = {
  COLLECTION_DISABLED: '自动观察未启用',
  DATABASE_NOT_CONFIGURED: '数据库待配置',
  CALENDAR_NOT_READY: '品种与日历待就绪',
  CALENDAR_COVERAGE_EXPIRED: '交易日历待更新',
  METADATA_REFRESH_FAILED: '基础信息更新失败',
};
const WORKER_STATUS: Record<CollectionState['worker_status'], string> = {
  online: '后台扫描正常',
  late: '后台扫描暂未更新',
  unknown: '后台扫描待确认',
};
const withdrawn = (error: unknown): error is MarketApiError =>
  error instanceof MarketApiError &&
  ([403, 404].includes(error.status) || error.code === 'INVALID_RESPONSE');
function scanTime(value: string | null) {
  return value ? (
    <time dateTime={value}>
      {new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).format(new Date(value))}
    </time>
  ) : (
    '尚无记录'
  );
}
export function CollectionStatus({ id }: { id: string }) {
  const client = useQueryClient();
  const [expanded, setExpanded] = useMarketQueryIntent('etf.collection-runs');
  const reader = useId();
  const family = useMemo(() => ['service', 'v1', id, 'research-runs'], [id]);
  const queryKey = useMemo(() => [...family, reader], [family, reader]);
  const context = JSON.stringify(queryKey);
  const [retryFor, setRetryFor] = useState('');
  const toggle = useRef<HTMLButtonElement>(null);
  const retainRemovedFocus = useCallback((element: HTMLUListElement | null) => {
    if (!element) return;
    return () => {
      if (element.contains(element.ownerDocument.activeElement) && toggle.current?.isConnected)
        toggle.current.focus({ preventScroll: true });
    };
  }, []);
  const status = useQuery({
    queryKey: ['service', 'v1', 'collection-status'],
    queryFn: ({ signal }) => getCollectionStatus(signal),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: false,
  });
  const runs = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      try {
        return await getResearchRuns(id, signal);
      } catch (error) {
        if (!signal.aborted && withdrawn(error)) {
          for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
            void cached.cancel({ silent: true, revert: false });
            cached.setState({
              data: undefined,
              dataUpdatedAt: 0,
              error,
              status: 'error',
              fetchStatus: 'idle',
            });
          }
        }
        throw error;
      }
    },
    enabled: expanded,
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: false,
  });
  useEffect(
    () => () => {
      // A reader owns only its runs request, never the shared status observer.
      void client.cancelQueries({ queryKey, exact: true }, { revert: true });
    },
    [client, queryKey],
  );
  const runData = withdrawn(runs.error) ? undefined : runs.data;
  return (
    <section
      id="real-collection"
      className="panel detail-section real-detail collection-status"
      aria-label="自动观察运行状态"
    >
      <div className="section-heading">
        <div>
          <h2>自动观察运行状态</h2>
          {status.data ? (
            <p className="real-section-caption collection-summary" aria-live="polite">
              <span>
                {status.data.status === 'configured'
                  ? '来源与日历已就绪'
                  : (BLOCKED_STATUS[status.data.reason_code ?? ''] ?? '自动观察待就绪')}
              </span>
              <span
                data-status={
                  status.isError || status.isFetching ? 'unknown' : status.data.worker_status
                }
              >
                {status.isError
                  ? '状态更新失败，保留上次结果'
                  : status.isFetching
                    ? '正在更新后台扫描状态，暂保留上次结果'
                    : WORKER_STATUS[status.data.worker_status]}
              </span>
            </p>
          ) : (
            <p
              className="real-section-caption"
              aria-live="polite"
              data-market-layout-pending={expanded && status.isPending ? 'true' : undefined}
            >
              {status.isPending ? '正在核对自动观察状态。' : apiErrorMessage(status.error)}
            </p>
          )}
        </div>
        <Button
          ref={toggle}
          variant="link"
          size="small"
          aria-expanded={expanded}
          aria-controls={`collection-status-details-${reader}`}
          data-market-collection-reading-start={expanded ? '' : undefined}
          onClick={() => {
            if (expanded) void client.cancelQueries({ queryKey, exact: true }, { revert: true });
            setExpanded(!expanded);
          }}
        >
          {expanded ? '收起运行信息' : '展开运行信息'}
          <ChevronDown size={14} />
        </Button>
      </div>
      {status.isError && (
        <Button
          variant="link"
          size="small"
          onClick={() => void status.refetch()}
          disabled={status.isFetching}
        >
          <RefreshCw size={14} />
          重试运行状态
        </Button>
      )}
      {expanded && (
        <div id={`collection-status-details-${reader}`}>
          {status.data && (
            <>
              <p className="published-caption">{status.data.message}</p>
              <dl className="published-provenance">
                <div>
                  <dt>来源与日历</dt>
                  <dd>{status.data.status === 'configured' ? '已就绪' : '待就绪'}</dd>
                </div>
                <div>
                  <dt>基础信息更新</dt>
                  <dd>{scanTime(status.data.metadata_as_of)} · 北京时间</dd>
                </div>
                <div>
                  <dt>最近后台扫描</dt>
                  <dd>{scanTime(status.data.worker_last_scan)} · 北京时间</dd>
                </div>
                {status.data.worker_reason && status.data.worker_reason !== 'OK' && (
                  <div>
                    <dt>后台提示</dt>
                    <dd>
                      {BLOCKED_STATUS[status.data.worker_reason] ?? '后台处理遇到问题，等待重试。'}
                    </dd>
                  </div>
                )}
                <div>
                  <dt>执行窗口</dt>
                  <dd>收盘后 30 分钟至 6 小时内</dd>
                </div>
                <div>
                  <dt>调度策略</dt>
                  <dd>后台每分钟检查 · 失败后每 {status.data.retry_minutes} 分钟重试</dd>
                </div>
                <div>
                  <dt>模拟交易</dt>
                  <dd>尚未开放</dd>
                </div>
              </dl>
              <p className="published-caption">
                后台扫描正常表示最近三分钟内收到过扫描记录，采集是否完成以任务结果为准。
                关闭浏览器后后台仍可独立运行；此状态每分钟更新。
              </p>
            </>
          )}
          <h3 className="collection-runs-title">最近任务</h3>
          <p className="published-caption">
            最多显示最近20条任务，每分钟更新；不代表完整运行历史。
          </p>
          {runs.isFetching && runData && (
            <p className="published-caption" role="status">
              正在核对最新任务，暂保留上次记录。
            </p>
          )}
          {runs.isPending && (
            <p className="published-caption" role="status" data-market-layout-pending="true">
              正在读取任务记录。
            </p>
          )}
          {runs.isError && (
            <div role="alert">
              <p className="published-caption">
                {runData
                  ? '任务记录更新失败，保留上次结果；尚未确认当前状态。'
                  : apiErrorMessage(runs.error)}
              </p>
            </div>
          )}
          {(runs.isError || retryFor === context) && (
            <Button
              variant="link"
              size="small"
              onClick={() => {
                if (runs.isFetching) return;
                setRetryFor(context);
                void runs.refetch();
              }}
              aria-disabled={runs.isFetching}
            >
              {runs.isFetching
                ? '正在读取任务记录'
                : runs.isError
                  ? '重试任务记录'
                  : '重新读取任务记录'}
            </Button>
          )}
          {runData && !runData.items.length && !runs.isError && (
            <p className="published-caption">尚无运行记录。</p>
          )}
          {runData && runData.items.length > 0 && (
            <ul key={context} ref={retainRemovedFocus} className="collection-runs">
              {runData.items.map((run) => (
                <li key={run.id}>
                  <div>
                    <strong>{run.decision_date}</strong>
                    <span>
                      {RUN_STATUS[run.status]} · 尝试 {run.attempt} 次
                      {run.data_mode === 'fixture' && ' · 测试夹具'}
                    </span>
                  </div>
                  <code>{run.id}</code>
                  {run.reason_code && <p>原因：{run.reason_code}</p>}
                  {run.observation_id && (
                    <p>
                      观察记录：<code>{run.observation_id}</code>
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
