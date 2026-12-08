export type OpportunityAnalysis = {
  id: string;
  as_of: string;
  created_at: string;
  valid_until: string;
  universe_id: string;
  universe_version: string;
  strategy_id: 'trend-pullback/v1';
  input_hash: string;
  public_eligible: boolean;
  coverage: {
    universe_count: number;
    evaluated_count: number;
    eligible_count: number;
    insufficient_count: number;
    excluded_count: number;
  };
};
export type Opportunity = {
  id: string;
  instrument_id: string;
  name: string;
  rank: number;
  reference_close: string;
  entry_low: string;
  entry_high: string;
  invalidation_below: string;
  metrics: {
    ma20: string;
    ma60: string;
    return20: string;
    return60: string;
    volatility20: string;
    max_drawdown60: string;
    average_amount20: string;
  };
  reasons: string[];
  risk_flags: string[];
  state: 'watch' | 'entry_condition_met' | 'invalidated' | 'waiting_quote' | 'expired';
  state_reason: string | null;
  state_valid_until: string | null;
  quote: null | {
    price: string;
    quote_at: string;
    received_at: string;
    fresh_until: string;
    snapshot_expires_at: string;
    source_id: string;
    clock_policy: 'strict-source-clock/v1' | 'source-clock-skew-60s/v1';
  };
};
export type Opportunities = {
  contract: 'opportunities/v1';
  checked_at: string;
  status: 'ready' | 'no_candidates' | 'not_ready' | 'expired' | 'restricted' | 'unavailable';
  reason_code: string | null;
  analysis: OpportunityAnalysis | null;
  candidates: Opportunity[];
};
export type OpportunityHistory = {
  contract: 'opportunities-history/v1';
  checked_at: string;
  items: (OpportunityAnalysis & { candidate_count: number })[];
  has_more: boolean;
};

function requireValue(ok: unknown): asserts ok {
  if (!ok) throw new Error('OPPORTUNITIES_INVALID');
}
function object(value: unknown, keys: string): asserts value is Record<string, unknown> {
  requireValue(value && typeof value === 'object' && !Array.isArray(value));
  const names = keys.split(' ');
  requireValue(
    Object.keys(value).length === names.length && names.every((key) => Object.hasOwn(value, key)),
  );
}
function text(value: unknown, max = 160): asserts value is string {
  requireValue(
    typeof value === 'string' &&
      value.length > 0 &&
      value.length <= max &&
      !Array.from(value).some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127),
  );
}
function hash(value: unknown) {
  requireValue(typeof value === 'string' && /^[a-f0-9]{64}$/.test(value));
}
function clock(value: unknown): asserts value is string {
  requireValue(
    typeof value === 'string' &&
      /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) &&
      Number.isFinite(Date.parse(value)) &&
      new Date(value).toISOString().slice(0, 19) === value.slice(0, 19),
  );
}
function nullableText(value: unknown) {
  if (value !== null) text(value);
}
function ticks(value: string) {
  const parts = /^(.*T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value)!;
  return BigInt(Date.parse(parts[1] + 'Z')) * 1000n + BigInt((parts[2] ?? '').padEnd(6, '0'));
}
function decimal(value: unknown, positive = false) {
  requireValue(
    typeof value === 'string' &&
      value.length <= 40 &&
      (positive
        ? /^(?:0|[1-9]\d{0,11})(?:\.\d{1,8})?$/
        : /^-?(?:0|[1-9]\d{0,23})(?:\.\d{1,8})?$/
      ).test(value) &&
      (!positive || /[1-9]/.test(value)),
  );
}
function units(value: unknown) {
  const [whole, fraction = ''] = String(value).split('.');
  return BigInt(whole) * 100_000_000n + BigInt(fraction.padEnd(8, '0'));
}
function texts(value: unknown) {
  requireValue(Array.isArray(value) && value.length <= 12);
  value.forEach((s) => text(s, 500));
}
const analysisKeys =
  'id as_of created_at valid_until universe_id universe_version strategy_id input_hash public_eligible coverage';
function analysis(value: unknown, historical = false): asserts value is OpportunityAnalysis {
  object(value, analysisKeys + (historical ? ' candidate_count' : ''));
  hash(value.id);
  hash(value.input_hash);
  text(value.universe_id);
  text(value.universe_version);
  requireValue(
    typeof value.as_of === 'string' &&
      /^\d{4}-\d{2}-\d{2}$/.test(value.as_of) &&
      Number.isFinite(Date.parse(value.as_of)),
  );
  clock(value.created_at);
  clock(value.valid_until);
  requireValue(ticks(value.valid_until) > ticks(value.created_at));
  requireValue(
    value.strategy_id === 'trend-pullback/v1' && typeof value.public_eligible === 'boolean',
  );
  object(
    value.coverage,
    'universe_count evaluated_count eligible_count insufficient_count excluded_count',
  );
  Object.values(value.coverage).forEach((n) =>
    requireValue(Number.isInteger(n) && Number(n) >= 0 && Number(n) <= 100),
  );
  const c = value.coverage as OpportunityAnalysis['coverage'];
  requireValue(
    c.evaluated_count + c.insufficient_count === c.universe_count &&
      c.eligible_count + c.excluded_count === c.evaluated_count,
  );
  if (historical)
    requireValue(
      Number.isInteger(value.candidate_count) &&
        Number(value.candidate_count) >= 0 &&
        Number(value.candidate_count) <= 5,
    );
}
function candidate(value: unknown): asserts value is Opportunity {
  object(
    value,
    'id instrument_id name rank reference_close entry_low entry_high invalidation_below metrics reasons risk_flags state state_reason quote state_valid_until',
  );
  hash(value.id);
  requireValue(
    typeof value.instrument_id === 'string' &&
      /^(?:STOCK|TEST):(?:SH|SZ)\.\d{6}$/.test(value.instrument_id),
  );
  text(value.name, 120);
  requireValue(Number.isInteger(value.rank) && Number(value.rank) >= 1 && Number(value.rank) <= 5);
  for (const key of ['reference_close', 'entry_low', 'entry_high', 'invalidation_below'])
    decimal(value[key], true);
  requireValue(
    units(value.invalidation_below) < units(value.entry_low) &&
      units(value.entry_low) <= units(value.entry_high),
  );
  object(value.metrics, 'ma20 ma60 return20 return60 volatility20 max_drawdown60 average_amount20');
  Object.values(value.metrics).forEach((n) => decimal(n));
  texts(value.reasons);
  texts(value.risk_flags);
  requireValue(
    ['watch', 'entry_condition_met', 'invalidated', 'waiting_quote', 'expired'].includes(
      String(value.state),
    ),
  );
  nullableText(value.state_reason);
  if (value.state_valid_until !== null) clock(value.state_valid_until);
  if (value.quote !== null) {
    object(
      value.quote,
      'price quote_at received_at fresh_until snapshot_expires_at source_id clock_policy',
    );
    decimal(value.quote.price, true);
    text(value.quote.source_id);
    for (const key of ['quote_at', 'received_at', 'fresh_until', 'snapshot_expires_at'])
      clock(value.quote[key]);
    requireValue(
      ['strict-source-clock/v1', 'source-clock-skew-60s/v1'].includes(
        String(value.quote.clock_policy),
      ),
    );
    const quote = value.quote as Opportunity['quote'] & {};
    const source = ticks(quote.quote_at),
      received = ticks(quote.received_at);
    const skew = quote.clock_policy === 'source-clock-skew-60s/v1' ? 60_000_000n : 0n;
    const anchor = skew && received < source ? received : source;
    requireValue(
      source <= received + skew &&
        ticks(quote.fresh_until) === anchor + 180_000_000n &&
        ticks(quote.snapshot_expires_at) > received &&
        ticks(quote.snapshot_expires_at) <= received + 330_000_000n,
    );
  }
  if (value.state === 'entry_condition_met' || value.state === 'watch') {
    requireValue(value.quote !== null && value.state_valid_until !== null);
    const price = units((value.quote as NonNullable<Opportunity['quote']>).price);
    const inBand = units(value.entry_low) <= price && price <= units(value.entry_high);
    requireValue(
      price >= units(value.invalidation_below) &&
        inBand === (value.state === 'entry_condition_met'),
    );
  } else requireValue(value.quote === null && value.state_valid_until === null);
}
export function parseOpportunities(value: unknown): Opportunities {
  object(value, 'contract checked_at status reason_code analysis candidates');
  requireValue(value.contract === 'opportunities/v1');
  clock(value.checked_at);
  nullableText(value.reason_code);
  requireValue(
    ['ready', 'no_candidates', 'not_ready', 'expired', 'restricted', 'unavailable'].includes(
      String(value.status),
    ),
  );
  if (value.analysis !== null) analysis(value.analysis);
  requireValue(Array.isArray(value.candidates) && value.candidates.length <= 5);
  value.candidates.forEach(candidate);
  const rows = value.candidates as Opportunity[];
  requireValue(
    new Set(rows.map((v) => v.instrument_id)).size === rows.length &&
      new Set(rows.map((v) => v.id)).size === rows.length &&
      rows.every((v, i) => v.rank === i + 1),
  );
  if (value.status === 'ready') requireValue(value.analysis !== null && rows.length > 0);
  if (['not_ready', 'restricted', 'unavailable', 'no_candidates'].includes(String(value.status)))
    requireValue(rows.length === 0);
  if (rows.length) requireValue(value.analysis !== null);
  if (value.analysis !== null) {
    const a = value.analysis as OpportunityAnalysis;
    requireValue(
      ticks(a.created_at) <= ticks(value.checked_at) && rows.length <= a.coverage.eligible_count,
    );
    for (const row of rows)
      if (row.state_valid_until) {
        requireValue(ticks(row.state_valid_until) <= ticks(a.valid_until));
        if (row.quote)
          requireValue(ticks(row.state_valid_until) <= ticks(row.quote.snapshot_expires_at));
        if (row.state === 'entry_condition_met' || row.state === 'watch')
          requireValue(
            row.quote !== null &&
              ticks(row.state_valid_until) <= ticks(row.quote.fresh_until) &&
              ticks(row.quote.received_at) <= ticks(value.checked_at) &&
              ticks(value.checked_at) < ticks(row.state_valid_until),
          );
      }
  }
  return value as unknown as Opportunities;
}
export function parseOpportunityHistory(value: unknown): OpportunityHistory {
  object(value, 'contract checked_at items has_more');
  requireValue(value.contract === 'opportunities-history/v1');
  clock(value.checked_at);
  requireValue(
    typeof value.has_more === 'boolean' && Array.isArray(value.items) && value.items.length <= 20,
  );
  value.items.forEach((v) => analysis(v, true));
  requireValue(
    new Set(value.items.map((v) => (v as OpportunityAnalysis).id)).size === value.items.length,
  );
  return value as unknown as OpportunityHistory;
}
