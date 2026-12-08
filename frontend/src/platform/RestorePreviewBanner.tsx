import { useEffect, useState, type ReactNode } from 'react';
import { getRestorePreviewStatus, type RestorePreviewStatus } from './restore-preview-api';
import './restore-preview.css';

export function RestorePreviewBoundary({
  enabled,
  children,
}: {
  enabled: boolean;
  children: ReactNode;
}) {
  return enabled ? <RestorePreviewContent>{children}</RestorePreviewContent> : children;
}

function RestorePreviewContent({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<RestorePreviewStatus | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    void getRestorePreviewStatus(controller.signal).then(
      (value) => {
        if (!controller.signal.aborted) setStatus(value);
      },
      () => {
        if (!controller.signal.aborted) setFailed(true);
      },
    );
    return () => controller.abort();
  }, []);
  return (
    <>
      <aside className="restore-preview-banner" aria-label="恢复副本只读预览">
        <div>
          <strong>恢复副本 · 只读预览</strong>
          <p>当前页面读取独立恢复库。本次仅供阅读，未启动自动采集或模拟，也未接管日常服务。</p>
        </div>
        {status ? (
          <details>
            <summary>查看恢复依据</summary>
            <dl>
              <div>
                <dt>归档</dt>
                <dd>{status.backup_id}</dd>
              </div>
              <div>
                <dt>归档完成</dt>
                <dd>{status.archive_completed_at}</dd>
              </div>
              <div>
                <dt>本次预览</dt>
                <dd>{status.preview_id}</dd>
              </div>
              <div>
                <dt>读取范围</dt>
                <dd>行情、固定策略与历史报告。模拟账户和操作功能在本次预览中关闭。</dd>
              </div>
            </dl>
            <p>任务存在、历史数据可读和本页已启动，均不代表恢复后的采集或持续运行成功。</p>
          </details>
        ) : (
          <p role={failed ? 'alert' : 'status'}>
            {failed
              ? '本次恢复身份未能确认，已停止展示业务内容。请使用原票据检查或正常停止预览。'
              : '正在核对本次恢复身份…'}
          </p>
        )}
      </aside>
      {status && children}
    </>
  );
}
