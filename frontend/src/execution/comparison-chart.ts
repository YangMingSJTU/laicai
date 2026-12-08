import type { EChartsCoreOption } from 'echarts/core';
import { decimalText } from './account-format';
import type { ComparisonPoint, ComparisonReport, ComparisonSide } from './comparison-api';

const names = { strategy: '策略', benchmark: '买入持有基准' } as const;
const decimal = /^(?:0|[1-9]\d*)(?:\.\d+)?$/;

// Binary numbers are a drawing coordinate only. All returns come from the fixed report.
export function plotNav(value: string | null): number | null {
  if (value === null || !decimal.test(value)) return null;
  const coordinate = Number(value);
  if (!Number.isFinite(coordinate) || (coordinate === 0 && /[1-9]/.test(value))) return null;
  return coordinate;
}

export function comparisonTime(value: string): string {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return '未知时点';
  const pad = (part: number) => String(part).padStart(2, '0');
  const fraction = value.match(/\.(\d{1,6})(?:Z|[+-]\d{2}:\d{2})$/)?.[1].replace(/0+$/, '');
  return `${date.getUTCFullYear()}年${pad(date.getUTCMonth() + 1)}月${pad(date.getUTCDate())}日 ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}:${pad(date.getUTCSeconds())}${fraction ? `.${fraction}` : ''} UTC`;
}

function coordinate(point: ComparisonPoint, side: ComparisonSide): number | null {
  return point.comparable && side.status === 'complete' ? plotNav(side.nav) : null;
}

export function comparisonGapCount(report: ComparisonReport): number {
  return report.points.filter(
    (point) =>
      coordinate(point, point.strategy) === null || coordinate(point, point.benchmark) === null,
  ).length;
}

function sideTooltip(point: ComparisonPoint, role: keyof typeof names): string {
  const side = point[role];
  if (coordinate(point, side) !== null) return `${names[role]} NAV ${decimalText(side.nav, 4)}`;
  const reason =
    side.status === 'missing'
      ? '缺少估值'
      : side.status === 'incomplete'
        ? '估值不完整'
        : side.status === 'invalid'
          ? '历史依据已变更'
          : !point.comparable
            ? '当日不可比'
            : side.nav === null
              ? '净值缺失'
              : '数值超出图表范围';
  return `${names[role]}：${reason}（未绘制）`;
}

export function comparisonTooltip(report: ComparisonReport, index: number): string {
  const point = report.points[index];
  if (!point) return '无可用对比点';
  return [
    comparisonTime(point.as_of),
    ...(point.kind === 'inception' ? ['开户基准点 · 初始本金，非成交'] : []),
    sideTooltip(point, 'strategy'),
    sideTooltip(point, 'benchmark'),
    ...(!point.comparable ? ['缺失或不可比的日期不连接曲线'] : []),
  ].join('\n');
}

function tooltipIndex(params: unknown): number {
  const items = Array.isArray(params) ? params : [params];
  for (const item of items) {
    if (
      item &&
      typeof item === 'object' &&
      'dataIndex' in item &&
      Number.isInteger(item.dataIndex)
    ) {
      return item.dataIndex as number;
    }
  }
  return -1;
}

export function comparisonChartOptions(report: ComparisonReport) {
  const series = (['strategy', 'benchmark'] as const).map((role) => {
    const values = report.points.map((point) => coordinate(point, point[role]));
    const color = role === 'strategy' ? '#2e63d9' : '#94a3b8';
    return {
      name: names[role],
      type: 'line' as const,
      smooth: false,
      connectNulls: false,
      showSymbol: true,
      symbol: 'none',
      z: role === 'strategy' ? 3 : 2,
      data: values.map((value, index) => {
        if (value === null) return null;
        const inception = report.points[index].kind === 'inception';
        const isolated = values[index - 1] == null && values[index + 1] == null;
        const endpoint = index === values.length - 1;
        return {
          value,
          symbol: inception ? 'diamond' : isolated || endpoint ? 'circle' : 'none',
          symbolSize: inception ? (role === 'strategy' ? 6 : 10) : role === 'strategy' ? 5 : 8,
        };
      }),
      lineStyle: {
        color,
        width: role === 'strategy' ? 2 : 1.5,
        type: role === 'strategy' ? ('solid' as const) : ('dashed' as const),
      },
      itemStyle: { color },
      emphasis: { disabled: true },
    };
  });
  return {
    animation: false,
    grid: { left: 12, right: 14, top: 22, bottom: 18, containLabel: true },
    textStyle: { fontFamily: 'Inter, "Segoe UI", "Microsoft YaHei", sans-serif' },
    tooltip: {
      trigger: 'axis' as const,
      renderMode: 'richText' as const,
      confine: true,
      backgroundColor: '#fff',
      borderColor: '#e1e7f0',
      padding: [10, 12],
      textStyle: { color: '#27354d', fontSize: 11, lineHeight: 20 },
      formatter: (params: unknown) => comparisonTooltip(report, tooltipIndex(params)),
    },
    xAxis: {
      type: 'category' as const,
      boundaryGap: false,
      data: report.points.map((point) => point.as_of),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: '#e1e7f0' } },
      axisLabel: {
        color: '#708099',
        fontSize: 10,
        hideOverlap: true,
        margin: 12,
        formatter: (value: string) => {
          const date = new Date(value);
          return Number.isFinite(date.getTime())
            ? `${String(date.getUTCMonth() + 1).padStart(2, '0')}/${String(date.getUTCDate()).padStart(2, '0')}`
            : '';
        },
      },
    },
    yAxis: {
      type: 'value' as const,
      scale: true,
      splitNumber: 4,
      axisLabel: { color: '#708099', fontSize: 10, formatter: (value: number) => value.toFixed(3) },
      splitLine: { lineStyle: { color: '#edf1f6', type: 'dashed' as const } },
    },
    series,
  } satisfies EChartsCoreOption;
}
