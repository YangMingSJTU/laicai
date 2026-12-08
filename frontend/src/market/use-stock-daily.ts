import { useEffect, useMemo } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { getStockDaily, StockDailyApiError, stockDailyKey } from './stock-daily-api';

export function useStockDaily(id: string, disabled = false, onWithdrawn?: () => void) {
  const client = useQueryClient();
  const family = useMemo(() => stockDailyKey(id), [id]);
  const query = useQuery({
    queryKey: family,
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getStockDaily(id, signal);
      } catch (error) {
        if (!signal.aborted) {
          if (error instanceof StockDailyApiError && error.status === 403) onWithdrawn?.();
          for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
            if (JSON.stringify(cached.queryKey) !== JSON.stringify(queryKey))
              void cached.cancel({ silent: true, revert: false });
            cached.setState({ data: undefined, dataUpdatedAt: 0 });
          }
        }
        throw error;
      }
    },
    enabled: !disabled,
    retry: false,
    staleTime: 30_000,
    structuralSharing: false,
  });
  useEffect(() => {
    if (!disabled) return;
    for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({
        data: undefined,
        dataUpdatedAt: 0,
        error: new StockDailyApiError('UNAVAILABLE', 403),
        status: 'error',
        fetchStatus: 'idle',
      });
    }
  }, [client, disabled, family]);
  // A bad latest head never leaves an older successful daily result on screen.
  return {
    query,
    response:
      !disabled && !query.isError && query.data?.availability === 'ready' ? query.data : undefined,
  };
}
