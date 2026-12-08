import type { HostJournalRegistration } from './host-journal-export-registration';
import './host-journal-export.css';

/** Passive feedback from this accepted Blob; never grants permission or retries an operation. */
export function HostJournalExportNotice({
  registration,
}: {
  registration: HostJournalRegistration | null;
}) {
  if (registration === null) return null;
  return (
    <p className="sw-note bt-export-registration" role="status">
      服务端已准备本次导出正文；
      {registration.status === 'recorded'
        ? '本机操作登记已确认（原件已核验）。'
        : registration.status === 'disabled'
          ? '本机操作登记未启用。'
          : '本机操作登记尚未确认，导出正文仍可使用。'}
      这不证明文件已保存到磁盘。
      {registration.occurrence_id !== null && <code>{registration.occurrence_id}</code>}
    </p>
  );
}
