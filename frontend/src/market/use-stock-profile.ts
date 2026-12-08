import { useEffect, useMemo } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { getStockProfile, StockProfileApiError, stockProfileKey } from './stock-profile-api';
import { StockProfileRefreshApiError, stockProfileRefreshKey } from './stock-profile-refresh-api';

/** The single display and withdrawal boundary for all stock facts on this page. */
export function useStockProfile(id: string, disabled = false) {
  const client = useQueryClient();
  const family = useMemo(() => stockProfileKey(id), [id]);
  const refreshFamily = useMemo(() => stockProfileRefreshKey(id), [id]);
  const query = useQuery({
    queryKey: family,
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getStockProfile(id, signal);
      } catch (error) {
        if (
          !signal.aborted &&
          error instanceof StockProfileApiError &&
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
          for (const cached of client.getQueryCache().findAll({ queryKey: refreshFamily })) {
            void cached.cancel({ silent: true, revert: false });
            cached.setState({
              data: undefined,
              dataUpdatedAt: 0,
              error: new StockProfileRefreshApiError('UNAVAILABLE', error.status),
              status: 'error',
              fetchStatus: 'idle',
            });
          }
        }
        throw error;
      }
    },
    enabled: !disabled,
    retry: false,
    staleTime: 30_000,
  });
  useEffect(() => {
    if (!disabled) return;
    for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({
        data: undefined,
        dataUpdatedAt: 0,
        error: new StockProfileApiError('UNAVAILABLE', 403),
        status: 'error',
        fetchStatus: 'idle',
      });
    }
    for (const cached of client.getQueryCache().findAll({ queryKey: refreshFamily })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({
        data: undefined,
        dataUpdatedAt: 0,
        error: new StockProfileRefreshApiError('UNAVAILABLE', 403),
        status: 'error',
        fetchStatus: 'idle',
      });
    }
  }, [client, disabled, family, refreshFamily]);
  return {
    query,
    response: !disabled && query.data?.data_mode === 'real' ? query.data : undefined,
  };
}
