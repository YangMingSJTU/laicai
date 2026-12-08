import { useEffect, useMemo } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { FundProfileApiError, fundProfileKey, getFundProfile } from './fund-profile-api';

/** One read and withdrawal boundary for both the quote stat and report section. */
export function useFundProfile(id: string, disabled = false) {
  const client = useQueryClient();
  const family = useMemo(() => fundProfileKey(id), [id]);
  const query = useQuery({
    queryKey: family,
    queryFn: async ({ signal, queryKey }) => {
      try {
        return await getFundProfile(id, signal);
      } catch (error) {
        if (
          !signal.aborted &&
          error instanceof FundProfileApiError &&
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
        error: new FundProfileApiError('UNAVAILABLE', 403),
        status: 'error',
        fetchStatus: 'idle',
      });
    }
  }, [client, disabled, family]);
  return {
    query,
    snapshot: !disabled && query.data?.data_mode === 'real' ? query.data : undefined,
  };
}
