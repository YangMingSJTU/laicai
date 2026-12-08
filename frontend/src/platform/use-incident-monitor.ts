import { useMemo, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import type { AlertScope } from './alerts-api';
import { getIncidentMonitor, monitorWithdrawn } from './incident-monitor-api';

export function withdrawMonitorReads(
  client: QueryClient,
  scope: AlertScope,
  error: unknown,
  options: { currentQueryKey?: readonly unknown[] } = {},
) {
  if (!monitorWithdrawn(error)) return;
  // This namespace does not contain tasks, fixed history, timelines or ACKs.
  for (const query of client
    .getQueryCache()
    .findAll({ queryKey: ['service', 'incident-monitor', scope] })) {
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
function expiry(deadline: number | undefined) {
  let initialized = false,
    expired = false;
  return {
    getSnapshot() {
      if (!initialized) {
        expired = deadline !== undefined && performance.now() >= deadline;
        initialized = true;
      }
      return expired;
    },
    getServerSnapshot: () => deadline !== undefined,
    subscribe(notify: () => void) {
      if (deadline === undefined) return () => {};
      let active = true,
        timer: ReturnType<typeof setTimeout> | undefined;
      function check() {
        if (!active) return;
        const remaining = deadline! - performance.now(),
          next = remaining <= 0;
        if (!initialized || next !== expired) {
          initialized = true;
          expired = next;
          notify();
        }
        if (!next) timer = setTimeout(check, Math.ceil(remaining));
      }
      check();
      return () => {
        active = false;
        clearTimeout(timer);
      };
    },
  };
}
export function useIncidentMonitor(scope: AlertScope) {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ['service', 'incident-monitor', scope],
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getIncidentMonitor(scope, signal);
      } catch (error) {
        if (!signal.aborted)
          withdrawMonitorReads(client, scope, error, { currentQueryKey: queryKey });
        throw error;
      }
    },
    retry: false,
    staleTime: 0,
    refetchInterval: 60_000,
    refetchOnWindowFocus: 'always',
    structuralSharing: false,
  });
  const deadline = query.data?.expiresAtMonotonic;
  const store = useMemo(() => expiry(deadline), [deadline]);
  const expired = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  const response = !query.isError && !expired ? query.data?.response : undefined;
  const pending = !query.data && !query.isError;
  const attention =
    pending ||
    query.isError ||
    expired ||
    (!!response &&
      ['delivery_pending', 'source_unavailable', 'busy', 'failed', 'late', 'stopped'].includes(
        response.state,
      ));
  return { query, response, expired, pending, attention };
}
