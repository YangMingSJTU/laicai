import { Component, lazy, Suspense, useMemo, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { Button } from '../components/ui/button';
import type { AlertScope } from './alerts-api';
import type { IncidentFilter } from './incident-api';
import './incident-history.css';
// Keep existing styles resident; only history JavaScript is deferred in this slice.
import './incident-timeline.css';

class HistoryModuleUnavailable extends Error {}

const HistoryContent = lazy(() =>
  import('./IncidentHistoryContent')
    .then((module) => ({ default: module.IncidentHistoryContent }))
    .catch(() => {
      // Do not expose asset URLs or promise a retry the browser may cache away.
      throw new HistoryModuleUnavailable();
    }),
);

class HistoryBoundary extends Component<
  { children: ReactNode },
  { failure: 'module' | 'render' | null }
> {
  state: { failure: 'module' | 'render' | null } = { failure: null };

  static getDerivedStateFromError(error: unknown) {
    return { failure: error instanceof HistoryModuleUnavailable ? 'module' : 'render' };
  }

  render() {
    if (this.state.failure === 'module') {
      return (
        <div className="incident-load-state incident-load-error" role="alert">
          <p>异常历史组件未能载入，当前提醒和行情仍可使用。</p>
          <p>刷新会重新载入当前页面，请先保存其他编辑。</p>
          <Button size="small" variant="outline" onClick={() => window.location.reload()}>
            刷新页面重新载入
          </Button>
        </div>
      );
    }
    if (this.state.failure === 'render') {
      return (
        <div className="incident-load-state incident-load-error" role="alert">
          <p>异常历史暂时无法显示，当前提醒和行情仍可使用。</p>
          <Button size="small" variant="outline" onClick={() => this.setState({ failure: null })}>
            重试显示异常历史
          </Button>
        </div>
      );
    }
    return this.props.children;
  }
}

function ScopedHistory({ scope }: { scope: AlertScope }) {
  const [expanded, setExpanded] = useState(false);
  const [status, setStatus] = useState<IncidentFilter>('unacknowledged');
  // Keep unknown ACK request identities through collapse, filters and render retry.
  const requestIds = useMemo(() => new Map<string, string>(), []);
  return (
    <section className="incident-history" aria-label="异常记录与知悉">
      <Button
        variant="ghost"
        size="small"
        className="incident-toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        <span>异常记录与知悉</span>
        <ChevronDown size={14} aria-hidden="true" />
      </Button>
      {expanded && (
        <HistoryBoundary>
          <Suspense
            fallback={
              <p className="incident-load-state" role="status">
                正在加载异常历史组件，当前提醒和行情仍可使用。
              </p>
            }
          >
            <HistoryContent
              scope={scope}
              status={status}
              onStatusChange={setStatus}
              requestIds={requestIds}
            />
          </Suspense>
        </HistoryBoundary>
      )}
    </section>
  );
}

export function IncidentHistory({ scope }: { scope: AlertScope }) {
  return <ScopedHistory key={scope} scope={scope} />;
}
