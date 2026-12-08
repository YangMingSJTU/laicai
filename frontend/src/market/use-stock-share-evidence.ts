import { useId, useLayoutEffect, useMemo, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  getStockShareEvidence,
  stockShareEvidenceKey,
  StockShareEvidenceApiError,
} from './stock-share-evidence-api';

const withdrawn = (error: unknown): error is StockShareEvidenceApiError =>
  error instanceof StockShareEvidenceApiError &&
  (error.status === 403 || error.status === 404 || error.code === 'INVALID_RESPONSE');

/** Capability withdrawal is owned by the stable page, not profile readiness. */
export function useStockShareEvidenceWithdrawal(id: string, disabled: boolean) {
  const client = useQueryClient();
  const family = useMemo(() => stockShareEvidenceKey(id), [id]);
  useLayoutEffect(() => {
    if (!disabled) return;
    for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
      void cached.cancel({ silent: true, revert: false });
      cached.setState({
        data: undefined,
        dataUpdatedAt: 0,
        error: new StockShareEvidenceApiError('UNAVAILABLE', 403),
        status: 'error',
        fetchStatus: 'idle',
      });
    }
  }, [client, disabled, family]);
}

export function useStockShareEvidence(id: string, disabled: boolean) {
  const client = useQueryClient();
  const reader = useId();
  const family = useMemo(() => stockShareEvidenceKey(id), [id]);
  const queryKey = useMemo(() => [...family, reader], [family, reader]);
  const unfinished = useRef(false);
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      unfinished.current = true;
      try {
        const value = await getStockShareEvidence(id, signal);
        unfinished.current = false;
        return value;
      } catch (error) {
        if (!signal.aborted) {
          unfinished.current = false;
          if (withdrawn(error)) {
            for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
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
        }
        throw error;
      }
    },
    enabled: !disabled,
    retry: false,
    retryOnMount: false,
    staleTime: Infinity,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    structuralSharing: false,
  });
  const refetch = query.refetch;
  useLayoutEffect(() => {
    const own = client.getQueryCache().find({ queryKey, exact: true });
    // Only an unfinished cancelled read resumes. Completed HTTP success/errors
    // do not become automatic reads when Activity restores effects.
    if (!disabled && unfinished.current && own?.state.fetchStatus === 'idle') void refetch();
    return () => {
      const current = client.getQueryCache().find({ queryKey, exact: true });
      if (current?.state.fetchStatus === 'fetching')
        void current.cancel({ silent: true, revert: true });
    };
  }, [client, disabled, queryKey, refetch]);
  return {
    query,
    response: !disabled && !withdrawn(query.error) ? query.data : undefined,
  };
}
