import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { STOCK_DAILY_ID, StockDailyApiError, stockDailyKey } from './stock-daily-api';
import {
  getStockDailyRefresh,
  StockDailyRefreshApiError,
  stockDailyRefreshKey,
} from './stock-daily-refresh-api';

const visible = () => document.visibilityState === 'visible';
const subscribeVisibility = (notify: () => void) => {
  document.addEventListener('visibilitychange', notify);
  return () => document.removeEventListener('visibilitychange', notify);
};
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
      let active = true;
      let timer: ReturnType<typeof setTimeout> | undefined;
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
export function useStockDailyRefresh(id: string, disabled = false, onWithdrawn?: () => void) {
  const client = useQueryClient();
  const family = useMemo(() => stockDailyRefreshKey(id), [id]);
  const isVisible = useSyncExternalStore(subscribeVisibility, visible, () => false);
  const query = useQuery({
    queryKey: family,
    queryFn: async ({ signal }) => {
      try {
        return await getStockDailyRefresh(id, signal);
      } catch (error) {
        if (!signal.aborted) {
          for (const cached of client.getQueryCache().findAll({ queryKey: family }))
            cached.setState({ data: undefined, dataUpdatedAt: 0 });
          if (error instanceof StockDailyRefreshApiError && error.status === 403) {
            for (const cached of client.getQueryCache().findAll({ queryKey: stockDailyKey(id) })) {
              void cached.cancel({ silent: true, revert: false });
              cached.setState({
                data: undefined,
                dataUpdatedAt: 0,
                error: new StockDailyApiError('UNAVAILABLE', 403),
                status: 'error',
                fetchStatus: 'idle',
              });
            }
            onWithdrawn?.();
          }
        }
        throw error;
      }
    },
    enabled: !disabled && isVisible && id === STOCK_DAILY_ID,
    retry: false,
    staleTime: 0,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
    structuralSharing: false,
  });
  const store = useMemo(
    () => expiryStore(query.data?.expiresAtMonotonic),
    [query.data?.expiresAtMonotonic],
  );
  const expired = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  useEffect(() => {
    if (!disabled && isVisible) return;
    for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({ data: undefined, dataUpdatedAt: 0 });
    }
  }, [client, disabled, family, isVisible]);
  return {
    query,
    expired,
    response:
      !disabled && isVisible && !query.isError && !expired ? query.data?.response : undefined,
  };
}
