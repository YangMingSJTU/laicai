import { useMemo, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  getMarketSummaries,
  MarketSummariesApiError,
  marketSummariesKey,
} from './market-summaries-api';

function expiryStore(deadline: number | undefined) {
  let expired = deadline !== undefined && performance.now() >= deadline;
  return {
    getSnapshot: () => {
      expired ||= deadline !== undefined && performance.now() >= deadline;
      return expired;
    },
    getServerSnapshot: () => deadline !== undefined,
    subscribe(notify: () => void) {
      if (deadline === undefined) return () => {};
      let active = true,
        timer: ReturnType<typeof setTimeout> | undefined;
      const check = () => {
        if (!active) return;
        const remaining = deadline - performance.now();
        if (remaining <= 0) {
          if (!expired) {
            expired = true;
            notify();
          }
        } else timer = setTimeout(check, Math.ceil(remaining));
      };
      check();
      return () => {
        active = false;
        clearTimeout(timer);
      };
    },
  };
}

/** A directory-only query. It never supplies selected-instrument detail caches. */
export function useMarketSummaries(enabled = true) {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: marketSummariesKey,
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getMarketSummaries(signal);
      } catch (error) {
        if (
          !signal.aborted &&
          error instanceof MarketSummariesApiError &&
          (error.status === 403 || error.code === 'INVALID_RESPONSE')
        )
          for (const cached of client.getQueryCache().findAll({ queryKey: marketSummariesKey })) {
            if (JSON.stringify(cached.queryKey) !== JSON.stringify(queryKey))
              void cached.cancel({ silent: true, revert: false });
            cached.setState({ data: undefined, dataUpdatedAt: 0 });
          }
        throw error;
      }
    },
    enabled,
    subscribed: enabled,
    retry: false,
    staleTime: (current) => current.state.data?.freshForMs ?? 0,
    refetchOnWindowFocus: false,
    refetchInterval: false,
    structuralSharing: false,
  });
  const store = useMemo(
    () => expiryStore(query.data?.expiresAtMonotonic),
    [query.data?.expiresAtMonotonic],
  );
  const expired = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  const current = enabled && Boolean(query.data) && !expired && !query.isError && !query.isFetching;
  return {
    query,
    expired,
    current,
    snapshot: query.data?.response,
    response: current ? query.data?.response : undefined,
  };
}
