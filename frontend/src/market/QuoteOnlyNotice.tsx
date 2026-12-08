import type { ReactNode } from 'react';

export function QuoteOnlyNotice({ selector }: { selector?: ReactNode } = {}) {
  return (
    <aside className="panel strategy-card quote-only-card" aria-label="仅行情能力">
      <div className="eyebrow">MARKET / 行情覆盖</div>
      <div className="strategy-title">
        <h2>仅行情</h2>
        <span className="badge badge-neutral">能力边界</span>
      </div>
      <p className="strategy-description">策略观察、预测、模拟未开放</p>
      <p className="published-caption">
        本品种仅提供已接入行情，不将价格走势解释为策略信号，也不会生成模拟收益。
      </p>
      {selector}
    </aside>
  );
}
