import { useMemo, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  getMarketAnalysisMarkers,
  MarketAnalysisMarkersApiError,
  marketAnalysisMarkersKey,
} from './analysis-markers-api';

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
export function useMarketAnalysisMarkers(enabled = true) {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: marketAnalysisMarkersKey,
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getMarketAnalysisMarkers(signal);
      } catch (error) {
        if (
          !signal.aborted &&
          error instanceof MarketAnalysisMarkersApiError &&
          (error.status === 403 || error.code === 'INVALID_RESPONSE')
        )
          for (const cached of client
            .getQueryCache()
            .findAll({ queryKey: marketAnalysisMarkersKey })) {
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
    response: current ? query.data?.response : undefined,
    snapshot: query.data?.response,
    current,
    expired,
  };
}
