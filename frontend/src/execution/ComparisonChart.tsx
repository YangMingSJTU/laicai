import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts/core';
import { LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import type { ComparisonReport } from './comparison-api';
import { comparisonChartOptions, comparisonGapCount, comparisonTime } from './comparison-chart';

echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer]);

export default function ComparisonChart({ report }: { report: ComparisonReport }) {
  const ref = useRef<HTMLDivElement>(null);
  const [failure, setFailure] = useState<Error | null>(null);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    let chart: ReturnType<typeof echarts.init> | undefined;
    let observer: ResizeObserver | undefined;
    let disposed = false;
    let failed = false;
    const fail = (caught: unknown) => {
      failed = true;
      // Rethrow during render only after this effect registers its cleanup.
      setFailure(caught instanceof Error ? caught : new Error('Chart drawing failed'));
    };
    const draw = () => {
      // Queued ResizeObserver callbacks from a previous report must do nothing.
      if (disposed || failed || !element.clientWidth || !element.clientHeight) return;
      try {
        if (chart) {
          chart.resize();
        } else {
          chart = echarts.init(element, undefined, { renderer: 'canvas' });
          chart.setOption(comparisonChartOptions(report));
        }
      } catch (caught) {
        // Observer callbacks run outside React; defer to the chart-only boundary.
        fail(caught);
      }
    };
    try {
      observer = new ResizeObserver(draw);
      observer.observe(element);
      draw();
    } catch (caught) {
      fail(caught);
    }
    return () => {
      disposed = true;
      const previousObserver = observer;
      const previousChart = chart;
      observer = undefined;
      chart = undefined;
      try {
        previousObserver?.disconnect();
      } catch {
        // A failing observer must not prevent the independent renderer cleanup.
      }
      try {
        previousChart?.dispose();
      } catch {
        // The chart boundary may also be unmounting; keep cleanup failures local.
      }
    };
  }, [report]);

  if (failure) throw failure;

  return (
    <div
      className="comparison-chart"
      ref={ref}
      role="img"
      aria-label={`固定报告净值对比，${comparisonTime(report.start_at)} 至 ${comparisonTime(report.end_at)}；策略与独立买入持有基准，按原始本金归一；报告 ${report.report_id}；缺失或不可比 ${comparisonGapCount(report)} 个时点，不跨缺点连线；开户基准点为初始本金，不代表成交。`}
    />
  );
}
