import type { AccountDetail } from './accounts-api';
import type { DecisionHistory, DecisionRecord } from './decisions-api';
export function decisionRecord(
  index = 0,
  kind: 'submitted' | 'no_trade' = 'no_trade',
): DecisionRecord {
  const at = new Date(Date.UTC(2026, 8, 20 - index, 8)).toISOString();
  const consumed = new Date(Date.parse(at) + 60_000).toISOString();
  const id = (1000 + index).toString(16).padStart(64, '0');
  return {
    id,
    kind,
    decision_close: at,
    processed_at: consumed,
    window_id: (2000 + index).toString(16).padStart(64, '0'),
    order_id: kind === 'submitted' ? `fixture-order-${index}` : null,
    reason_code: kind === 'no_trade' ? 'TARGET_ALREADY_MET' : null,
    account_revision: 3,
    source: {
      snapshot_id: '1'.repeat(64),
      calendar_id: '2'.repeat(64),
      observation_id: (4000 + index).toString(16).padStart(64, '0'),
      source_observed_at: at,
      decision_generated_at: at,
      input_cutoff: at,
      target_weight: '0',
      registered_observation: {
        id: (3000 + index).toString(16).padStart(64, '0'),
        run_id: '00000000-0000-4000-8000-000000000017',
        attempt: 1,
        instance_revision: 1,
        input_hash: '3'.repeat(64),
        result_hash: '4'.repeat(64),
        contract_hash: '5'.repeat(64),
        generated_at: at,
        recorded_at: at,
        valid_until: new Date(Date.parse(consumed) + 60_000).toISOString(),
      },
    },
  };
}
export function decisionHistory(
  account: AccountDetail,
  items: DecisionRecord[] = [],
): DecisionHistory {
  const scheduled = account.decision_schedule;
  return {
    account_id: account.id,
    data_mode: 'fixture',
    currency: account.currency,
    binding_hash: account.binding_hash,
    checked_at: '2026-09-20T12:00:00Z',
    context: 'fixture-decision-context',
    watermarks: {
      account_revision: account.revision ?? 0,
      last_fact_id: 'a'.repeat(64),
      state_hash: account.state_hash,
      receipt_sequence: items.filter((item) => item.kind === 'no_trade').length,
    },
    current_schedule: scheduled
      ? {
          ...scheduled,
          id: 'c'.repeat(64),
          epoch: 'e'.repeat(64),
          execution_closes_at: new Date(
            Date.parse(scheduled.opens_at) + 6 * 60 * 60_000,
          ).toISOString(),
        }
      : null,
    items,
    next_cursor: null,
    limitations: ['TEST 合成工程验收，不代表真实证券模拟已开放。'],
  };
}
