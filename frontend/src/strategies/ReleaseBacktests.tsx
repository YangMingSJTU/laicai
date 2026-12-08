import { useId, useState } from 'react';
import { useInfiniteQuery, useQueryClient, type InfiniteData } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { Release } from './api';
import type { BacktestRun } from './backtest-api';
import { backtestDay, backtestTime } from './backtest-format';
import { FixedBacktestReport, FixedBacktestReportSlot as ReportSlot } from './FixedBacktestReport';
import { backtestNumeric } from './backtest-report-format';
import type { ReleaseReportTarget } from './strategy-links';
import {
  admitReleaseDirectoryPage,
  getReleaseBacktests,
  ReleaseDirectoryApiError,
  type ReleaseBacktestsPage,
  type ReleaseDirectoryRequest,
} from './release-directory-api';
import { WorkspaceNotice } from './WorkspaceParts';

const labels: Record<BacktestRun['status'], string> = {
  queued: '排队中',
  running: '计算中',
  retry_wait: '等待重试',
  succeeded: '报告已生成',
  failed: '失败',
  cancelled: '已取消',
};
const withdrawn = (error: unknown) =>
  error instanceof ReleaseDirectoryApiError &&
  (['INVALID_RESPONSE', 'INVALID_OPTIONS', 'CONTEXT_INVALID', 'CONTEXT_CHANGED'].includes(
    error.code,
  ) ||
    [403, 404, 409, 422].includes(error.status));

type Props = {
  release: Release;
  report?: ReleaseReportTarget;
  onReportChange?: (report: ReleaseReportTarget | null) => void;
};

export function ReleaseBacktests(props: Props) {
  const { release } = props;
  return (
    <ExactBacktests
      key={`${release.id}:${release.config_hash}:${release.code_hash}:${release.config.instrument_ids[0]}`}
      {...props}
    />
  );
}
function ExactBacktests({ release, report: selection, onReportChange }: Props) {
  const reader = useId();
  const client = useQueryClient();
  const [epoch, setEpoch] = useState(0);
  const key = [
    'release-results-backtests',
    release.id,
    release.config.instrument_ids[0],
    release.config_hash,
    release.code_hash,
    reader,
    epoch,
  ];
  const query = useInfiniteQuery({
    queryKey: key,
    initialPageParam: undefined as ReleaseDirectoryRequest | undefined,
    queryFn: async ({ signal, pageParam }) => {
      try {
        const page = await getReleaseBacktests(release, pageParam, signal);
        if (signal.aborted) throw new DOMException('Cancelled directory read', 'AbortError');
        const pages = client.getQueryData<InfiniteData<ReleaseBacktestsPage>>(key)?.pages ?? [];
        return admitReleaseDirectoryPage(pageParam ? pages : [], page, pageParam);
      } catch (error) {
        if (!signal.aborted && withdrawn(error)) {
          const cached = client.getQueryCache().find({ queryKey: key, exact: true });
          cached?.setState({ data: undefined, dataUpdatedAt: 0 });
        }
        throw error;
      }
    },
    getNextPageParam: (page) =>
      page.next_cursor ? { context: page.context, cursor: page.next_cursor } : undefined,
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const hard = withdrawn(query.error);
  const pages = hard ? [] : (query.data?.pages ?? []);
  const items = pages.flatMap((page) => page.items);
  const first = pages[0];
  const refresh = () => {
    if (selection) onReportChange?.(null);
    setEpoch((value) => value + 1);
  };
  return (
    <div className="rf-result-directory">
      <div className="rf-result-toolbar">
        <p className="rf-caption">
          只列本发布的已登记任务，不创建或取消回测。任务状态截至各页核对时点；结果不与前瞻账户拼接。
        </p>
        <Button variant="ghost" size="small" disabled={query.isFetching} onClick={refresh}>
          <RefreshCw size={13} />
          重新读取回测目录
        </Button>
      </div>
      {selection &&
        (hard ? (
          <ReportSlot
            release={release}
            target={selection}
            state="unavailable"
            onClose={onReportChange ? () => onReportChange(null) : undefined}
          >
            <WorkspaceNotice title="固定报告已撤下" error>
              回测目录未通过身份或权限核验。请重新读取目录，再明确选择报告。
            </WorkspaceNotice>
          </ReportSlot>
        ) : (
          <FixedBacktestReport
            key={`${selection.runId}:${selection.reportId}`}
            release={release}
            target={selection}
            onClose={onReportChange ? () => onReportChange(null) : undefined}
          />
        ))}
      {query.isPending && (
        <WorkspaceNotice title="正在读取本版本回测目录" pending>
          每次进入读取新的首批20项，不恢复旧游标。
        </WorkspaceNotice>
      )}
      {query.isError && (
        <WorkspaceNotice title={hard ? '回测目录需要重新核对' : '回测目录读取未完成'} error>
          {hard
            ? '目录身份、成员或权限已变化，已撤下旧目录和所选报告。请明确重新读取。'
            : first
              ? '追加未确认；下方已读前缀只代表原核对时点，不作为当前任务状态。可重试原追加。'
              : '尚未确认目录，不能判断本版本没有任务。请重新读取。'}
        </WorkspaceNotice>
      )}
      {first && (
        <>
          <p className="rf-result-count">
            已读取 {items.length} / {first.total_count} 个登记任务 · 首批核对{' '}
            {backtestTime(first.checked_at)}
          </p>
          {!items.length ? (
            <WorkspaceNotice title="此发布尚无登记回测任务">
              这是已核对的空目录，不代表无风险、零收益或允许开始回测。
            </WorkspaceNotice>
          ) : (
            <ul className="rf-run-list">
              {items.map((run) => (
                <li key={run.id}>
                  <div>
                    <strong>
                      {backtestDay(run.start_at)} — {backtestDay(run.end_at)}
                    </strong>
                    <span className="badge badge-neutral">{labels[run.status]}</span>
                  </div>
                  <p>
                    初始资金 {backtestNumeric(run.initial_cash)} {run.currency} ·{' '}
                    {run.data_mode === 'fixture' ? 'TEST 合成历史' : '真实价格历史研究'}
                  </p>
                  <p className="rf-caption">
                    登记 {backtestTime(run.created_at)} · 更新 {backtestTime(run.updated_at)}
                  </p>
                  {run.reason_code && <p className="rf-caption">任务原因：{run.reason_code}</p>}
                  <code>{run.id}</code>
                  {run.report_id ? (
                    <Button
                      variant="outline"
                      size="small"
                      aria-pressed={
                        selection?.runId === run.id && selection.reportId === run.report_id
                      }
                      disabled={!onReportChange}
                      onClick={() => onReportChange?.({ runId: run.id, reportId: run.report_id! })}
                    >
                      {selection?.runId === run.id && selection.reportId === run.report_id
                        ? '正在查看此报告'
                        : '同页查看固定报告'}
                    </Button>
                  ) : (
                    <small className="rf-caption">此任务尚无固定报告，不生成替代结果。</small>
                  )}
                </li>
              ))}
            </ul>
          )}
          {first && (
            <Button
              variant="outline"
              aria-disabled={!query.hasNextPage || query.isFetching}
              onClick={() => {
                if (query.hasNextPage && !query.isFetching)
                  void query.fetchNextPage({ cancelRefetch: false });
              }}
            >
              {!query.hasNextPage
                ? `已读取全部 ${first.total_count} 项回测任务`
                : query.isFetchingNextPage
                  ? '正在读取后20项'
                  : query.isFetchNextPageError
                    ? '重试读取后20项回测任务'
                    : '继续读取20项回测任务'}
            </Button>
          )}
          <details className="rf-result-context">
            <summary>目录核对范围与时点</summary>
            <p>
              本次目录固定全部匹配的登记成员，之后新增任务需重新读取；各页的状态与报告引用按各页核对时点读取。目录不校验整份行情输入或证明运行成功。
            </p>
            <p>当前已读末页核对：{backtestTime(pages.at(-1)!.checked_at)}</p>
          </details>
        </>
      )}
    </div>
  );
}
