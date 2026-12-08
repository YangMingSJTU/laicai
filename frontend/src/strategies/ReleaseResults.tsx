import { restorePreviewMode } from '../platform/restore-preview-mode';
import type { Release } from './api';
import { WorkspaceNotice, WorkspaceSection } from './WorkspaceParts';
import { ReleaseObservationView } from './ReleaseObservationView';
import { ReadonlyReleasePredictions } from './PredictionPanel';
import { ReleaseBacktests } from './ReleaseBacktests';
import { ReleaseAccounts } from './ReleaseAccounts';
import './release-results.css';
import './release-results-layout.css';
import type { ReleaseReportTarget } from './strategy-links';

/** No draft selector, command, issuance, or account creation belongs in this view. */
export function ReleaseResults({
  release,
  report,
  onReportChange,
}: {
  release: Release;
  report?: ReleaseReportTarget;
  onReportChange?: (report: ReleaseReportTarget | null) => void;
}) {
  return (
    <div className="release-results">
      <nav className="rf-results-nav" aria-label="本版本结果区块">
        <a href="#release-observations">运行与观察</a>
        <a href="#release-predictions">预测与评价</a>
        <a href="#release-backtests">历史回测</a>
        <a href="#release-accounts">关联账户</a>
        <a href="#release-configuration">冻结配置</a>
      </nav>
      <div id="release-observations" className="rf-results-section">
        <WorkspaceSection
          title="本版本运行与观察"
          description="核对实际运行，而非把配置中的启用意图当作执行证明。"
        >
          {restorePreviewMode ? (
            <WorkspaceNotice title="本次预览暂不读取观察记录">
              固定发布与历史报告仍可阅读；已有观察记录保留，未读取不表示没有记录。
            </WorkspaceNotice>
          ) : (
            <ReleaseObservationView release={release} />
          )}
        </WorkspaceSection>
      </div>
      <div id="release-predictions" className="rf-results-section">
        <WorkspaceSection
          title="本版本预测与评价"
          description="正式预测与历史补算分开；记录、输入时点和评价修订均在本页展开。"
        >
          {restorePreviewMode ? (
            <WorkspaceNotice title="本次预览暂不读取预测记录">
              固定发布与历史报告仍可阅读；已有预测及评价保留，未读取不表示没有记录。
            </WorkspaceNotice>
          ) : (
            <ReadonlyReleasePredictions release={release} />
          )}
        </WorkspaceSection>
      </div>
      <div id="release-backtests" className="rf-results-section">
        <WorkspaceSection
          title="本版本历史回测"
          description="逐份阅读已有固定报告，不把历史研究当作前瞻表现。"
        >
          <ReleaseBacktests release={release} report={report} onReportChange={onReportChange} />
        </WorkspaceSection>
      </div>
      <div id="release-accounts" className="rf-results-section">
        <ReleaseAccounts release={release} />
      </div>
    </div>
  );
}
