import { Component, lazy, Suspense, useState, type ReactNode } from 'react';
import { ChevronDown, ShieldCheck } from 'lucide-react';
import { Button } from '../components/ui/button';
import './security-audit.css';

const AuditContent = lazy(() =>
  import('./SecurityAuditHistoryContent')
    .then((module) => ({ default: module.SecurityAuditHistoryContent }))
    .catch(() => {
      throw new Error('SECURITY_AUDIT_MODULE_UNAVAILABLE');
    }),
);

class AuditBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (this.state.failed)
      return (
        <div className="security-audit-notice" role="alert">
          <p>本机安全记录暂时无法载入，其他功能仍可使用。</p>
          <p>刷新会重新载入当前页面，请先保存其他编辑。</p>
          <Button size="small" variant="outline" onClick={() => window.location.reload()}>
            刷新页面重新载入
          </Button>
        </div>
      );
    return this.props.children;
  }
}

export function SecurityAuditHistory() {
  const [expanded, setExpanded] = useState(false);
  return (
    <section className="security-audit" aria-label="本机安全记录">
      <Button
        className="security-audit-toggle"
        variant="ghost"
        size="small"
        aria-expanded={expanded}
        aria-controls="security-audit-content"
        onClick={() => setExpanded(!expanded)}
      >
        <ShieldCheck size={16} aria-hidden="true" />
        <span>本机安全记录</span>
        <ChevronDown
          className={expanded ? 'security-audit-chevron-open' : ''}
          size={15}
          aria-hidden="true"
        />
      </Button>
      {expanded && (
        <div id="security-audit-content">
          <AuditBoundary>
            <Suspense
              fallback={
                <p className="security-audit-notice" role="status">
                  正在载入安全记录组件…
                </p>
              }
            >
              <AuditContent />
            </Suspense>
          </AuditBoundary>
        </div>
      )}
    </section>
  );
}
