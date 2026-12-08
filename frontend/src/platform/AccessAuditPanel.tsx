import { Component, lazy, Suspense, useId, useState, type ReactNode } from 'react';
import { ChevronDown, ShieldCheck } from 'lucide-react';
import { Button } from '../components/ui/button';
import './access-audit-panel.css';

const History = lazy(() =>
  import('./AccessAuditHistory').then((module) => ({ default: module.AccessAuditHistory })),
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
          <p>访问记录组件暂时无法载入，其他功能仍可使用。</p>
          <p>刷新会重新载入页面，请先保存其他编辑。</p>
          <Button size="small" variant="outline" onClick={() => window.location.reload()}>
            刷新页面重新载入
          </Button>
        </div>
      );
    return this.props.children;
  }
}
export function AccessAuditPanel() {
  const [open, setOpen] = useState(false),
    id = useId();
  return (
    <section className="access-audit-panel" aria-label="访问记录入口">
      <Button
        className="access-audit-panel-toggle"
        variant="ghost"
        size="small"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
      >
        <ShieldCheck size={16} aria-hidden="true" />
        <span>访问记录</span>
        <ChevronDown
          size={15}
          aria-hidden="true"
          style={{ transform: open ? 'rotate(180deg)' : undefined }}
        />
      </Button>
      {open && (
        <div id={id}>
          <HistoryBoundary>
            <Suspense fallback={<p role="status">正在载入访问记录组件…</p>}>
              <History explicitOpen />
            </Suspense>
          </HistoryBoundary>
        </div>
      )}
    </section>
  );
}
