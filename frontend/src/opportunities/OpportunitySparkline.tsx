import type { OpportunityChart } from './charts-contract';
import './opportunity-charts.css';

export function OpportunitySparkline({
  chart,
  asOf,
  pending,
}: {
  chart?: OpportunityChart;
  asOf: string;
  pending: boolean;
}) {
  if (!chart)
    return (
      <div className="opp-sparkline-empty" role="status">
        {pending ? '正在读取日线走势…' : '日线走势暂不可用'}
        <small>行情与推荐独立显示</small>
      </div>
    );
  const rows = chart.bars.slice(-60);
  const prices = rows.map((bar) => Number(bar.close));
  const low = Math.min(...prices);
  const high = Math.max(...prices);
  const points = prices
    .map(
      (price, index) =>
        `${6 + (index * 288) / (prices.length - 1)},${high === low ? 40 : 72 - ((price - low) * 64) / (high - low)}`,
    )
    .join(' ');
  return (
    <figure className="opp-sparkline">
      <svg
        viewBox="0 0 300 80"
        role="img"
        aria-label={`${chart.name}最近60交易日收盘走势，截至${asOf}`}
        preserveAspectRatio="none"
      >
        <title>{chart.name} · 日收盘价 · 不复权</title>
        <line x1="6" y1="75" x2="294" y2="75" className="opp-sparkline-baseline" />
        <polyline points={points} fill="none" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      </svg>
      <figcaption>
        <span>近60交易日 · 日收盘</span>
        <span>截至 {asOf}</span>
      </figcaption>
    </figure>
  );
}
