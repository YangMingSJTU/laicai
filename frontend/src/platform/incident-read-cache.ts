import type { QueryClient } from '@tanstack/react-query';
import type { AlertScope } from './alerts-api';
import { incidentWithdrawn } from './incident-api';

// An unavailable read never restores authority withdrawn by a previous response.
// Keep the refusal in active observers and inactive caches, not only local state.
export function withdrawIncidentReads(
  client: QueryClient,
  scope: AlertScope,
  error: unknown,
  options: { incidentId?: string; currentQueryKey?: readonly unknown[] } = {},
) {
  if (!incidentWithdrawn(error)) return;
  const prefixes = options.incidentId
    ? [['service', 'incident-timeline', scope, options.incidentId]]
    : [
        ['service', 'incident-history', scope],
        ['service', 'incident-timeline', scope],
      ];
  for (const prefix of prefixes)
    for (const query of client.getQueryCache().findAll({ queryKey: prefix })) {
      // Do not revert an in-flight GET to its earlier private data. This never
      // cancels a POST; acknowledgements are not React Query reads.
      const current = options.currentQueryKey;
      if (
        !current ||
        query.queryKey.length !== current.length ||
        query.queryKey.some((key, index) => key !== current[index])
      )
        void query.cancel({ silent: true, revert: false });
      query.setState({
        data: undefined,
        dataUpdatedAt: 0,
        status: 'error',
        error: error as Error,
        fetchStatus: 'idle',
      });
    }
}
