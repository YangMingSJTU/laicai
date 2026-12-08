/** Closed synthetic DTO transport. It never grants a source or starts a Worker. */
import { creationFixture, creationResponse } from '../src/execution/creation.test-support';
import { accountFixture, accountService } from '../src/execution/accounts.test-support';
import { benchmarkReport } from '../src/execution/benchmark-test-support';
import { decisionHistory } from '../src/execution/decisions.test-support';
import type { CreationCommand } from '../src/execution/creation-api';

export const CAPITAL_INPUT = '999999999999.990000';
export const CAPITAL_DISPLAY = '999,999,999,999.99';
export type CreationScenario = 'created' | 'unknown' | 'real-blocked';
const exact = (value: unknown, names: string[]): value is Record<string, unknown> =>
  !!value &&
  typeof value === 'object' &&
  !Array.isArray(value) &&
  Object.keys(value).length === names.length &&
  names.every((name) => Object.hasOwn(value, name));
export function exactQuery(url: URL, values: Record<string, string>) {
  return (
    [...url.searchParams].length === Object.keys(values).length &&
    Object.entries(values).every(
      ([key, value]) =>
        url.searchParams.getAll(key).length === 1 && url.searchParams.get(key) === value,
    )
  );
}
export function creationScenario(scenario: CreationScenario) {
  const scope = scenario === 'real-blocked' ? 'real' : 'fixture';
  const f = creationFixture(scope, scope === 'fixture');
  f.request.initial_cash = CAPITAL_INPUT;
  f.check.request = structuredClone(f.request);
  f.command = { ...f.command, ...f.request };
  f.created.initial_cash = '999999999999.99';
  if (scope === 'real') f.check.reasons = [{ category: 'scope', code: 'REAL_SIMULATION_DISABLED' }];
  const account = accountFixture(f.created.id);
  Object.assign(account, {
    name: f.created.name,
    release_id: f.release.id,
    instrument_id: f.created.instrument_id,
    strategy_release: structuredClone(f.check.release),
    data_mode: scope,
    desired_state: 'created',
    revision: 0,
    order_count: 0,
    initial_cash: f.created.initial_cash,
    cash: f.created.initial_cash,
    available_cash: f.created.initial_cash,
    frozen_cash: '0',
    fees: '0',
    orders: [],
    positions: [],
    events: [],
    source_context: [],
    decision_schedule: null,
    created_at: f.created.created_at,
    processed_at: f.created.created_at,
    checked_at: f.created.created_at,
    binding_hash: f.created.binding_hash,
    rules: f.check.execution?.rules ?? account.rules,
  });
  const benchmark = benchmarkReport(account);
  benchmark.checked_at = account.checked_at;
  if (benchmark.status !== 'linked') throw new Error('SYNTHETIC_PAIR_REQUIRED');
  benchmark.pair.id = f.created.pair_id;
  benchmark.pair.created_at = account.created_at;
  benchmark.pair.plan = null;
  Object.assign(benchmark.pair.account, {
    id: f.created.benchmark_account_id,
    revision: 0,
    initial_cash: account.initial_cash,
    cash: account.initial_cash,
    available_cash: account.initial_cash,
    frozen_cash: '0',
    fees: '0',
    orders: [],
    positions: [],
    corporate: { receivables: '0', payables: '0', net_dividend_paid: '0', dividend_tax_paid: '0' },
  });
  const service = accountService([]);
  const commands: CreationCommand[] = [];
  let lookups = 0;
  const publish = () => {
    if (!service.state.items.length) service.state.items.push(account);
  };
  const decisions = decisionHistory(account, []);
  decisions.checked_at = account.checked_at;
  decisions.watermarks.last_fact_id = null;
  const handle = async (url: URL, method: string, raw: string | null): Promise<Response | null> => {
    if (method === 'GET') {
      if (url.pathname === '/api/v1/strategies/drafts' && exactQuery(url, {}))
        return creationResponse({ items: [f.draft] });
      if (
        url.pathname === '/api/v1/strategies/releases' &&
        exactQuery(url, { draft_id: f.draft.id, include_archived: 'false' })
      )
        return creationResponse({ items: [f.release] });
      if (
        url.pathname === '/api/v1/simulations/accounts' &&
        exactQuery(url, { scope, include_archived: 'false', limit: '50' })
      )
        return service.fetch(url.href);
      if (
        url.pathname === `/api/v1/simulations/accounts/${account.id}` &&
        exactQuery(url, { scope }) &&
        service.state.items.length
      )
        return creationResponse(account);
      if (
        url.pathname === `/api/v1/simulations/accounts/${account.id}/benchmark` &&
        exactQuery(url, { scope }) &&
        service.state.items.length
      )
        return creationResponse(benchmark);
      const reads: Record<string, Record<string, string>> = {
        'corporate-actions': { scope },
        decisions: { scope, limit: '10' },
        'valuation-reports': { scope, limit: '20' },
      };
      for (const [suffix, query] of Object.entries(reads))
        if (
          url.pathname === `/api/v1/simulations/accounts/${account.id}/${suffix}` &&
          exactQuery(url, query) &&
          service.state.items.length
        )
          return suffix === 'decisions' ? creationResponse(decisions) : service.fetch(url.href);
      const original = commands[0];
      if (
        original &&
        url.pathname === `/api/v1/simulations/creation-commands/${original.idempotency_key}` &&
        exactQuery(url, { scope: original.scope, release_id: original.release_id })
      ) {
        lookups += 1;
        const found = lookups > 1;
        if (found) publish();
        return creationResponse({
          contract: 'simulation-creation-command/v1',
          idempotency_key: original.idempotency_key,
          scope: original.scope,
          release_id: original.release_id,
          status: found ? 'created' : 'not_found',
          request: found ? f.request : null,
          result: found ? f.created : null,
        });
      }
      return null;
    }
    if (method !== 'POST' || !exactQuery(url, {}) || raw === null) return null;
    const body: unknown = JSON.parse(raw);
    const fields = ['scope', 'release_id', 'name', 'initial_cash', 'execution_profile_id'];
    if (
      url.pathname === '/api/v1/simulations/creation-check' &&
      exact(body, fields) &&
      fields.every((key) => body[key] === f.request[key as keyof typeof f.request])
    )
      return creationResponse(f.check);
    if (
      url.pathname === '/api/v1/simulations' &&
      scope === 'fixture' &&
      exact(body, [...fields, 'check_id', 'idempotency_key', 'confirmed']) &&
      fields.every((key) => body[key] === f.request[key as keyof typeof f.request]) &&
      body.confirmed === true &&
      body.check_id === f.check.check_id &&
      typeof body.idempotency_key === 'string' &&
      /^[0-9a-f-]{36}$/.test(body.idempotency_key)
    ) {
      commands.push(structuredClone(body) as unknown as CreationCommand);
      if (scenario === 'unknown')
        return creationResponse({ detail: { code: 'SIMULATION_CREATION_UNCONFIRMED' } }, 503);
      publish();
      return creationResponse(f.created, 201);
    }
    return null;
  };
  return { ...f, account, benchmark, commands, handle, lookupCount: () => lookups };
}
