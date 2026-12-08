import { apiFetch } from '../platform/api-fetch';
import type { PublishedObservation, ViewContext } from '../market/api';
import { validMarketStrategyContext, validStrategyInstrument } from './strategy-links';

export type MarketRuleTarget = {
  instrumentId: string;
  scope: 'real' | 'fixture';
  context?: string;
};
export type MarketRule = {
  contract: 'fixed-market-strategy/v1';
  id: 'ma-5-20';
  strategy_version_id: 'ma-5-20/v1';
  instrument_id: string;
  data_mode: 'real' | 'fixture';
  state: 'rules_only' | 'observed';
  view_context: ViewContext | null;
  observation: PublishedObservation | null;
  parameters: { fast_period: 5; slow_period: 20 };
  price_basis: 'unadjusted';
  rule: string;
  output_type: 'trend_observation';
  limitations: string[];
};
export class MarketRuleError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(code);
  }
}
function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function keys(value: unknown, expected: string[]): value is Record<string, unknown> {
  return (
    object(value) &&
    Object.keys(value).length === expected.length &&
    expected.every((k) => k in value)
  );
}
const hash = (value: unknown): value is string =>
  typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const runId = (value: unknown) =>
  typeof value === 'string' && /^[A-Za-z0-9_.:-]{1,64}$/.test(value);
const text = (value: unknown, max = 1000): value is string =>
  typeof value === 'string' && value.length > 0 && value.length <= max;
const date = (value: unknown): value is string =>
  typeof value === 'string' &&
  /^\d{4}-\d{2}-\d{2}$/.test(value) &&
  Number.isFinite(Date.parse(value)) &&
  new Date(value).toISOString().slice(0, 10) === value;
function utc(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString().slice(0, 19) === value.slice(0, 19)
  );
}
const positive = (value: unknown) =>
  typeof value === 'string' &&
  value.length <= 64 &&
  /^\d+(?:\.\d+)?$/.test(value) &&
  Number.isFinite(Number(value)) &&
  Number(value) > 0;
function observation(value: unknown): value is PublishedObservation {
  return (
    keys(value, [
      'id',
      'strategy_version_id',
      'kind',
      'status',
      'reason_code',
      'decision_date',
      'observed_at',
      'ma5',
      'ma20',
      'snapshot_id',
      'input_hash',
      'run_id',
      'attempt',
      'revises_id',
    ]) &&
    hash(value.id) &&
    value.strategy_version_id === 'ma-5-20/v1' &&
    ['formal', 'initialization'].includes(String(value.kind)) &&
    ['bullish', 'neutral'].includes(String(value.status)) &&
    (value.reason_code === null ||
      (typeof value.reason_code === 'string' && /^[A-Z0-9_]{1,80}$/.test(value.reason_code))) &&
    date(value.decision_date) &&
    utc(value.observed_at) &&
    positive(value.ma5) &&
    positive(value.ma20) &&
    hash(value.snapshot_id) &&
    hash(value.input_hash) &&
    runId(value.run_id) &&
    Number.isSafeInteger(value.attempt) &&
    Number(value.attempt) > 0 &&
    (value.revises_id === null || hash(value.revises_id))
  );
}
export function parseMarketRule(value: unknown, target: MarketRuleTarget): MarketRule {
  const fail = () => {
    throw new MarketRuleError(200, 'INVALID_RESPONSE');
  };
  if (
    !keys(value, [
      'contract',
      'id',
      'strategy_version_id',
      'instrument_id',
      'data_mode',
      'state',
      'view_context',
      'observation',
      'parameters',
      'price_basis',
      'rule',
      'output_type',
      'limitations',
    ]) ||
    value.contract !== 'fixed-market-strategy/v1' ||
    value.id !== 'ma-5-20' ||
    value.strategy_version_id !== 'ma-5-20/v1' ||
    !validStrategyInstrument(target.instrumentId) ||
    value.instrument_id !== target.instrumentId ||
    !['real', 'fixture'].includes(target.scope) ||
    value.data_mode !== target.scope ||
    (target.scope === 'real' && target.instrumentId.startsWith('TEST:')) ||
    (target.scope === 'fixture' &&
      target.context !== undefined &&
      !target.instrumentId.startsWith('TEST:')) ||
    !keys(value.parameters, ['fast_period', 'slow_period']) ||
    value.parameters.fast_period !== 5 ||
    value.parameters.slow_period !== 20 ||
    value.price_basis !== 'unadjusted' ||
    value.output_type !== 'trend_observation' ||
    !text(value.rule) ||
    !Array.isArray(value.limitations) ||
    !value.limitations.length ||
    value.limitations.length > 10 ||
    !value.limitations.every((item) => text(item, 500))
  )
    return fail();
  if (target.context === undefined) {
    if (value.state !== 'rules_only' || value.view_context !== null || value.observation !== null)
      return fail();
  } else {
    const context = value.view_context;
    if (
      !validMarketStrategyContext(target.context) ||
      value.state !== 'observed' ||
      !keys(context, [
        'id',
        'instrument_id',
        'snapshot_id',
        'quote_cutoff',
        'strategy_result_id',
      ]) ||
      context.id !== target.context ||
      context.instrument_id !== target.instrumentId ||
      !hash(context.snapshot_id) ||
      !utc(context.quote_cutoff) ||
      (context.strategy_result_id !== null && !hash(context.strategy_result_id))
    )
      return fail();
    const fields = target.context.split(':');
    if (
      context.snapshot_id !== fields[1] ||
      (context.strategy_result_id ?? 'none') !== fields[2] ||
      (value.observation === null
        ? context.strategy_result_id !== null
        : !observation(value.observation) || value.observation.id !== context.strategy_result_id)
    )
      return fail();
  }
  return value as MarketRule;
}
export async function getMarketRule(
  target: MarketRuleTarget,
  signal?: AbortSignal,
): Promise<MarketRule> {
  if (
    !validStrategyInstrument(target.instrumentId) ||
    !['real', 'fixture'].includes(target.scope) ||
    (target.scope === 'real' && target.instrumentId.startsWith('TEST:')) ||
    (target.scope === 'fixture' &&
      target.context !== undefined &&
      !target.instrumentId.startsWith('TEST:')) ||
    (target.context !== undefined && !validMarketStrategyContext(target.context))
  )
    throw new MarketRuleError(400, 'INVALID_TARGET');
  const params = new URLSearchParams({
    instrument_id: target.instrumentId,
    data_mode: target.scope,
  });
  if (target.context !== undefined) params.set('context', target.context);
  let response: Response;
  try {
    response = await apiFetch(`/api/v1/strategies/ma-5-20?${params}`, {
      signal,
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    });
  } catch {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    throw new MarketRuleError(0, 'CONNECTION_FAILED');
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  if (!response.ok) throw new MarketRuleError(response.status, 'REQUEST_FAILED');
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    throw new MarketRuleError(200, 'INVALID_RESPONSE');
  }
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  return parseMarketRule(value, target);
}
