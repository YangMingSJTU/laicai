/** Closed synthetic wire fixtures only, never a runtime or permission source. */
import { draftFixture, releaseFixture } from '../strategies/strategy.test-support';
import { accountFixture } from './accounts.test-support';
import type { AccountScope } from './accounts-api';
import {
  EXECUTION_PROFILE,
  type CreationCheck,
  type CreationCommand,
  type CreationRequest,
  type CreatedExperiment,
} from './creation-api';

export function creationFixture(scope: AccountScope = 'fixture', ready = scope === 'fixture') {
  const draft = draftFixture();
  draft.config.instrument_ids = [scope === 'fixture' ? 'TEST:CREATION' : 'XSHG:510300'];
  const release = releaseFixture(draft);
  const request: CreationRequest = {
    scope,
    release_id: release.id,
    name: '独立趋势实验',
    initial_cash: '100000.00',
    execution_profile_id: EXECUTION_PROFILE,
  };
  const checked = new Date();
  const next = new Date(checked.getTime() + 86400000);
  const at = (ms: number) => new Date(next.getTime() + ms).toISOString();
  const check: CreationCheck = {
    contract: 'simulation-creation-check/v1',
    request: structuredClone(request),
    release: {
      id: release.id,
      version: release.version,
      algorithm_id: release.config.algorithm_id,
      published_at: release.published_at,
      config_hash: release.config_hash,
      code_hash: release.code_hash,
    },
    instrument: {
      id: release.config.instrument_ids[0],
      venue: scope === 'fixture' ? 'TEST' : 'XSHG',
      currency: 'CNY',
      timezone: 'Asia/Shanghai',
      data_mode: scope,
    },
    checked_at: checked.toISOString(),
    status: ready ? 'ready' : 'blocked',
    creation_allowed: ready,
    check_id: ready ? 'a'.repeat(64) : null,
    valid_until: ready ? new Date(checked.getTime() + 60000).toISOString() : null,
    execution: ready
      ? {
          id: EXECUTION_PROFILE,
          matching: 'next_open_eod',
          benchmark: 'independent_buy_and_hold',
          rules: { ...accountFixture().rules, max_order_quantity: '1000000' } as NonNullable<
            CreationCheck['execution']
          >['rules'],
          first_decision: {
            closes_at: at(0),
            window_start: at(1800000),
            window_end: at(3600000),
            opens_at: at(7200000),
            execution_closes_at: at(14400000),
          },
        }
      : null,
    reasons: ready ? [] : [{ category: 'source', code: 'REAL_SIMULATION_NOT_APPROVED' }],
    limitations: ['创建不启用、不提交订单；来源或交易规则不完整时继续阻断。'],
  };
  const command: CreationCommand = {
    ...request,
    check_id: 'a'.repeat(64),
    idempotency_key: '10000000-0000-4000-8000-000000000001',
    confirmed: true,
  };
  const created: CreatedExperiment = {
    contract: 'simulation-created/v1',
    id: '20000000-0000-4000-8000-000000000001',
    benchmark_account_id: '20000000-0000-4000-8000-000000000002',
    pair_id: 'b'.repeat(64),
    release_id: release.id,
    instrument_id: check.instrument.id,
    data_mode: scope,
    name: request.name,
    currency: 'CNY',
    initial_cash: '100000',
    created_at: checked.toISOString(),
    state: 'created',
    revision: 0,
    binding_hash: 'c'.repeat(64),
  };
  return { draft, release, request, check, command, created };
}
export function creationResponse(value: unknown, status = 200, extra: Record<string, string> = {}) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      ...extra,
    },
  });
}
