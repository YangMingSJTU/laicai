import { Component, Suspense, type PropsWithChildren } from 'react';
import { Button } from './components/ui/button';
import { PageModuleUnavailable } from './deferred-module';
import './deferred-page.css';

type DeferredPageProps = PropsWithChildren<{
  name: string;
  onBack: () => void;
  backLabel?: string;
}>;

class PageBoundary extends Component<DeferredPageProps, { failure: 'module' | 'render' | null }> {
  state: { failure: 'module' | 'render' | null } = { failure: null };

  static getDerivedStateFromError(error: unknown) {
    return { failure: error instanceof PageModuleUnavailable ? 'module' : 'render' };
  }

  render() {
    if (this.state.failure) {
      const { name, onBack, backLabel = '返回行情' } = this.props;
      return (
        <section
          className="panel deferred-page"
          role="alert"
          data-secondary-module-unavailable="true"
        >
          <p className="deferred-page-title">
            {name}
            {this.state.failure === 'module' ? '组件未能载入' : '暂时无法显示'}
            ，其他页面仍可使用。
          </p>
          {this.state.failure === 'render' && (
            <p>已提交请求可能仍在处理中，请先核对结果，不要重复提交。</p>
          )}
          <p>刷新会重新载入当前页面，可能丢失未保存的编辑，请先保存其他编辑。</p>
          <div className="deferred-page-actions">
            <Button variant="outline" onClick={() => window.location.reload()}>
              刷新页面重新载入
            </Button>
            <Button variant="ghost" onClick={onBack}>
              {backLabel}
            </Button>
          </div>
        </section>
      );
    }
    return this.props.children;
  }
}

export function DeferredPage({
  name,
  onBack,
  backLabel = '返回行情',
  children,
}: DeferredPageProps) {
  return (
    <PageBoundary name={name} onBack={onBack} backLabel={backLabel}>
      <Suspense
        fallback={
          <section
            className="panel deferred-page"
            role="status"
            data-secondary-module-pending="true"
          >
            <p className="deferred-page-title">正在加载{name}，其他页面仍可使用。</p>
            <div className="deferred-page-actions">
              <Button variant="ghost" onClick={onBack}>
                {backLabel}
              </Button>
            </div>
          </section>
        }
      >
        {children}
      </Suspense>
    </PageBoundary>
  );
}
