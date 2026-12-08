import { describe, expect, it } from 'vitest';
import { strategyOverviewScope } from './overview-scope';

describe('explicit strategy overview scope', () => {
  it.each(['', '?page=strategies', '?page=strategies&mode=demo', '?release_scope=fixture'])(
    'defaults to real without an explicit overview scope: %s',
    (search) => expect(strategyOverviewScope(search)).toBe('real'),
  );
  it.each(['real', 'fixture'] as const)('accepts one explicit %s scope', (scope) => {
    expect(strategyOverviewScope(`?page=strategies&strategy_scope=${scope}`)).toBe(scope);
  });
  it.each([
    '?strategy_scope=fixture',
    '?page=market&strategy_scope=fixture',
    '?page=strategies&page=strategies&strategy_scope=fixture',
    '?page=strategies&strategy_scope=fixture&strategy_scope=fixture',
    '?page=strategies&strategy_scope=real&strategy_scope=fixture',
    '?page=strategies&strategy_scope=',
    '?page=strategies&strategy_scope=demo',
    '?page=strategies&strategy_scope=FIXTURE',
  ])('rejects ambiguous scope without falling back to real: %s', (search) => {
    expect(strategyOverviewScope(search)).toBeNull();
  });
});
