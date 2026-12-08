import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { FUND_PROFILE_ID, FundProfileApiError, fundProfileKey } from './fund-profile-api';
import {
  FundProfileRefreshApiError,
  fundProfileRefreshKey,
  getFundProfileRefresh,
} from './fund-profile-refresh-api';

function expiryStore(deadline: number | undefined) {
  let initialized = false,
    expired = false;
  return {
    getSnapshot() {
      expired ||= deadline !== undefined && performance.now() >= deadline;
      initialized = true;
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
export function useFundProfileRefresh(id: string, disabled = false) {
  const client = useQueryClient(),
    family = useMemo(() => fundProfileRefreshKey(id), [id]);
  const query = useQuery({
    queryKey: family,
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getFundProfileRefresh(id, signal);
      } catch (error) {
        if (
          !signal.aborted &&
          error instanceof FundProfileRefreshApiError &&
          error.status === 403
        ) {
          const withdrawn = new FundProfileApiError('UNAVAILABLE', 403);
          for (const cached of client.getQueryCache().findAll({ queryKey: fundProfileKey(id) })) {
            void cached.cancel({ silent: true, revert: false });
            cached.setState({
              data: undefined,
              dataUpdatedAt: 0,
              error: withdrawn,
              status: 'error',
              fetchStatus: 'idle',
            });
          }
        }
        if (
          !signal.aborted &&
          error instanceof FundProfileRefreshApiError &&
          (error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE')
        ) {
          for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
            if (JSON.stringify(cached.queryKey) !== JSON.stringify(queryKey))
              void cached.cancel({ silent: true, revert: false });
            cached.setState({
              data: undefined,
              dataUpdatedAt: 0,
              error,
              status: 'error',
              fetchStatus: 'idle',
            });
          }
        }
        throw error;
      }
    },
    enabled: !disabled && id === FUND_PROFILE_ID,
    retry: false,
    staleTime: 0,
    refetchInterval: 60_000,
    refetchOnWindowFocus: 'always',
    structuralSharing: false,
  });
  const store = useMemo(
    () => expiryStore(query.data?.expiresAtMonotonic),
    [query.data?.expiresAtMonotonic],
  );
  const expired = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  useEffect(() => {
    if (!disabled) return;
    for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({ data: undefined, dataUpdatedAt: 0 });
    }
  }, [client, disabled, family]);
  return {
    query,
    expired,
    response: !disabled && !query.isError && !expired ? query.data?.response : undefined,
  };
}
