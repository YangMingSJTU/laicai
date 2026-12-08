import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import * as echarts from 'echarts/core';
import { LineChart } from 'echarts/charts';
import { GridComponent, MarkAreaComponent, TooltipComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { AlertCircle, Minus, Plus, RefreshCw, RotateCcw } from 'lucide-react';
import { Button } from '../components/ui/button';
import { movingAverage, type Bar } from './fixtures';
import { fullWindow, panWindow, zoomWindow, type ChartWindow } from './chart-window';
import { buildPriceIndex, type PriceScale } from './price-index';
import { alignChartSlotSeries, buildChartDateSlots, reconcileTailWindow } from './chart-date-slots';
import type { MarketCoverage } from './market-coverage-api';
import type { MarketSessionProjection } from './market-session-projection-api';
import { useMarketCoverage } from './use-market-coverage';

echarts.use([LineChart, GridComponent, MarkAreaComponent, TooltipComponent, CanvasRenderer]);

const NO_MISSING_DATES: readonly string[] = [];
const PLOT_GRID = { left: 54, right: 38, top: 24, bottom: 36 };

type PriceChartProps = {
  bars: Bar[];
  allBars: Bar[];
  showMa: boolean;
  precision: number;
  dataLabel?: string;
  currency?: string;
  averages?: { ma5: (number | null)[]; ma20: (number | null)[] };
  viewIdentity?: string;
  // Only explicit source-reported dates. Omitted metadata is not a no-suspension claim.
  suspendedDates?: readonly string[];
  calendarCoverage?: {
    coverage?: MarketCoverage;
    sessionProjection?: MarketSessionProjection | null;
    checking?: boolean;
    failed?: boolean;
  };
  renderFooter?: (scale: PriceScale) => ReactNode;
};

export default function PriceChart(props: PriceChartProps) {
  const [priceScale, setPriceScale] = useState<PriceScale>('price');
  // Identity is explicit at product call sites. Content also fences a changed
  // price/date prefix without using reference equality or receipt/check clocks.
  // Nothing here is persisted; a real unmount always starts at the full range.
  const identity = useMemo(
    () => JSON.stringify([props.viewIdentity ?? null, props.bars]),
    [props.viewIdentity, props.bars],
  );
  return (
    <ChartViewport
      key={identity}
      {...props}
      priceScale={priceScale}
      setPriceScale={setPriceScale}
    />
  );
}

function ScaleControls({
  value,
  onChange,
}: {
  value: PriceScale;
  onChange: (value: PriceScale) => void;
}) {
  return (
    <div className="chart-price-scale" role="group" aria-label="图表价格刻度">
      {(['price', 'index'] as const).map((scale) => (
        <button
          key={scale}
          type="button"
          aria-pressed={value === scale}
          onClick={() => onChange(scale)}
        >
          {scale === 'price' ? '原始价格' : '价格指数'}
        </button>
      ))}
    </div>
  );
}

function ChartViewport({
  bars,
  allBars,
  showMa,
  precision,
  dataLabel = '演示',
  currency = '元',
  averages,
  suspendedDates,
  calendarCoverage,
  renderFooter,
  priceScale,
  setPriceScale,
}: PriceChartProps & { priceScale: PriceScale; setPriceScale: (value: PriceScale) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const descriptionId = useId();
  const suspensionDescriptionId = useId();
  const basisDescriptionId = useId();
  const { expired } = useMarketCoverage(calendarCoverage?.coverage);
  const missingDates =
    !expired &&
    !calendarCoverage?.checking &&
    !calendarCoverage?.failed &&
    calendarCoverage?.coverage?.status === 'later_completed_sessions' &&
    calendarCoverage.coverage.range.last_date === bars.at(-1)?.date &&
    calendarCoverage.sessionProjection?.missing_completed_dates.length ===
      calendarCoverage.coverage.later_completed_count &&
    calendarCoverage.sessionProjection.missing_completed_dates.at(-1) ===
      calendarCoverage.coverage.latest_completed_date
      ? calendarCoverage.sessionProjection.missing_completed_dates
      : NO_MISSING_DATES;
  const [includeMissing, setIncludeMissing] = useState(false);
  const showingMissing = includeMissing && missingDates.length > 0;
  const priceSlots = useMemo(
    () => bars.map((bar, barIndex) => ({ date: bar.date, barIndex })),
    [bars],
  );
  const tailSlots = useMemo(
    () => (missingDates.length > 0 ? buildChartDateSlots(bars, missingDates) : priceSlots),
    [bars, missingDates, priceSlots],
  );
  const [priceViewport, setPriceViewport] = useState(() => fullWindow(bars.length));
  const [tailSelection, setTailSelection] = useState(() => ({
    slots: tailSlots,
    window: fullWindow(tailSlots.length),
  }));
  const tailViewport = useMemo(
    () =>
      missingDates.length > 0
        ? reconcileTailWindow(tailSelection.slots, tailSlots, tailSelection.window)
        : fullWindow(tailSlots.length),
    [tailSelection, tailSlots, missingDates.length],
  );
  const slots = showingMissing ? tailSlots : priceSlots;
  const viewport = showingMissing ? tailViewport : priceViewport;
  const setViewport = (update: (previous: ChartWindow) => ChartWindow) => {
    if (showingMissing) setTailSelection({ slots: tailSlots, window: update(tailViewport) });
    else setPriceViewport(update);
  };
  const viewportRef = useRef(viewport);
  const updateViewport = useRef<((window: ChartWindow) => void) | null>(null);
  const visibleSlots = useMemo(
    () => slots.slice(viewport.start, viewport.end + 1),
    [slots, viewport],
  );
  const visible = useMemo(
    () => visibleSlots.flatMap((slot) => (slot.barIndex === null ? [] : [bars[slot.barIndex]])),
    [bars, visibleSlots],
  );
  const visibleMissingCount = visibleSlots.length - visible.length;
  const lastPricedSlot = [...visibleSlots].reverse().find((slot) => slot.barIndex !== null);
  const suspensionSet = useMemo(
    () => (suspendedDates === undefined ? undefined : new Set(suspendedDates)),
    [suspendedDates],
  );
  const visibleSuspensions = useMemo(
    () => visible.filter((bar) => suspensionSet?.has(bar.date)).map((bar) => bar.date),
    [visible, suspensionSet],
  );
  const complete = viewport.start === 0 && viewport.end === slots.length - 1;
  // Warm up the original price input, not the visible window or index values.
  // Hidden MA inputs never grant or create an MA series.
  const completeAverages = useMemo(
    () =>
      showMa
        ? (averages ?? {
            ma5: movingAverage(allBars, 5).slice(-bars.length),
            ma20: movingAverage(allBars, 20).slice(-bars.length),
          })
        : undefined,
    [showMa, averages, allBars, bars.length],
  );
  const indexed = useMemo(
    () => (priceScale === 'index' ? buildPriceIndex(bars, completeAverages) : undefined),
    [priceScale, bars, completeAverages],
  );
  const unavailable = priceScale === 'index' && indexed?.status !== 'ready';
  const plottedPrices = useMemo(
    () => (indexed?.status === 'ready' ? indexed.prices : bars.map((bar) => bar.close)),
    [indexed, bars],
  );
  const plottedAverages = indexed?.status === 'ready' ? indexed.averages : completeAverages;
  const drawingPrecision = priceScale === 'index' ? 2 : precision;
  const [attempt, setAttempt] = useState(0);
  const inputs = useMemo(
    () => ({
      bars,
      slots,
      showingMissing,
      plottedPrices,
      plottedAverages,
      drawingPrecision,
      priceScale,
      showMa,
      suspensionSet,
      attempt,
    }),
    [
      bars,
      slots,
      showingMissing,
      plottedPrices,
      plottedAverages,
      drawingPrecision,
      priceScale,
      showMa,
      suspensionSet,
      attempt,
    ],
  );
  const [failedInputs, setFailedInputs] = useState<typeof inputs | null>(null);
  const failed = failedInputs === inputs;
  useEffect(() => {
    viewportRef.current = viewport;
    updateViewport.current?.(viewport);
  }, [viewport]);
  useEffect(() => {
    const element = ref.current;
    if (!element || failed || unavailable) return;
    const {
      bars,
      slots,
      showingMissing,
      plottedPrices,
      plottedAverages,
      drawingPrecision,
      priceScale,
      showMa,
      suspensionSet,
    } = inputs;
    let chart: ReturnType<typeof echarts.init> | undefined;
    let observer: ResizeObserver | undefined;
    let active = true;
    const stop = () => {
      // Fence queued callbacks before releasing either resource. Clearing the
      // references makes failure cleanup and effect cleanup safe to repeat.
      active = false;
      const previousObserver = observer;
      const previousChart = chart;
      observer = undefined;
      chart = undefined;
      if (updateViewport.current === applyWindow) updateViewport.current = null;
      try {
        previousObserver?.disconnect();
      } catch {
        // A broken observer must not prevent canvas cleanup or unmount the page.
      }
      try {
        previousChart?.dispose();
      } catch {
        // Cleanup failure is local; the callback fence still protects the page.
      }
    };
    const fail = () => {
      if (!active) return;
      stop();
      setFailedInputs(inputs);
    };
    // Compute against the original complete inputs, then slice all series with
    // one window. Zooming must not erase MA warm-up or recalculate a new basis.
    const applyWindow = (selection: ChartWindow, resetLayout = false) => {
      if (!active || !chart) return;
      try {
        const selected = slots.slice(selection.start, selection.end + 1);
        if (!selected.length) return;
        const windowSeries = (values: (number | null)[]) =>
          (showingMissing ? alignChartSlotSeries(values, slots) : values).slice(
            selection.start,
            selection.end + 1,
          );
        const prices = windowSeries(plottedPrices);
        const ma5 = plottedAverages && windowSeries(plottedAverages.ma5);
        const ma20 = plottedAverages && windowSeries(plottedAverages.ma20);
        const reversePriceIndex = [...prices].reverse().findIndex((value) => value !== null);
        const lastPriceIndex = reversePriceIndex < 0 ? -1 : prices.length - 1 - reversePriceIndex;
        const selectedExtent = [
          ...prices.filter((value): value is number => value !== null),
          ...(showMa
            ? [...(ma5 ?? []), ...(ma20 ?? [])].filter(
                (value): value is number => value !== null && Number.isFinite(value),
              )
            : []),
        ];
        // A null-only date window has no price points. Keep a finite drawing
        // scale from admitted parent prices, never invent a zero-valued price.
        const extent = selectedExtent.length ? selectedExtent : plottedPrices;
        const minimum = Math.min(...extent);
        const maximum = Math.max(...extent);
        const padding = (maximum - minimum) * 0.22;
        const paddedMinimum = Math.floor((minimum - padding) * 10) / 10;
        const showYear = selected[0].date.slice(0, 4) !== selected.at(-1)!.date.slice(0, 4);
        chart.setOption(
          {
            animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
            animationDuration: 180,
            grid: PLOT_GRID,
            textStyle: { fontFamily: 'Inter, "Segoe UI", "Microsoft YaHei", sans-serif' },
            tooltip: {
              trigger: 'axis',
              axisPointer: { type: 'cross' },
              backgroundColor: '#fff',
              borderColor: '#e6eaf0',
              padding: [12, 16],
              textStyle: { color: '#27354d', fontSize: 12 },
              confine: true,
              extraCssText: 'max-width:100%;box-sizing:border-box;white-space:normal;',
              valueFormatter: (value: number) =>
                value == null ? '样本不足' : Number(value).toFixed(drawingPrecision),
              ...(showingMissing
                ? {
                    formatter: (entries: unknown) => {
                      const row = Array.isArray(entries) ? entries[0] : entries;
                      const index =
                        row && typeof row === 'object' && 'dataIndex' in row
                          ? (row as { dataIndex: unknown }).dataIndex
                          : undefined;
                      if (
                        typeof index !== 'number' ||
                        !Number.isSafeInteger(index) ||
                        !selected[index]
                      )
                        return '';
                      const slot = selected[index];
                      if (slot.barIndex === null)
                        return `${slot.date}<br>本快照未收录<br>价格与均线均未知，不表示停牌`;
                      const amount = prices[index];
                      const title = priceScale === 'index' ? '价格指数' : '收盘价';
                      const suspension = suspensionSet?.has(slot.date)
                        ? ' · 来源标记停牌，非成交价格更新'
                        : '';
                      const average = (label: string, value: number | null | undefined) =>
                        `<br>${label}：${value == null ? '样本不足' : value.toFixed(drawingPrecision)}`;
                      return (
                        `${slot.date}<br>${title}：${amount == null ? '未知' : amount.toFixed(drawingPrecision)}${suspension}` +
                        (showMa
                          ? average(priceScale === 'index' ? 'MA5 指数' : 'MA5', ma5?.[index]) +
                            average(priceScale === 'index' ? 'MA20 指数' : 'MA20', ma20?.[index])
                          : '')
                      );
                    },
                  }
                : {}),
            },
            xAxis: {
              type: 'category',
              boundaryGap: false,
              data: selected.map((slot) => slot.date),
              axisLine: { lineStyle: { color: '#dfe5ed' } },
              axisTick: { show: false },
              axisLabel: {
                color: '#66748a',
                fontSize: 11,
                margin: 14,
                formatter: (date: string) => (showYear ? date : date.slice(5)),
                hideOverlap: true,
              },
              splitLine: { show: false },
            },
            yAxis: {
              type: 'value',
              ...(priceScale === 'index' ? { name: '价格指数', nameGap: 8 } : {}),
              min: minimum >= 0 ? Math.max(0, paddedMinimum) : paddedMinimum,
              max: Math.ceil((maximum + padding) * 10) / 10,
              splitNumber: 4,
              axisLabel: {
                color: '#66748a',
                fontSize: 11,
                formatter: (v: number) =>
                  v.toFixed(priceScale === 'index' ? 2 : precision === 3 ? 2 : 1),
              },
              splitLine: { lineStyle: { color: '#e9edf3', type: 'dashed' } },
            },
            series: [
              {
                name: priceScale === 'index' ? '价格指数' : '收盘价',
                type: 'line',
                data: prices.map((value, index) =>
                  value === null
                    ? null
                    : suspensionSet?.has(selected[index].date)
                      ? {
                          value,
                          symbol: 'diamond',
                          symbolSize: 9,
                          itemStyle: { color: '#9b7331', borderColor: '#fff', borderWidth: 1 },
                        }
                      : index === lastPriceIndex
                        ? { value, symbol: 'circle', symbolSize: 7 }
                        : value,
                ),
                ...(suspensionSet === undefined
                  ? {}
                  : {
                      showAllSymbol: true,
                      tooltip: {
                        valueFormatter: (value: unknown, index: number) => {
                          if (value == null) return '样本不足';
                          const text = Number(value).toFixed(drawingPrecision);
                          return suspensionSet.has(selected[index]?.date)
                            ? text + ' · 来源标记停牌，非成交价格更新'
                            : text;
                        },
                      },
                    }),
                symbol: 'none',
                connectNulls: false,
                ...(showingMissing
                  ? {
                      markArea: {
                        silent: true,
                        itemStyle: { color: 'rgba(112,128,151,0.10)' },
                        label: { show: false },
                        data: selected.some((slot) => slot.barIndex === null)
                          ? [
                              [
                                {
                                  // Ordinal axes round half-indices. Absolute
                                  // CSS pixels keep even one final slot visible.
                                  x:
                                    PLOT_GRID.left +
                                    (Math.max(
                                      0,
                                      element.clientWidth - PLOT_GRID.left - PLOT_GRID.right,
                                    ) *
                                      Math.max(
                                        0,
                                        selected.findIndex((slot) => slot.barIndex === null) - 0.5,
                                      )) /
                                      Math.max(1, selected.length - 1),
                                  y: PLOT_GRID.top,
                                },
                                {
                                  x: Math.max(
                                    PLOT_GRID.left,
                                    element.clientWidth - PLOT_GRID.right,
                                  ),
                                  y: Math.max(
                                    PLOT_GRID.top,
                                    element.clientHeight - PLOT_GRID.bottom,
                                  ),
                                },
                              ],
                            ]
                          : [],
                      },
                    }
                  : {}),
                lineStyle: { color: '#346df1', width: 2 },
                itemStyle: { color: '#346df1' },
                areaStyle: {
                  color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                    { offset: 0, color: 'rgba(52,109,241,0.13)' },
                    { offset: 1, color: 'rgba(52,109,241,0.01)' },
                  ]),
                },
              },
              ...(showMa
                ? [
                    {
                      name: priceScale === 'index' ? 'MA5 指数' : 'MA5',
                      type: 'line',
                      data: ma5,
                      connectNulls: false,
                      symbol: 'none',
                      lineStyle: { color: '#b58b39', width: 1.3 },
                      itemStyle: { color: '#b58b39' },
                    },
                    {
                      name: priceScale === 'index' ? 'MA20 指数' : 'MA20',
                      type: 'line',
                      data: ma20,
                      connectNulls: false,
                      symbol: 'none',
                      lineStyle: { color: '#8d74ad', width: 1.3 },
                      itemStyle: { color: '#8d74ad' },
                    },
                  ]
                : []),
            ],
          },
          { notMerge: resetLayout },
        );
      } catch {
        fail();
      }
    };
    // Navigation preserves React's local window while Activity cleans effects.
    // A pan/zoom updates the live instance, never re-initializes per slider step.
    const draw = () => {
      if (!active || !element.clientWidth || !element.clientHeight || !bars.length) return;
      try {
        if (chart) {
          chart.resize();
          // The tail shade uses CSS pixels, unlike the ordinary category data.
          // Recompute it for this same window after a container-size change.
          if (showingMissing) {
            // Rebuild the internal axes, not the chart/canvas instance. Merging
            // equal category values can retain an old axis-pointer layout.
            applyWindow(viewportRef.current, true);
            // A pre-resize crosshair is no longer an observed pointer position.
            // Clear it; the next native hover resolves the new category pixels.
            chart.dispatchAction({ type: 'updateAxisPointer', currTrigger: 'leave' });
          }
        } else {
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
  }, [inputs, failed, unavailable, precision]);
  return (
    <>
      <div
        className="price-chart"
        ref={ref}
        hidden={failed || unavailable || !bars.length}
        role="img"
        aria-describedby={
          !failed && !unavailable && bars.length > 0
            ? [
                suspensionSet === undefined ? '' : suspensionDescriptionId,
                priceScale === 'index' ? basisDescriptionId : '',
              ]
                .filter(Boolean)
                .join(' ') || undefined
            : undefined
        }
        aria-label={
          showingMissing
            ? `${dataLabel}日线${priceScale === 'index' ? '价格指数' : '收盘价'}走势图，${visibleSlots[0]?.date} 至 ${visibleSlots.at(-1)?.date}，${visible.length} 条价格，${visibleMissingCount} 个未收录日期${lastPricedSlot?.barIndex === undefined || lastPricedSlot.barIndex === null ? '，本段没有价格点' : `，最后已有${priceScale === 'index' ? '价格指数' : '收盘价'} ${plottedPrices[lastPricedSlot.barIndex].toFixed(drawingPrecision)}`}`
            : priceScale === 'index' && indexed?.status === 'ready'
              ? `${dataLabel}日线价格指数走势图，${visible[0]?.date} 至 ${visible.at(-1)?.date}，最后价格指数 ${plottedPrices[viewport.end]?.toFixed(2)}，起点=100，基准 ${indexed.basis.date}，原价 ${String(indexed.basis.close)} ${currency}${showMa ? '，显示 MA5 指数和 MA20 指数' : ''}`
              : `${dataLabel}日线收盘价走势图，${visible[0]?.date} 至 ${visible.at(-1)?.date}，最后收盘价 ${visible.at(-1)?.close.toFixed(precision)} ${currency}${showMa ? '，显示 MA5 和 MA20' : ''}`
        }
      />
      {!failed && !unavailable && bars.length > 0 && (
        <div className="chart-window" role="group" aria-label="日线图局部视图">
          <div className="chart-window-heading">
            <p id={descriptionId} aria-live="polite" aria-atomic="true">
              <span>图中日期段</span>
              <strong>
                <time dateTime={visibleSlots[0]?.date}>{visibleSlots[0]?.date}</time>
                <span> 至 </span>
                <time dateTime={visibleSlots.at(-1)?.date}>{visibleSlots.at(-1)?.date}</time>
              </strong>
              <small>
                {showingMissing
                  ? `${visibleSlots.length} / ${slots.length} 个日期 · ${visible.length} 条价格 · ${visibleMissingCount} 个未收录`
                  : `${visible.length} / ${bars.length} 条`}
              </small>
            </p>
            <div className="chart-window-actions">
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="放大日线图"
                aria-describedby={descriptionId}
                disabled={visibleSlots.length <= Math.min(2, slots.length)}
                onClick={() => setViewport((value) => zoomWindow(value, slots.length, 'in'))}
              >
                <Plus size={16} aria-hidden="true" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="缩小日线图"
                aria-describedby={descriptionId}
                disabled={complete}
                onClick={() => setViewport((value) => zoomWindow(value, slots.length, 'out'))}
              >
                <Minus size={16} aria-hidden="true" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="small"
                aria-label="复位日线图到本区间"
                onClick={() =>
                  setViewport((value) => (complete ? value : fullWindow(slots.length)))
                }
              >
                <RotateCcw size={13} aria-hidden="true" /> 复位
              </Button>
            </div>
            <div
              className={`chart-window-scale-row${complete ? '' : ' chart-window-scale-row-pan'}`}
            >
              {!complete && (
                <label className="chart-window-pan">
                  <span>平移区间</span>
                  <input
                    type="range"
                    aria-label="平移日线图日期区间"
                    aria-describedby={descriptionId}
                    aria-valuetext={`${visibleSlots[0]?.date} 至 ${visibleSlots.at(-1)?.date}`}
                    min={0}
                    max={slots.length - visibleSlots.length}
                    step={1}
                    value={viewport.start}
                    onChange={(event) => {
                      const value = event.currentTarget.valueAsNumber;
                      if (Number.isSafeInteger(value))
                        setViewport((previous) => panWindow(previous, slots.length, value));
                    }}
                  />
                </label>
              )}
              <ScaleControls value={priceScale} onChange={setPriceScale} />
            </div>
          </div>
          {missingDates.length > 0 && (
            <div className="chart-tail-controls" role="group" aria-label="图表日期范围">
              <span>日期轴</span>
              <div className="chart-price-scale">
                <button
                  type="button"
                  aria-pressed={!showingMissing}
                  onClick={() => setIncludeMissing(false)}
                >
                  仅已有价格
                </button>
                <button
                  type="button"
                  aria-pressed={showingMissing}
                  onClick={() => setIncludeMissing(true)}
                >
                  含未收录日期
                </button>
              </div>
            </div>
          )}
          {showingMissing && (
            <p className="chart-window-caption chart-tail-note" role="status">
              <span className="chart-tail-swatch" aria-hidden="true" />
              淡色区为本快照未收录的已完成交易日；未收录日期不是零价格，也不表示停牌。
              {visible.length === 0 && ' 本段没有价格点，纵轴仅沿用原区间价格刻度。'}
            </p>
          )}
          {suspensionSet === undefined ? (
            <p className="chart-window-caption">仅调整图中日期，不改变主报价或数据范围。</p>
          ) : (
            <div
              className="chart-window-caption chart-suspensions"
              role="group"
              aria-label="图中来源停牌状态"
            >
              <span>仅调整图中日期，不改变主报价或数据范围。</span>
              <span id={suspensionDescriptionId}>
                <span className="chart-suspension-symbol" aria-hidden="true" />
                本段来源标记停牌 {visibleSuspensions.length} 条
              </span>
              {visibleSuspensions.length > 0 && (
                <details>
                  <summary>停牌日期</summary>
                  <p>
                    菱形表示来源标记停牌，非成交价格更新；
                    {priceScale === 'index'
                      ? '图中价格指数由原始收盘价换算。'
                      : '图中保留来源原始收盘价。'}
                  </p>
                  <ul>
                    {visibleSuspensions.map((date) => (
                      <li key={date}>
                        <time dateTime={date}>{date}</time>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          )}
        </div>
      )}
      {priceScale === 'index' && (failed || unavailable) && (
        <ScaleControls value={priceScale} onChange={setPriceScale} />
      )}
      {priceScale === 'index' && indexed?.status === 'ready' && !failed && (
        <p className="chart-window-caption chart-price-basis" id={basisDescriptionId}>
          起点=100 · 基准 <time dateTime={indexed.basis.date}>{indexed.basis.date}</time> · 原价{' '}
          {String(indexed.basis.close)} {currency}；未复权价格相对变化，不含分红、费用及持仓。
        </p>
      )}
      {unavailable && (
        <div className="service-notice service-notice-error" role="alert">
          <AlertCircle size={18} />
          <div>
            <h3>价格指数暂不可绘制</h3>
            <p>本区间起点或转换结果不可用；未改选其他基准、补零或沿用旧指数。可切回原始价格。</p>
          </div>
        </div>
      )}
      {!bars.length && <p className="chart-window-caption">当前区间没有可绘制日线。</p>}
      {failed && (
        <div className="service-notice service-notice-error" role="alert">
          <AlertCircle size={18} />
          <div>
            <h3>走势图暂不可绘制</h3>
            <p>页面其余信息仍可查看；不会使用样例曲线替代。重试仅重新绘图，不重新采集数据。</p>
            <Button variant="link" size="small" onClick={() => setAttempt((value) => value + 1)}>
              <RefreshCw size={14} /> 重新绘制走势图
            </Button>
          </div>
        </div>
      )}
      {renderFooter?.(failed || unavailable || !bars.length ? 'price' : priceScale)}
    </>
  );
}
