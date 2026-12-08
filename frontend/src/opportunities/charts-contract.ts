import type { Opportunity, OpportunityAnalysis } from './contract';

export type OpportunityBar = Readonly<{
  trading_date: string;
  close: string;
  amount: string;
  ma20: string | null;
}>;
export type OpportunityChart = Readonly<{
  candidate_id: string;
  instrument_id: string;
  name: string;
  reference_close: string;
  ma20: string;
  ma60: string;
  bars: readonly OpportunityBar[];
}>;
export type OpportunityCharts = Readonly<{
  contract: 'opportunity-charts/v1';
  checked_at: string;
  analysis_id: string;
  input_hash: string;
  as_of: string;
  input_cutoff: string;
  source_id: string;
  price_basis: 'unadjusted';
  public_eligible: true;
  items: readonly OpportunityChart[];
}>;

function requireValue(ok: unknown): asserts ok {
  if (!ok) throw new Error('OPPORTUNITY_CHARTS_INVALID');
}
function object(value: unknown, keys: string): asserts value is Record<string, unknown> {
  requireValue(value !== null && typeof value === 'object' && !Array.isArray(value));
  const names = keys.split(' ');
  requireValue(
    Object.keys(value).length === names.length && names.every((key) => Object.hasOwn(value, key)),
  );
}
function text(value: unknown, max = 120): asserts value is string {
  requireValue(
    typeof value === 'string' &&
      value.trim() === value &&
      value.length > 0 &&
      value.length <= max &&
      !Array.from(value).some(
        (character) =>
          character.charCodeAt(0) < 32 ||
          character.charCodeAt(0) === 127 ||
          character.charCodeAt(0) === 0xfffd,
      ),
  );
}
function hash(value: unknown) {
  requireValue(typeof value === 'string' && /^[a-f0-9]{64}$/.test(value));
}
function date(value: unknown): asserts value is string {
  requireValue(
    typeof value === 'string' &&
      /^\d{4}-\d{2}-\d{2}$/.test(value) &&
      Number.isFinite(Date.parse(value + 'T00:00:00Z')) &&
      new Date(value + 'T00:00:00Z').toISOString().slice(0, 10) === value,
  );
}
function clock(value: unknown): asserts value is string {
  requireValue(
    typeof value === 'string' &&
      /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) &&
      Number.isFinite(Date.parse(value)) &&
      new Date(value).toISOString().slice(0, 19) === value.slice(0, 19),
  );
}
function micros(value: string) {
  const [seconds, fraction = ''] = value.replace(/(?:Z|\+00:00)$/, '').split('.');
  return BigInt(Date.parse(seconds + 'Z')) * 1000n + BigInt(fraction.padEnd(6, '0'));
}
function decimal(value: unknown, positive = true): asserts value is string {
  requireValue(
    typeof value === 'string' &&
      value.length <= 40 &&
      /^(?:0|[1-9]\d{0,23})(?:\.\d{1,8})?$/.test(value) &&
      (!positive || /[1-9]/.test(value)),
  );
}
function units(value: string) {
  const [whole, fraction = ''] = value.split('.');
  return BigInt(whole) * 100000000n + BigInt(fraction.padEnd(8, '0'));
}
function mean(values: readonly OpportunityBar[], window: number) {
  const sum = values.slice(-window).reduce((total, row) => total + units(row.close), 0n);
  return (sum * 2n + BigInt(window)) / (2n * BigInt(window));
}

/** Full admission precedes projection; no cached permission or inferred missing prices. */
export function parseOpportunityCharts(value: unknown): OpportunityCharts {
  object(
    value,
    'contract checked_at analysis_id input_hash as_of input_cutoff source_id price_basis public_eligible items',
  );
  requireValue(
    value.contract === 'opportunity-charts/v1' &&
      value.price_basis === 'unadjusted' &&
      value.public_eligible === true,
  );
  hash(value.analysis_id);
  hash(value.input_hash);
  clock(value.checked_at);
  clock(value.input_cutoff);
  date(value.as_of);
  text(value.source_id);
  requireValue(micros(value.input_cutoff) <= micros(value.checked_at));
  requireValue(
    value.as_of <=
      new Date(Date.parse(value.input_cutoff) + 8 * 3600000).toISOString().slice(0, 10),
  );
  requireValue(Array.isArray(value.items) && value.items.length <= 5);
  const ids = new Set<string>();
  const candidates = new Set<string>();
  const items = value.items.map((item: unknown) => {
    object(item, 'candidate_id instrument_id name reference_close ma20 ma60 bars');
    hash(item.candidate_id);
    requireValue(
      typeof item.instrument_id === 'string' &&
        /^STOCK:(?:SH\.6\d{5}|SZ\.[03]\d{5})$/.test(item.instrument_id),
    );
    requireValue(!ids.has(item.instrument_id) && !candidates.has(String(item.candidate_id)));
    ids.add(item.instrument_id);
    candidates.add(String(item.candidate_id));
    text(item.name);
    for (const field of ['reference_close', 'ma20', 'ma60']) decimal(item[field]);
    requireValue(Array.isArray(item.bars) && item.bars.length === 61);
    let previous = '';
    const bars = item.bars.map((bar: unknown, index: number) => {
      object(bar, 'trading_date close amount ma20');
      date(bar.trading_date);
      requireValue(bar.trading_date > previous && bar.trading_date <= String(value.as_of));
      previous = bar.trading_date;
      decimal(bar.close);
      decimal(bar.amount, false);
      if (index < 19) requireValue(bar.ma20 === null);
      else decimal(bar.ma20);
      return Object.freeze({ ...bar }) as OpportunityBar;
    });
    requireValue(previous === value.as_of);
    bars.forEach((bar, index) => {
      if (index >= 19) requireValue(units(bar.ma20!) === mean(bars.slice(0, index + 1), 20));
    });
    requireValue(units(String(item.reference_close)) === units(bars[60].close));
    requireValue(units(String(item.ma20)) === units(bars[60].ma20!));
    requireValue(units(String(item.ma60)) === mean(bars, 60));
    return Object.freeze({ ...item, bars: Object.freeze(bars) }) as OpportunityChart;
  });
  return Object.freeze({ ...value, items: Object.freeze(items) }) as OpportunityCharts;
}

export function bindOpportunityCharts(
  charts: OpportunityCharts,
  analysis: OpportunityAnalysis,
  candidates: readonly Opportunity[],
) {
  requireValue(
    charts.analysis_id === analysis.id &&
      charts.input_hash === analysis.input_hash &&
      charts.as_of === analysis.as_of &&
      analysis.public_eligible,
  );
  requireValue(charts.items.length === candidates.length);
  charts.items.forEach((item, index) => {
    const candidate = candidates[index];
    requireValue(
      item.candidate_id === candidate.id &&
        item.instrument_id === candidate.instrument_id &&
        item.name === candidate.name,
    );
    requireValue(
      units(item.reference_close) === units(candidate.reference_close) &&
        units(item.ma20) === units(candidate.metrics.ma20) &&
        units(item.ma60) === units(candidate.metrics.ma60),
    );
  });
  return charts;
}

/** Project only a chart that still matches the exact original selected facts. */
export function findOpportunityChart(
  charts: OpportunityCharts | undefined,
  analysis: OpportunityAnalysis,
  candidate: Opportunity,
) {
  if (!charts) return undefined;
  const item = charts.items.find((row) => row.candidate_id === candidate.id);
  if (!item) return undefined;
  try {
    bindOpportunityCharts({ ...charts, items: [item] }, analysis, [candidate]);
    return item;
  } catch {
    return undefined;
  }
}
