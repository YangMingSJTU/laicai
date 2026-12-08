/** The TEST overview is opt-in, never inferred from demo mode or a release. */
export function strategyOverviewScope(search: string): 'real' | 'fixture' | null {
  const params = new URLSearchParams(search);
  if (!params.has('strategy_scope')) return 'real';
  const scope = params.get('strategy_scope');
  return params.getAll('page').length === 1 &&
    params.get('page') === 'strategies' &&
    params.getAll('strategy_scope').length === 1 &&
    (scope === 'real' || scope === 'fixture')
    ? scope
    : null;
}
