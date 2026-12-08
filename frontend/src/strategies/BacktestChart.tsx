import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts/core';
import { LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import type { NavPoint } from './backtest-api';
import { backtestDay } from './backtest-format';
import { WorkspaceNotice } from './WorkspaceParts';

echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer]);
type ChartProps = {
  series: NavPoint[];
  reportId: string;
};

export default function BacktestChart(props: ChartProps) {
  const [attempt, setAttempt] = useState(0);
  // A different immutable report gets a fresh canvas, not the previous failure.
  return (
    <BacktestCanvas
      key={`${props.reportId}:${attempt}`}
      {...props}
      retry={() => setAttempt((previous) => previous + 1)}
    />
  );
}

function BacktestCanvas({ series, reportId, retry }: ChartProps & { retry: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const element = ref.current;
    if (!element || failed) return;
    let chart: ReturnType<typeof echarts.init> | undefined;
    let observer: ResizeObserver | undefined;
    let disposed = false;
    const release = () => {
      if (disposed) return;
      // Fence queued callbacks before cleanup, even when the renderer throws.
      disposed = true;
      try {
        observer?.disconnect();
      } catch {
        // A broken observer must not prevent releasing the canvas.
      }
      try {
        chart?.dispose();
      } catch {
        // Best-effort renderer cleanup must not unmount the report or next chart.
      }
    };
    const fail = () => {
      release();
      setFailed(true);
    };
    const draw = () => {
      if (disposed || !element.clientWidth || !element.clientHeight) return;
      try {
        if (chart) {
          chart.resize();
          return;
        }
        chart = echarts.init(element);
        chart.setOption({
          animation: false,
          grid: { left: 56, right: 20, top: 20, bottom: 35 },
          tooltip: {
            trigger: 'axis',
            valueFormatter: (v: number | null) =>
              v === null ? '估值不完整' : Number(v).toFixed(4),
          },
          xAxis: {
            type: 'category',
            boundaryGap: false,
            data: series.map((p) => backtestDay(p.as_of)),
            axisTick: { show: false },
            axisLine: { lineStyle: { color: '#e1e7f0' } },
            axisLabel: { color: '#708099', fontSize: 10 },
          },
          yAxis: {
            type: 'value',
            scale: true,
            axisLabel: { color: '#708099', fontSize: 10, formatter: (v: number) => v.toFixed(3) },
            splitLine: { lineStyle: { color: '#edf1f6', type: 'dashed' } },
          },
          series: [
            {
              name: '策略净值',
              type: 'line',
              symbol: 'none',
              connectNulls: false,
              data: series.map((p) => (p.strategy.nav === null ? null : Number(p.strategy.nav))),
              lineStyle: { color: '#2e63d9', width: 2 },
              itemStyle: { color: '#2e63d9' },
            },
            {
              name: '独立买入持有基准',
              type: 'line',
              symbol: 'none',
              connectNulls: false,
              data: series.map((p) => (p.benchmark.nav === null ? null : Number(p.benchmark.nav))),
              lineStyle: { color: '#9aabc3', type: 'dashed', width: 1.5 },
              itemStyle: { color: '#9aabc3' },
            },
          ],
        });
      } catch {
        // ResizeObserver callbacks run outside React; handle failures locally.
        fail();
      }
    };
    try {
      observer = new ResizeObserver(draw);
      observer.observe(element);
      draw();
    } catch {
      fail();
    }
    return release;
  }, [series, reportId, failed]);
  if (failed)
    return (
      <WorkspaceNotice title="净值图暂不可绘制" error retry={retry}>
        摘要、明细和导出仍可查看；不会使用样例曲线替代。
      </WorkspaceNotice>
    );
  return (
    <div
      className="bt-chart"
      ref={ref}
      role="img"
      aria-label={`历史回测净值，${series[0] ? backtestDay(series[0].as_of) : '无起点'} 至 ${series.at(-1) ? backtestDay(series.at(-1)!.as_of) : '无终点'}（UTC），策略与独立买入持有基准，报告 ${reportId}`}
    />
  );
}
