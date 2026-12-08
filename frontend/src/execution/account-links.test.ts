import { describe, expect, it } from 'vitest';
import {
  accountTargetUrl,
  clearAccountFocus,
  parseAccountTarget,
  type AccountTarget,
} from './account-links';

const base = 'http://127.0.0.1:5173/';
const fixture: AccountTarget = {
  accountId: '11111111-1111-4111-8111-111111111111',
  releaseId: '22222222-2222-4222-8222-222222222222',
  instrumentId: 'TEST:ACCOUNT',
  scope: 'fixture',
  includeArchived: false,
};
const real: AccountTarget = { ...fixture, scope: 'real', instrumentId: 'XSHG:510300' };
const search = (target = fixture) => new URL(accountTargetUrl(target, base), base).search;
const change = (key: string, value: string | null, original = search()) => {
  const params = new URLSearchParams(original);
  if (value === null) params.delete(key);
  else params.set(key, value);
  return `?${params}`;
};

describe('exact market-to-account destinations', () => {
  it.each([fixture, real])('roundtrips a distinct creation destination in $scope', (target) => {
    const created = { ...target, origin: 'creation' as const };
    const url = new URL(accountTargetUrl(created, base), base);
    expect(url.searchParams.get('account_from')).toBe('creation');
    expect(parseAccountTarget(url.search)).toEqual({ kind: 'account', ...created });
  });
  it('does not turn an unrecognized origin into a creation destination', () => {
    expect(parseAccountTarget(change('account_from', 'created'))).toEqual({ kind: 'invalid' });
  });
  it.each([fixture, real, { ...fixture, includeArchived: true }])(
    'roundtrips explicit $scope account and archive selection',
    (target) => expect(parseAccountTarget(search(target))).toEqual({ kind: 'account', ...target }),
  );
  it.each(['', '?page=market', '?page=simulation&account=old&simulation_scope=fixture'])(
    'does not invent a focus for %s',
    (value) => expect(parseAccountTarget(value)).toEqual({ kind: 'none' }),
  );
  it('accepts canonical explicit archive zero as false without making it mandatory', () => {
    expect(parseAccountTarget(change('include_archived', '0'))).toEqual({
      kind: 'account',
      ...fixture,
    });
    expect(new URLSearchParams(search()).has('include_archived')).toBe(false);
  });
  it.each([
    'page',
    'account',
    'simulation_scope',
    'account_release',
    'account_instrument',
    'account_from',
  ])('rejects a missing required %s', (key) =>
    expect(parseAccountTarget(change(key, null))).toEqual({ kind: 'invalid' }),
  );
  it.each([
    'page',
    'account',
    'simulation_scope',
    'account_release',
    'account_instrument',
    'account_from',
    'include_archived',
  ])('rejects a duplicate %s even when both values match', (key) => {
    const params = new URLSearchParams(search());
    params.append(key, params.get(key) ?? '0');
    if (key === 'include_archived') params.append(key, '0');
    expect(parseAccountTarget(`?${params}`)).toEqual({ kind: 'invalid' });
  });
  it.each([
    ['page', 'market'],
    ['page', 'strategies'],
    ['account', 'other-account'],
    ['account', '11111111-1111-4111-8111-11111111111A'],
    ['account_release', 'latest'],
    ['account_release', '22222222-2222-4222-8222-22222222222A'],
    ['account_instrument', ''],
    ['account_instrument', 'TEST:../../private'],
    ['account_instrument', 'XSHG:510300'],
    ['simulation_scope', 'real'],
    ['simulation_scope', 'demo'],
    ['simulation_scope', ''],
    ['account_from', 'simulation'],
    ['account_from', 'https://external.invalid'],
    ['include_archived', 'true'],
    ['include_archived', '01'],
    ['include_archived', ''],
    ['include_archived', '-1'],
  ])('rejects malformed identity or option %s=%s', (key, value) =>
    expect(parseAccountTarget(change(key, value))).toEqual({ kind: 'invalid' }),
  );
  it.each([
    'release=old',
    'release_scope=fixture',
    'strategy_from=market',
    'market_strategy=ma-5-20',
    'prediction_release=old',
    'prediction_mode=real',
    'account_unrecognized=value',
  ])('rejects mixed or unknown focus %s', (extra) =>
    expect(parseAccountTarget(`${search()}&${extra}`)).toEqual({ kind: 'invalid' }),
  );
  it('does not accept a TEST instrument in real scope', () => {
    expect(parseAccountTarget(change('account_instrument', 'TEST:ACCOUNT', search(real)))).toEqual({
      kind: 'invalid',
    });
  });
  it('recognizes unknown account-prefixed fields as invalid rather than ordinary navigation', () => {
    expect(parseAccountTarget('?page=simulation&account_future=1')).toEqual({ kind: 'invalid' });
    expect(parseAccountTarget('?page=simulation&accounts_context=fixed')).toEqual({ kind: 'none' });
  });
  it('replaces stale account/list/strategy focus while preserving the entire original market selection', () => {
    const market = new URLSearchParams({
      market_experiment_scope: 'fixture',
      market_experiment_instrument: 'TEST:ACCOUNT',
      market_experiment_account: fixture.accountId,
      market_experiment_release: fixture.releaseId,
      market_experiment_archived: 'true',
      market_experiment_report: 'a'.repeat(64),
      market_experiment_start: '2026-09-01T00:00:00.000001Z',
      market_experiment_end: '2026-10-01T00:00:00.000002Z',
    });
    const old = `${base}nested/?page=strategies&page=market&${market}&account=old&account=other&simulation_scope=real&include_archived=1&accounts_context=old-context&account_from=old&account_release=old&account_unknown=old&release=old&release_scope=real&release_instrument=XSHG:510300&strategy_from=market&market_strategy=ma-5-20&market_context=old&prediction_release=old#old-anchor`;
    const url = new URL(accountTargetUrl(fixture, old), old);
    expect(url.pathname).toBe('/nested/');
    expect(url.hash).toBe('');
    expect(parseAccountTarget(url.search)).toEqual({ kind: 'account', ...fixture });
    for (const [key, value] of market) expect(url.searchParams.getAll(key)).toEqual([value]);
    for (const key of [
      'accounts_context',
      'include_archived',
      'account_unknown',
      'release',
      'strategy_from',
      'market_strategy',
      'market_context',
      'prediction_release',
    ])
      expect(url.searchParams.has(key)).toBe(false);
  });
  it('clears only account focus, keeping explicit workspace and market return selection', () => {
    const params = new URLSearchParams(
      `${search({ ...fixture, includeArchived: true })}&accounts_context=fixed&market_experiment_report=${'a'.repeat(64)}&account_unknown=old`,
    );
    clearAccountFocus(params);
    expect(params.get('account')).toBe(fixture.accountId);
    expect(params.get('simulation_scope')).toBe('fixture');
    expect(params.get('include_archived')).toBe('1');
    expect(params.get('accounts_context')).toBe('fixed');
    expect(params.get('market_experiment_report')).toBe('a'.repeat(64));
    expect([...params.keys()].some((key) => key.startsWith('account_'))).toBe(false);
    expect(parseAccountTarget(`?${params}`)).toEqual({ kind: 'none' });
  });
});
