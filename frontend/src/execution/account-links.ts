import { clearStrategyFocus, validStrategyInstrument } from '../strategies/strategy-links';
import type { AccountScope } from './accounts-api';

/** A read destination, never evidence of account access or transaction permission. */
export type AccountTarget = {
  accountId: string;
  scope: AccountScope;
  instrumentId: string;
  releaseId: string;
  includeArchived: boolean;
  origin?: 'creation';
};
export const ACCOUNT_LOCATION_EVENT = 'laicai:account-location';
export type AccountDestination =
  | ({ kind: 'account' } & AccountTarget)
  | { kind: 'none' | 'invalid' };

const prefix = 'account_';
const focusKeys = ['account_release', 'account_instrument', 'account_from'];
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function parseAccountTarget(search: string): AccountDestination {
  const params = new URLSearchParams(search);
  const requested = [...params.keys()].filter((key) => key.startsWith(prefix));
  if (!requested.length) return { kind: 'none' };
  const invalid: AccountDestination = { kind: 'invalid' };
  if (
    requested.some((key) => !focusKeys.includes(key)) ||
    !['page', 'account', 'simulation_scope', ...focusKeys].every(
      (key) => params.getAll(key).length === 1,
    ) ||
    params.get('page') !== 'simulation' ||
    !['market', 'creation'].includes(params.get('account_from') ?? '') ||
    params.getAll('include_archived').length > 1 ||
    (params.has('include_archived') && !['0', '1'].includes(params.get('include_archived') ?? ''))
  )
    return invalid;

  // Strategy destinations may retain these references for their return trip,
  // but a simulation destination cannot also request a second focus type.
  const withoutStrategy = new URLSearchParams(params);
  clearStrategyFocus(withoutStrategy);
  if (withoutStrategy.toString() !== params.toString()) return invalid;

  const accountId = params.get('account')!;
  const releaseId = params.get('account_release')!;
  const instrumentId = params.get('account_instrument')!;
  const scope = params.get('simulation_scope');
  if (
    !uuid.test(accountId) ||
    !uuid.test(releaseId) ||
    (scope !== 'real' && scope !== 'fixture') ||
    !validStrategyInstrument(instrumentId) ||
    (scope === 'fixture') !== instrumentId.startsWith('TEST:')
  )
    return invalid;
  return {
    kind: 'account',
    accountId,
    scope,
    instrumentId,
    releaseId,
    includeArchived: params.get('include_archived') === '1',
    ...(params.get('account_from') === 'creation' ? { origin: 'creation' as const } : {}),
  };
}

/** Drop only the expected-binding focus, retaining an explicit account choice. */
export function clearAccountFocus(params: URLSearchParams) {
  for (const key of [...params.keys()]) if (key.startsWith(prefix)) params.delete(key);
}

export function accountTargetUrl(target: AccountTarget, baseHref = window.location.href) {
  const url = new URL(baseHref);
  clearStrategyFocus(url.searchParams);
  clearAccountFocus(url.searchParams);
  for (const key of ['account', 'simulation_scope', 'include_archived', 'accounts_context'])
    url.searchParams.delete(key);
  url.searchParams.set('page', 'simulation');
  url.searchParams.set('account', target.accountId);
  url.searchParams.set('simulation_scope', target.scope);
  url.searchParams.set('account_release', target.releaseId);
  url.searchParams.set('account_instrument', target.instrumentId);
  url.searchParams.set('account_from', target.origin ?? 'market');
  if (target.includeArchived) url.searchParams.set('include_archived', '1');
  url.hash = '';
  return `${url.pathname}${url.search}`;
}
