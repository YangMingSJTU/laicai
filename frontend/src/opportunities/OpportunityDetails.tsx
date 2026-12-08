import { Component, lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react';
import { X } from 'lucide-react';
import type { Opportunity, OpportunityAnalysis } from './contract';
import { findOpportunityChart, type OpportunityCharts } from './charts-contract';
import { StockTags } from '../stock-tags/StockTags';
import { WholePageUpdate } from '../components/WholePageUpdate';
import './opportunity-charts.css';

const PriceChart = lazy(() => import('./OpportunityPriceChart'));
class ChartBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <div role="alert" className="opp-notice">
        走势图组件暂不可用，日线明细仍可展开查看。
        <WholePageUpdate />
      </div>
    ) : (
      this.props.children
    );
  }
}
export type OpportunityDetailSelection = {
  analysis: OpportunityAnalysis;
  item: Opportunity;
  charts?: OpportunityCharts;
  trigger: HTMLButtonElement;
};

export function OpportunityDetails({
  selection,
  latestAnalysisId,
  onClose,
}: {
  selection: OpportunityDetailSelection;
  latestAnalysisId?: string;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [range, setRange] = useState<20 | 60>(60);
  const [showMa20, setShowMa20] = useState(true);
  const [showAmount, setShowAmount] = useState(false);
  const { item, analysis, charts, trigger } = selection;
  const chart = findOpportunityChart(charts, analysis, item);
  useEffect(() => {
    const element = dialog.current!;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    element.showModal();
    return () => {
      element.close();
      document.body.style.overflow = overflow;
      if (trigger.isConnected) trigger.focus({ preventScroll: true });
    };
  }, [trigger]);
  return (
    <dialog
      ref={dialog}
      className="opp-detail-dialog"
      aria-labelledby="opp-detail-title"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <header className="opp-detail-header">
        <div>
          <span className="opp-muted">走势与依据</span>
          <h2 id="opp-detail-title">
            {item.name}
            <small>{item.instrument_id.replace('STOCK:', '')}</small>
          </h2>
        </div>
        <button
          type="button"
          className="opp-detail-close"
          onClick={onClose}
          aria-label="关闭股票详情"
        >
          <X size={21} />
        </button>
      </header>
      <div className="opp-detail-body">
        <StockTags instrumentId={item.instrument_id} name={item.name} />
        {latestAnalysisId !== analysis.id && (
          <p className="opp-notice">
            首页资料已更新或暂不可用；这里仍显示原 {analysis.as_of} 的依据，关闭后查看最新结果。
          </p>
        )}
        <p className="opp-detail-caption">
          已完成日线截至 <time dateTime={analysis.as_of}>{analysis.as_of}</time> · 不复权 · 历史走势
        </p>
        <div className="opp-chart-controls">
          <div role="group" aria-label="走势范围">
            {([20, 60] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={range === value}
                onClick={() => setRange(value)}
              >
                近{value}日
              </button>
            ))}
          </div>
          <label>
            <input
              type="checkbox"
              checked={showMa20}
              onChange={(event) => setShowMa20(event.target.checked)}
            />
            显示 MA20
          </label>
          <label>
            <input
              type="checkbox"
              checked={showAmount}
              onChange={(event) => setShowAmount(event.target.checked)}
            />
            显示成交额
          </label>
        </div>
        {chart ? (
          <ChartBoundary>
            <Suspense
              fallback={
                <div className="opp-chart-loading" role="status">
                  正在加载走势图…
                </div>
              }
            >
              <PriceChart chart={chart} range={range} showMa20={showMa20} showAmount={showAmount} />
            </Suspense>
          </ChartBoundary>
        ) : (
          <p className="opp-notice" role="status">
            这份日线走势尚未读取成功。可关闭详情后重新读取日线；原筛选依据仍可查看。
          </p>
        )}
        <p className="opp-muted">
          实线为日收盘，朱红虚线为
          MA20；均线不足完整窗口的区段留空。盘中价格与当前入手状态请查看首页。
        </p>
        <section className="opp-detail-basis" aria-label="原筛选依据">
          <h3>原筛选依据</h3>
          <dl>
            <div>
              <dt>日线参考收盘</dt>
              <dd>{item.reference_close} 元</dd>
            </div>
            <div>
              <dt>MA20 / MA60</dt>
              <dd>
                {item.metrics.ma20} / {item.metrics.ma60}
              </dd>
            </div>
            <div>
              <dt>20日平均成交额</dt>
              <dd>{item.metrics.average_amount20} 元</dd>
            </div>
            <div>
              <dt>原入手区间</dt>
              <dd>
                {item.entry_low} – {item.entry_high} 元
              </dd>
            </div>
            <div>
              <dt>原失效价</dt>
              <dd>{item.invalidation_below} 元</dd>
            </div>
          </dl>
          <p className="opp-muted">
            这些是原推荐的条件，不是历史买卖点。日线和图表不能延长当前报价或推荐的有效期。
          </p>
        </section>
        {chart && (
          <details className="opp-chart-rows">
            <summary>查看 {range} 日明细与来源</summary>
            <p>
              来源：{charts!.source_id} · 原数据接收截止{' '}
              {new Date(charts!.input_cutoff).toLocaleString('zh-CN', {
                timeZone: 'Asia/Shanghai',
                hour12: false,
              })}
              （上海时间）
            </p>
            <p>均线由完整 61 日输入计算后再裁切；成交额为人民币元，不是成交量。</p>
            <div className="opp-chart-table">
              <table>
                <caption>{item.name} · 不复权日收盘</caption>
                <thead>
                  <tr>
                    <th scope="col">日期</th>
                    <th scope="col">收盘／元</th>
                    <th scope="col">MA20／元</th>
                    <th scope="col">成交额／元</th>
                  </tr>
                </thead>
                <tbody>
                  {chart.bars.slice(-range).map((bar) => (
                    <tr key={bar.trading_date}>
                      <th scope="row">{bar.trading_date}</th>
                      <td>{bar.close}</td>
                      <td>{bar.ma20 ?? '窗口不足'}</td>
                      <td>{bar.amount}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </div>
    </dialog>
  );
}
