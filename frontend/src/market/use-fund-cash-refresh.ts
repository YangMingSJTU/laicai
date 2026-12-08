import { useId, useLayoutEffect, useMemo, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useOwnedMarketReader } from './market-query-reader';
import { FUND_CASH_YIELD_ID, FundCashYieldApiError, fundCashYieldKey } from './fund-cash-yield-api';
import {
  FundCashRefreshApiError,
  fundCashRefreshKey,
  getFundCashRefresh,
  parseFundCashRefresh,
} from './fund-cash-refresh-api';

const visible = () => document.visibilityState === 'visible';
const subscribeVisibility = (notify: () => void) => {
  document.addEventListener('visibilitychange', notify);
  return () => document.removeEventListener('visibilitychange', notify);
};
function expiryStore(deadline: number | undefined) {
  let expired = deadline === undefined;
  return {
    getSnapshot: () => (expired ||= deadline === undefined || performance.now() >= deadline),
    getServerSnapshot: () => true,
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

/** One private operational reader; GET never collects or refreshes price/rate facts. */
export function useFundCashRefresh(id: string, disabled = false) {
  const client = useQueryClient(),
    reader = useId();
  const family = useMemo(() => fundCashRefreshKey(id), [id]);
  const queryKey = useMemo(() => [...family, reader], [family, reader]);
  const isVisible = useSyncExternalStore(subscribeVisibility, visible, () => false);
  const enabled = !disabled && isVisible && id === FUND_CASH_YIELD_ID;
  useOwnedMarketReader(client, queryKey, enabled);
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal, queryKey: currentKey }) => {
      try {
        const reading = await getFundCashRefresh(id, signal);
        if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
        return reading;
      } catch (error) {
        // An old cancelled observer has no authority over a replacement reader.
        if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
        const failure =
          error instanceof FundCashRefreshApiError
            ? error
            : new FundCashRefreshApiError('UNAVAILABLE', 503);
        for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
          const own = JSON.stringify(cached.queryKey) === JSON.stringify(currentKey);
          if (!own && failure.status !== 403) continue;
          if (!own) void cached.cancel({ silent: true, revert: false });
          cached.setState({
            data: undefined,
            dataUpdatedAt: 0,
            error: failure,
            status: 'error',
            fetchStatus: 'idle',
          });
        }
        if (failure.status === 403) {
          const withdrawn = new FundCashYieldApiError('UNAVAILABLE', 403);
          for (const cached of client
            .getQueryCache()
            .findAll({ queryKey: fundCashYieldKey('real', id) })) {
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
        throw failure;
      }
    },
    enabled,
    retry: false,
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
    structuralSharing: false,
  });
  let invalid = false;
  if (query.data) {
    try {
      parseFundCashRefresh(query.data.response, id);
    } catch {
      invalid = true;
    }
  }
  useLayoutEffect(() => {
    if (!disabled && !invalid) return;
    const error = new FundCashRefreshApiError(
      invalid ? 'INVALID_RESPONSE' : 'UNAVAILABLE',
      invalid ? 502 : 403,
    );
    const cached = client.getQueryCache().find({ queryKey, exact: true });
    if (cached) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({
        data: undefined,
        dataUpdatedAt: 0,
        error,
        status: 'error',
        fetchStatus: 'idle',
      });
    }
  }, [client, queryKey, disabled, invalid]);
  const store = useMemo(
    () => expiryStore(query.data?.expiresAtMonotonic),
    [query.data?.expiresAtMonotonic],
  );
  const expired = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  return {
    query,
    expired,
    checking: query.isFetching,
    withdrawn:
      disabled || (query.error instanceof FundCashRefreshApiError && query.error.status === 403),
    response:
      enabled && !query.isFetching && !query.isError && !expired && !invalid
        ? query.data?.response
        : undefined,
  };
}
