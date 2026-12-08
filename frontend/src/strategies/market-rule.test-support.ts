// Synthetic closed HTTP response only; never imported by the application.
import type { MarketRule, MarketRuleTarget } from './market-rule-api';
export const MARKET_RULE_TARGET: MarketRuleTarget = {
  instrumentId: 'TEST:SNAPSHOT',
  scope: 'fixture',
  context: `v1:${'a'.repeat(64)}:${'b'.repeat(64)}:7`,
};
export function marketRuleFixture(target = MARKET_RULE_TARGET): MarketRule {
  const fields = target.context?.split(':');
  const observationId = fields?.[2] === 'none' ? null : fields?.[2];
  return {
    contract: 'fixed-market-strategy/v1',
    id: 'ma-5-20',
    strategy_version_id: 'ma-5-20/v1',
    instrument_id: target.instrumentId,
    data_mode: target.scope,
    state: target.context === undefined ? 'rules_only' : 'observed',
    view_context: fields
      ? {
          id: target.context!,
          instrument_id: target.instrumentId,
          snapshot_id: fields[1],
          quote_cutoff: '2026-10-09T09:30:00Z',
          strategy_result_id: observationId ?? null,
        }
      : null,
    observation: observationId
      ? {
          id: observationId,
          strategy_version_id: 'ma-5-20/v1',
          kind: 'initialization',
          status: 'neutral',
          reason_code: null,
          decision_date: '2026-10-09',
          observed_at: '2026-10-11T03:00:00.000001Z',
          ma5: '4.4078',
          ma20: '4.54055',
          snapshot_id: 'c'.repeat(64),
          input_hash: 'd'.repeat(64),
          run_id: '11111111-1111-4111-8111-111111111111',
          attempt: 1,
          revises_id: null,
        }
      : null,
    parameters: { fast_period: 5, slow_period: 20 },
    price_basis: 'unadjusted',
    rule: 'MA5 > MA20 为偏多，否则中性；仅使用连续、已完成日线。',
    output_type: 'trend_observation',
    limitations: ['不复权价格可能受除权除息影响', '不是交易信号或收益预测'],
  };
}
