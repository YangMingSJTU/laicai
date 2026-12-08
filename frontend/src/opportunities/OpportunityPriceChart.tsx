import { useEffect, useRef } from 'react';
import { init, use as registerEcharts } from 'echarts/core';
import { LineChart, BarChart } from 'echarts/charts';
import { GridComponent, TooltipComponent } from 'echarts/components';
import { SVGRenderer } from 'echarts/renderers';
import type { OpportunityChart } from './charts-contract';

registerEcharts([LineChart, BarChart, GridComponent, TooltipComponent, SVGRenderer]);

/** Presentation only: complete-window means are admitted before this lazy module loads. */
export default function OpportunityPriceChart({
  chart,
  range,
  showMa20,
  showAmount,
}: {
  chart: OpportunityChart;
  range: 20 | 60;
  showMa20: boolean;
  showAmount: boolean;
}) {
  const node = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = node.current!;
    const instance = init(element, undefined, { renderer: 'svg' });
    const rows = chart.bars.slice(-range);
    const draw = () => {
      const style = getComputedStyle(element);
      const color = (key: string) => style.getPropertyValue(key).trim();
      instance.setOption(
        {
          animation: false,
          textStyle: { color: color('--muted'), fontFamily: 'inherit' },
          grid: showAmount
            ? [
                { top: 24, left: 62, right: 16, height: '55%' },
                { top: '76%', left: 62, right: 16, bottom: 30 },
              ]
            : { top: 24, left: 62, right: 16, bottom: 34 },
          tooltip: {
            trigger: 'axis',
            confine: true,
            backgroundColor: color('--public-surface'),
            borderColor: color('--border'),
            textStyle: { color: color('--foreground') },
            formatter: (parameters: unknown) => {
              const point = Array.isArray(parameters)
                ? (parameters[0] as { dataIndex?: number })
                : undefined;
              const row = typeof point?.dataIndex === 'number' ? rows[point.dataIndex] : undefined;
              if (!row) return '';
              return `${row.trading_date}<br/>收盘：${row.close} 元${showMa20 && row.ma20 !== null ? `<br/>MA20：${row.ma20} 元` : ''}${showAmount ? `<br/>成交额：${row.amount} 元` : ''}`;
            },
          },
          xAxis: [
            {
              type: 'category',
              boundaryGap: false,
              data: rows.map((row) => row.trading_date),
              axisLabel: {
                formatter: (value: string) => value.slice(5),
                hideOverlap: true,
                color: color('--muted'),
              },
              axisLine: { lineStyle: { color: color('--border') } },
              axisTick: { show: false },
            },
            ...(showAmount
              ? [
                  {
                    type: 'category',
                    gridIndex: 1,
                    data: rows.map((row) => row.trading_date),
                    axisLabel: { show: false, color: color('--muted') },
                    axisTick: { show: false },
                    axisLine: { lineStyle: { color: color('--border') } },
                  },
                ]
              : []),
          ],
          yAxis: [
            {
              type: 'value',
              name: '价格（元）',
              nameTextStyle: { color: color('--muted') },
              scale: true,
              splitNumber: 4,
              axisLabel: { hideOverlap: true, color: color('--muted') },
              splitLine: { lineStyle: { color: color('--border'), type: 'dashed' } },
            },
            ...(showAmount
              ? [
                  {
                    type: 'value',
                    name: '成交额（亿元）',
                    nameTextStyle: { color: color('--muted') },
                    gridIndex: 1,
                    splitNumber: 2,
                    axisLabel: {
                      color: color('--muted'),
                      formatter: (value: number) =>
                        (value / 100000000).toLocaleString('zh-CN', { maximumFractionDigits: 1 }),
                    },
                    splitLine: { show: false },
                  },
                ]
              : []),
          ],
          series: [
            {
              name: '日收盘',
              type: 'line',
              showSymbol: false,
              connectNulls: false,
              data: rows.map((row) => Number(row.close)),
              lineStyle: { width: 2, color: color('--foreground') },
              itemStyle: { color: color('--foreground') },
            },
            ...(showMa20
              ? [
                  {
                    name: 'MA20',
                    type: 'line',
                    showSymbol: false,
                    connectNulls: false,
                    data: rows.map((row) => (row.ma20 === null ? null : Number(row.ma20))),
                    lineStyle: { width: 1.6, type: 'dashed', color: color('--primary') },
                    itemStyle: { color: color('--primary') },
                  },
                ]
              : []),
            ...(showAmount
              ? [
                  {
                    name: '成交额',
                    type: 'bar',
                    xAxisIndex: 1,
                    yAxisIndex: 1,
                    data: rows.map((row) => Number(row.amount)),
                    itemStyle: { color: color('--muted') },
                    barMaxWidth: 7,
                  },
                ]
              : []),
          ],
        },
        true,
      );
    };
    draw();
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(element);
    const theme = new MutationObserver(draw);
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => {
      resize.disconnect();
      theme.disconnect();
      instance.dispose();
    };
  }, [chart, range, showMa20, showAmount]);
  return (
    <div
      ref={node}
      className="opp-price-chart"
      data-amount={showAmount}
      role="img"
      aria-label={`${chart.name}最近${range}交易日收盘走势图${showMa20 ? '，含MA20' : ''}${showAmount ? '和成交额' : ''}`}
    />
  );
}
