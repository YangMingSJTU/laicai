import { useEffect, useId, useMemo, useRef, useState } from 'react';
import * as echarts from 'echarts/core';
import { LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { Minus, Plus, RefreshCw, RotateCcw } from 'lucide-react';
import { fullWindow, panWindow, zoomWindow, type ChartWindow } from './chart-window';
import type { PriceComparisonResult } from './price-comparison';

echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer]);

type Ready = Extract<PriceComparisonResult, { status: 'ready' }>;
type Drawing = Pick<Ready, 'basis' | 'dates' | 'left' | 'right'>;
type Props = { result: Ready; leftLabel: string; rightLabel: string; identity: string };
const colors = ['#346df1', '#138b86'] as const;

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (character) => {
    const entities: Record<string, string> = {
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    };
    return entities[character];
  });
}

export default function PriceComparisonChart({ result, identity, leftLabel, rightLabel }: Props) {
  // Only drawing identity resets the local window. Receipt/check clocks and
  // equivalent arrays do not; the admitted parent basis is never recomputed.
  const content = JSON.stringify({
    basis: result.basis,
    dates: result.dates,
    left: result.left,
    right: result.right,
  });
  return (
    <ComparisonViewport
      key={JSON.stringify([identity, content])}
      content={content}
      leftLabel={leftLabel}
      rightLabel={rightLabel}
    />
  );
}

function ComparisonViewport({
  content,
  leftLabel,
  rightLabel,
}: {
  content: string;
  leftLabel: string;
  rightLabel: string;
}) {
  // This is a stable copy of the already admitted drawing, not a wire parser.
  const drawing = useMemo(() => JSON.parse(content) as Drawing, [content]);
  const { dates, left, right, basis } = drawing;
  const ref = useRef<HTMLDivElement>(null);
  const windowDescription = useId();
  const basisDescription = useId();
  const [viewport, setViewport] = useState(() => fullWindow(dates.length));
  const viewportRef = useRef(viewport);
  const updateViewport = useRef<((selection: ChartWindow) => void) | null>(null);
  const visible = dates.slice(viewport.start, viewport.end + 1);
  const common = visible.filter(
    (_, index) => left[viewport.start + index] !== null && right[viewport.start + index] !== null,
  ).length;
  const complete = viewport.start === 0 && viewport.end === dates.length - 1;
  const [attempt, setAttempt] = useState(0);
  const inputs = useMemo(
    () => ({ drawing, leftLabel, rightLabel, attempt }),
    [drawing, leftLabel, rightLabel, attempt],
  );
  const [failedInputs, setFailedInputs] = useState<typeof inputs | null>(null);
  const failed = failedInputs === inputs;

  useEffect(() => {
    viewportRef.current = viewport;
    updateViewport.current?.(viewport);
  }, [viewport]);

  useEffect(() => {
    const element = ref.current;
    if (!element || failed) return;
    const { drawing, leftLabel, rightLabel } = inputs;
    let chart: ReturnType<typeof echarts.init> | undefined;
    let observer: ResizeObserver | undefined;
    let active = true;
    const stop = () => {
      active = false;
      const previousObserver = observer;
      const previousChart = chart;
      observer = undefined;
      chart = undefined;
      if (updateViewport.current === applyWindow) updateViewport.current = null;
      try {
        previousObserver?.disconnect();
      } catch {
        // A failed observer cleanup must not prevent local canvas disposal.
      }
      try {
        previousChart?.dispose();
      } catch {
        // The active fence still rejects already queued callbacks.
      }
    };
    const fail = () => {
      if (!active) return;
      stop();
      setFailedInputs(inputs);
    };
    const applyWindow = (selection: ChartWindow) => {
      if (!active || !chart) return;
      try {
        const selected = drawing.dates.slice(selection.start, selection.end + 1);
        const left = drawing.left.slice(selection.start, selection.end + 1);
        const right = drawing.right.slice(selection.start, selection.end + 1);
        const extent = [...left, ...right].filter((value): value is number => value !== null);
        if (!selected.length || !extent.length || extent.some((value) => !Number.isFinite(value)))
          throw new Error('COMPARISON_DRAWING_UNAVAILABLE');
        const minimum = Math.min(...extent);
        const maximum = Math.max(...extent);
        const padding = Math.max((maximum - minimum) * 0.22, 0.1);
        const paddedMinimum = Math.floor((minimum - padding) * 10) / 10;
        const min = minimum >= 0 ? Math.max(0, paddedMinimum) : paddedMinimum;
        const max = Math.ceil((maximum + padding) * 10) / 10;
        if (!Number.isFinite(min) || !Number.isFinite(max) || min >= max)
          throw new Error('COMPARISON_AXIS_UNAVAILABLE');
        const showYear = selected[0].slice(0, 4) !== selected.at(-1)!.slice(0, 4);
        chart.setOption({
          animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
          animationDuration: 180,
          grid: { left: 54, right: 38, top: 28, bottom: 36 },
          textStyle: { fontFamily: 'Inter, "Segoe UI", "Microsoft YaHei", sans-serif' },
          tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'cross' },
            confine: true,
            backgroundColor: '#fff',
            borderColor: '#e6eaf0',
            padding: [10, 12],
            textStyle: { color: '#27354d', fontSize: 12 },
            extraCssText:
              'max-width:100%;box-sizing:border-box;white-space:normal;overflow-wrap:anywhere;',
            formatter: (parameters: unknown) => {
              const points = Array.isArray(parameters) ? parameters : [parameters];
              const point = points.find(
                (value) =>
                  value !== null &&
                  typeof value === 'object' &&
                  'dataIndex' in value &&
                  Number.isSafeInteger(value.dataIndex) &&
                  value.dataIndex >= 0 &&
                  value.dataIndex < selected.length,
              );
              if (!point) return '';
              const index = point.dataIndex as number;
              return `${escapeHtml(selected[index])}<br/>${[leftLabel, rightLabel]
                .map((label, side) => {
                  const value = [left, right][side][index];
                  return `<span style="color:${colors[side]}">●</span> ${escapeHtml(label)}<br/>价格指数 ${value === null ? '当日无记录' : value.toFixed(2)}`;
                })
                .join('<br/>')}`;
            },
          },
          xAxis: {
            type: 'category',
            boundaryGap: false,
            data: selected,
            axisLine: { lineStyle: { color: '#dfe5ed' } },
            axisTick: { show: false },
            axisLabel: {
              color: '#66748a',
              fontSize: 11,
              margin: 14,
              hideOverlap: true,
              formatter: (date: string) => (showYear ? date : date.slice(5)),
            },
            splitLine: { show: false },
          },
          yAxis: {
            type: 'value',
            name: '价格指数',
            nameGap: 8,
            min,
            max,
            splitNumber: 4,
            axisLabel: { color: '#66748a', fontSize: 11, formatter: (v: number) => v.toFixed(2) },
            splitLine: { lineStyle: { color: '#e9edf3', type: 'dashed' } },
          },
          series: [left, right].map((values, side) => ({
            id: side === 0 ? 'comparison-left' : 'comparison-right',
            name: [leftLabel, rightLabel][side],
            type: 'line',
            data: values,
            smooth: false,
            connectNulls: false,
            // Isolated admitted points must remain visible between null gaps.
            symbol: 'circle',
            symbolSize: 3,
            showAllSymbol: true,
            lineStyle: { color: colors[side], width: 2, type: 'solid' },
            itemStyle: { color: colors[side] },
          })),
        });
      } catch {
        fail();
      }
    };
    const draw = () => {
      if (!active || !element.clientWidth || !element.clientHeight) return;
      try {
        if (chart) chart.resize();
        else {
          chart = echarts.init(element, undefined, { renderer: 'canvas' });
          updateViewport.current = applyWindow;
          applyWindow(viewportRef.current);
        }
      } catch {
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
    return stop;
  }, [inputs, failed]);

  return (
    <>
      <div
        ref={ref}
        className="pc-chart"
        hidden={failed}
        role="img"
        aria-describedby={failed ? undefined : basisDescription}
        aria-label={`${leftLabel}与${rightLabel}价格指数比较图，${visible[0]} 至 ${visible.at(-1)}，起点=100，基准 ${basis.date}，缺失记录不补值`}
      />
      {!failed && (
        <>
          <ul className="pc-legend" aria-label="比较图图例">
            <li>
              <i className="pc-left-dot" aria-hidden="true" /> {leftLabel}
            </li>
            <li>
              <i className="pc-right-dot" aria-hidden="true" /> {rightLabel}
            </li>
          </ul>
          <div className="pc-window" role="group" aria-label="价格比较图局部视图">
            <p id={windowDescription} aria-live="polite" aria-atomic="true">
              <span>比较图日期段</span>
              <strong>
                <time dateTime={visible[0]}>{visible[0]}</time> 至{' '}
                <time dateTime={visible.at(-1)}>{visible.at(-1)}</time>
              </strong>
              <small>
                {visible.length} / {dates.length} 个实际记录日期 · 本段双方均有记录 {common} 日
              </small>
            </p>
            <div className="pc-actions">
              <button
                type="button"
                className="pc-control"
                aria-label="放大价格比较图"
                aria-describedby={windowDescription}
                disabled={visible.length <= 2}
                onClick={() => setViewport((value) => zoomWindow(value, dates.length, 'in'))}
              >
                <Plus size={16} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="pc-control"
                aria-label="缩小价格比较图"
                aria-describedby={windowDescription}
                disabled={complete}
                onClick={() => setViewport((value) => zoomWindow(value, dates.length, 'out'))}
              >
                <Minus size={16} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="pc-control"
                aria-label="复位价格比较图到本区间"
                disabled={complete}
                onClick={() => setViewport(fullWindow(dates.length))}
              >
                <RotateCcw size={14} aria-hidden="true" /> 复位
              </button>
            </div>
            {!complete && (
              <label className="pc-pan">
                <span>平移比较区间</span>
                <input
                  type="range"
                  className="pc-slider"
                  aria-label="平移价格比较图日期区间"
                  aria-describedby={windowDescription}
                  aria-valuetext={`${visible[0]} 至 ${visible.at(-1)}`}
                  min={0}
                  max={dates.length - visible.length}
                  step={1}
                  value={viewport.start}
                  onChange={(event) => {
                    const next = event.currentTarget.valueAsNumber;
                    if (Number.isSafeInteger(next))
                      setViewport((previous) => panWindow(previous, dates.length, next));
                  }}
                />
              </label>
            )}
          </div>
          <p className="pc-basis" id={basisDescription}>
            起点=100 · 共同基准 <time dateTime={basis.date}>{basis.date}</time> · 基准原收盘价：
            {leftLabel} {String(basis.left)}；{rightLabel} {String(basis.right)}。
            局部缩放不重新定基；不复权价格相对变化，不含分红、费用及持仓，不是账户收益。
          </p>
        </>
      )}
      {failed && (
        <div className="pc-error" role="alert">
          <h3>价格比较图暂不可绘制</h3>
          <p>其余信息仍可查看；不补零、不沿用旧曲线。重试仅重新绘图，不读取或采集数据。</p>
          <button
            type="button"
            className="pc-control pc-retry"
            onClick={() => setAttempt((value) => value + 1)}
          >
            <RefreshCw size={14} aria-hidden="true" /> 重新绘制价格比较图
          </button>
        </div>
      )}
    </>
  );
}
