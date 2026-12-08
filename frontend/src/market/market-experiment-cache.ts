import type { QueryClient } from '@tanstack/react-query';
import type { AccountScope } from '../execution/accounts-api';
import type { MarketExperimentApiError } from './market-experiment-api';

export const marketExperimentKey = (scope: AccountScope, instrumentId: string) =>
  ['service', 'market-experiment', scope, instrumentId] as const;

/** Withdraw the whole family, including a hidden market page and late siblings. */
export function withdrawMarketExperiments(
  client: QueryClient,
  family: readonly unknown[],
  current: readonly unknown[],
  error: MarketExperimentApiError,
) {
  for (const query of client.getQueryCache().findAll({ queryKey: family })) {
    if (JSON.stringify(query.queryKey) !== JSON.stringify(current))
      void query.cancel({ silent: true, revert: false });
    query.setState({ data: undefined, error, status: 'error', fetchStatus: 'idle' });
  }
}
