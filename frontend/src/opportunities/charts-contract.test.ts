import { describe, expect, it } from 'vitest';
import {
  bindOpportunityCharts,
  findOpportunityChart,
  parseOpportunityCharts,
} from './charts-contract';
import { chartBinding, chartFixture } from './charts.test-support';
import type { OpportunityCharts } from './charts-contract';
type Mutable<T> = T extends readonly (infer U)[]
  ? Mutable<U>[]
  : T extends object
    ? { -readonly [K in keyof T]: Mutable<T[K]> }
    : T extends string
      ? string
      : T extends boolean
        ? boolean
        : T;
type Damaged = Mutable<OpportunityCharts> & { extra?: boolean };

describe('public candidate daily charts', () => {
  it('admits the complete 61 rows and only 42 full MA20 values before slicing', () => {
    const result = parseOpportunityCharts(chartFixture());
    expect(result.items[0].bars.filter((row) => row.ma20 !== null)).toHaveLength(42);
    expect(result.items[0].bars.slice(-20).every((row) => row.ma20 !== null)).toBe(true);
    expect(result.items[0].bars[60].ma20).toBe('10.505');
    expect(result.items[0].ma60).toBe('10.305');
    expect(Object.isFrozen(result.items[0].bars[0])).toBe(true);
    const binding = chartBinding();
    expect(bindOpportunityCharts(result, binding.analysis, binding.candidates)).toBe(result);
  });
  it.each([
    ['truncated series', (value: Damaged) => value.items[0].bars.pop()],
    [
      'hidden prefix MA20',
      (value: Damaged) => {
        value.items[0].bars[0].ma20 = '10';
      },
    ],
    [
      'wrong computed earlier MA20',
      (value: Damaged) => {
        value.items[0].bars[20].ma20 = '10.1';
      },
    ],
    [
      'wrong final mean',
      (value: Damaged) => {
        value.items[0].ma60 = '10.3';
      },
    ],
    [
      'duplicate date',
      (value: Damaged) => {
        value.items[0].bars[1].trading_date = value.items[0].bars[0].trading_date;
      },
    ],
    [
      'missing last date',
      (value: Damaged) => {
        value.as_of = '2026-12-08';
      },
    ],
    [
      'future date',
      (value: Damaged) => {
        value.items[0].bars[60].trading_date = '2026-12-09';
      },
    ],
    [
      'negative amount',
      (value: Damaged) => {
        value.items[0].bars[0].amount = '-1';
      },
    ],
    [
      'zero close',
      (value: Damaged) => {
        value.items[0].bars[0].close = '0';
      },
    ],
    [
      'duplicate identity',
      (value: Damaged) => {
        value.items.push(structuredClone(value.items[0]));
      },
    ],
    [
      'unapproved',
      (value: Damaged) => {
        value.public_eligible = false;
      },
    ],
    [
      'test source identity',
      (value: Damaged) => {
        value.items[0].instrument_id = 'TEST:SH.600001';
      },
    ],
    [
      'ETF identity',
      (value: Damaged) => {
        value.items[0].instrument_id = 'STOCK:SH.510300';
      },
    ],
    [
      'changed protocol',
      (value: Damaged) => {
        value.extra = true;
      },
    ],
    [
      'submillisecond future cutoff',
      (value: Damaged) => {
        value.checked_at = value.input_cutoff;
        value.input_cutoff = '2026-12-08T00:00:00.000001Z';
      },
    ],
  ])('rejects %s', (_, change) => {
    const value = structuredClone(chartFixture()) as Damaged;
    change(value);
    expect(() => parseOpportunityCharts(value)).toThrow('OPPORTUNITY_CHARTS_INVALID');
  });
  it('requires the original full candidate membership, name and recommendation values', () => {
    const charts = parseOpportunityCharts(chartFixture());
    const binding = chartBinding();
    expect(() =>
      bindOpportunityCharts(
        charts,
        { ...binding.analysis, id: 'f'.repeat(64) },
        binding.candidates,
      ),
    ).toThrow();
    expect(() =>
      bindOpportunityCharts(
        charts,
        { ...binding.analysis, input_hash: 'e'.repeat(64) },
        binding.candidates,
      ),
    ).toThrow();
    expect(() => bindOpportunityCharts(charts, binding.analysis, [])).toThrow();
    expect(() =>
      bindOpportunityCharts(charts, binding.analysis, [
        { ...binding.candidates[0], name: '其他股票' },
      ]),
    ).toThrow();
    expect(() =>
      bindOpportunityCharts(charts, binding.analysis, [
        { ...binding.candidates[0], reference_close: '11' },
      ]),
    ).toThrow();
  });
  it('projects a selected chart only for its original analysis, stock and reference values', () => {
    const charts = parseOpportunityCharts(chartFixture());
    const {
      analysis,
      candidates: [candidate],
    } = chartBinding();
    expect(findOpportunityChart(charts, analysis, candidate)).toBe(charts.items[0]);
    for (const changed of [
      { ...candidate, name: 'OTHER' },
      { ...candidate, id: 'f'.repeat(64) },
      { ...candidate, instrument_id: 'STOCK:SH.600002' },
      { ...candidate, reference_close: '11' },
      { ...candidate, metrics: { ...candidate.metrics, ma20: '11' } },
      { ...candidate, metrics: { ...candidate.metrics, ma60: '11' } },
    ])
      expect(findOpportunityChart(charts, analysis, changed)).toBeUndefined();
    expect(
      findOpportunityChart(charts, { ...analysis, as_of: '2026-12-06' }, candidate),
    ).toBeUndefined();
    expect(
      findOpportunityChart(charts, { ...analysis, input_hash: 'f'.repeat(64) }, candidate),
    ).toBeUndefined();
    expect(findOpportunityChart(undefined, analysis, candidate)).toBeUndefined();
  });
});
