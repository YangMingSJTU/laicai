import { Component, lazy, Suspense, useState, type ReactNode } from 'react';
import { ChevronDown, ClipboardList } from 'lucide-react';
import { Button } from '../components/ui/button';
import './operation-audit-panel.css';

const History = lazy(() =>
  import('./OperationAuditHistory').then((module) => ({ default: module.OperationAuditHistory })),
);

class HistoryBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (this.state.failed)
      return (
        <div role="alert">
          <p>操作记录暂时无法载入，其他功能仍可使用。</p>
          <p>刷新会重新载入页面，请先保存其他编辑。</p>
          <Button size="small" variant="outline" onClick={() => window.location.reload()}>
            刷新页面重新载入
          </Button>
        </div>
      );
    return this.props.children;
  }
}

export function OperationAuditPanel() {
  const [open, setOpen] = useState(false);
  return (
    <section className="operation-audit-panel" aria-label="操作记录入口">
      <Button
        className="operation-audit-panel-toggle"
        variant="ghost"
        size="small"
        aria-expanded={open}
        aria-controls="operation-audit-content"
        onClick={() => setOpen(!open)}
      >
        <ClipboardList size={16} aria-hidden="true" />
        <span>操作记录</span>
        <ChevronDown
          size={15}
          aria-hidden="true"
          style={{ transform: open ? 'rotate(180deg)' : undefined }}
        />
      </Button>
      {open && (
        <div id="operation-audit-content">
          <HistoryBoundary>
            <Suspense fallback={<p role="status">正在载入操作记录组件…</p>}>
              <History explicitOpen />
            </Suspense>
          </HistoryBoundary>
        </div>
      )}
    </section>
  );
}
