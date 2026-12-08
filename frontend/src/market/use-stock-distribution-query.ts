import { useEffect, useMemo } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { stockQueryKey, StockQueryApiError } from './stock-distribution-query-api';

/** Stay mounted in the page owner when the profile branch itself is withdrawn. */
export function useStockQueryWithdrawal(id: string, disabled: boolean) {
  const client = useQueryClient();
  const family = useMemo(() => stockQueryKey(id), [id]);
  useEffect(() => {
    if (!disabled) return;
    for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({
        data: undefined,
        dataUpdatedAt: 0,
        error: new StockQueryApiError('UNAVAILABLE', 403),
        status: 'error',
        fetchStatus: 'idle',
      });
    }
  }, [client, disabled, family]);
}
