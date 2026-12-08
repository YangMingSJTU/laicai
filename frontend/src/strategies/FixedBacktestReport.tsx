import { useId, type ReactNode } from 'react';
import { restorePreviewMode } from '../platform/restore-preview-mode';
import { useQuery } from '@tanstack/react-query';
import { Button } from '../components/ui/button';
import type { Release } from './api';
import { BacktestReportView } from './BacktestReportView';
import { backtestTime } from './backtest-format';
import {
  getTargetedReleaseReport,
  releaseReportTargetError,
  validReleaseReportTarget,
} from './release-report-target-api';
import { exportReleaseReport, releaseReportExportError } from './release-report-export-api';
import {
  releaseReportTargetUrl,
  strategyTargetUrl,
  type ReleaseReportTarget,
} from './strategy-links';
import { WorkspaceNotice } from './WorkspaceParts';
import './release-results-layout.css';

export function FixedBacktestReportSlot({
  release,
  target,
  state,
  chart = false,
  workspace = false,
  canOpenLink = true,
  onClose,
  children,
}: {
  release: Release;
  target: ReleaseReportTarget;
  state: 'pending' | 'ready' | 'unavailable';
  chart?: boolean;
  workspace?: boolean;
  canOpenLink?: boolean;
  onClose?: () => void;
  children: ReactNode;
}) {
  const instrumentId = release.config.instrument_ids[0];
  const scope = instrumentId.startsWith('TEST:') ? 'fixture' : 'real';
  const owner = { kind: 'release', releaseId: release.id, instrumentId, scope } as const;
  const link = !validReleaseReportTarget(target)
    ? null
    : workspace
      ? strategyTargetUrl({ ...owner, report: target })
      : releaseReportTargetUrl(owner, target);
  return (
    <div
      id="release-backtest-report"
      className="rf-selected-report"
      data-release-report-run={target.runId}
      data-release-report-id={target.reportId}
      data-release-report-release={release.id}
      data-release-report-instrument={instrumentId}
      data-release-report-scope={scope}
      data-release-report-state={state}
      data-release-report-chart-required={chart ? 'true' : 'false'}
    >
      <div className="rf-result-toolbar">
        <div>
          <p>
            指定固定报告 · <code>{target.runId}</code>
          </p>
          <p className="rf-caption">
            {workspace
              ? '同页核对原发布与报告；使用报告直链可重新打开这份固定结果。'
              : '按直链独立核对，不要求该任务已在本批目录中。'}
          </p>
          {link && canOpenLink && (
            <a className="rf-report-link" href={link}>
              报告直链
            </a>
          )}
          {!canOpenLink && (
            <p className="rf-caption">
              先保存草稿，或完成并核对当前操作，再打开报告直链；仍可在本页阅读。
            </p>
          )}
        </div>
        <Button variant="ghost" size="small" disabled={!onClose} onClick={onClose}>
          收起固定报告
        </Button>
      </div>
      {children}
    </div>
  );
}
export function FixedBacktestReport({
  release,
  target,
  onClose,
  workspace = false,
  canOpenLink = true,
}: {
  release: Release;
  target: ReleaseReportTarget;
  onClose?: () => void;
  workspace?: boolean;
  canOpenLink?: boolean;
}) {
  const reader = useId();
  const query = useQuery({
    queryKey: [
      'release-results-report',
      release.id,
      release.config_hash,
      release.code_hash,
      target.runId,
      target.reportId,
      reader,
    ],
    queryFn: ({ signal }) => getTargetedReleaseReport(release, target, signal),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
  });
  const state = query.isError
    ? 'unavailable'
    : query.isFetching || !query.data
      ? 'pending'
      : 'ready';
  return (
    <FixedBacktestReportSlot
      release={release}
      target={target}
      state={state}
      onClose={onClose}
      workspace={workspace}
      canOpenLink={canOpenLink}
      chart={state === 'ready' && !!query.data?.report.result.series.length}
    >
      {state === 'unavailable' ? (
        <WorkspaceNotice title="固定报告读取未通过" error retry={() => void query.refetch()}>
          {releaseReportTargetError(query.error)} 不替换成其他任务、报告或版本。
        </WorkspaceNotice>
      ) : state === 'pending' ? (
        <WorkspaceNotice title="正在核对所选固定报告" pending>
          直接读取指定任务与报告；不自动追加目录、不以旧金额和图表作为本次结果。
        </WorkspaceNotice>
      ) : (
        <>
          <p className="rf-caption">
            本报告任务核对：{backtestTime(query.data!.reference.checked_at)} ·
            {workspace ? '使用上方报告直链重新打开。' : '可复制当前地址重新打开。'}
          </p>
          <BacktestReportView
            report={query.data!.report}
            rememberDetails
            requestExport={
              restorePreviewMode
                ? undefined
                : (format, signal) =>
                    exportReleaseReport(
                      release,
                      query.data!.reference,
                      query.data!.report,
                      format,
                      signal,
                    )
            }
            exportErrorMessage={releaseReportExportError}
          />
        </>
      )}
    </FixedBacktestReportSlot>
  );
}
