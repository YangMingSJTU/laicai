import { useId, useLayoutEffect, useMemo, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { PublishedOverview } from './api';
import { useOwnedMarketReader } from './market-query-reader';
import { fundProfileKey, FundProfileApiError } from './fund-profile-api';
import {
  FUND_CASH_YIELD_ID,
  fundCashYieldKey,
  FundCashYieldApiError,
  getFundCashYield,
  parseFundCashYield,
} from './fund-cash-yield-api';

function expiryStore(deadline: number | undefined) {
  let expired = deadline === undefined;
  return {
    getSnapshot: () => (expired ||= deadline === undefined || performance.now() >= deadline),
    getServerSnapshot: () => true,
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

/** A single private reader supplies both quote summary and inline evidence. */
export function useFundCashYield(
  overview: PublishedOverview,
  configuredDisabled = false,
  checking = false,
) {
  const client = useQueryClient(),
    reader = useId();
  const { instrument, data_mode: mode, view_context: context, quote } = overview;
  const eligible = mode === 'real' && instrument.id === FUND_CASH_YIELD_ID;
  // Read only the existing profile reader's explicit withdrawal; no extra HTTP
  // observer and no coupling to an ordinary profile/report failure.
  const withdrawalStore = useMemo(
    () => ({
      subscribe: (notify: () => void) => client.getQueryCache().subscribe(notify),
      getSnapshot: () => {
        const error = client.getQueryState(fundProfileKey(instrument.id))?.error;
        return error instanceof FundProfileApiError && error.status === 403;
      },
      getServerSnapshot: () => false,
    }),
    [client, instrument.id],
  );
  const profileWithdrawn = useSyncExternalStore(
    withdrawalStore.subscribe,
    withdrawalStore.getSnapshot,
    withdrawalStore.getServerSnapshot,
  );
  const disabled = configuredDisabled || profileWithdrawn;
  const family = useMemo(() => fundCashYieldKey(mode, instrument.id), [mode, instrument.id]);
  const binding = JSON.stringify([
    context.id,
    context.instrument_id,
    context.snapshot_id,
    context.quote_cutoff,
    context.strategy_result_id,
    quote.id,
    quote.close,
    quote.trading_date,
  ]);
  const queryKey = useMemo(() => [...family, binding, reader], [family, binding, reader]);
  const enabled = eligible && !disabled && !checking;
  useOwnedMarketReader(client, queryKey, enabled);
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal, queryKey: currentKey }) => {
      try {
        const response = await getFundCashYield(overview, signal);
        if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
        return response;
      } catch (error) {
        if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
        if (
          error instanceof FundCashYieldApiError &&
          ([403, 404, 409].includes(error.status) || error.code === 'INVALID_RESPONSE')
        ) {
          for (const cached of client.getQueryCache().findAll({ queryKey: family })) {
            if (JSON.stringify(cached.queryKey) !== JSON.stringify(currentKey))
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
    enabled,
    retry: false,
    staleTime: 30_000,
    structuralSharing: false,
  });
  let invalid = false;
  if (query.data) {
    try {
      parseFundCashYield(query.data.response, overview);
    } catch {
      invalid = true;
    }
  }
  useLayoutEffect(() => {
    if (!disabled && !invalid) return;
    const error = new FundCashYieldApiError(
      invalid ? 'INVALID_RESPONSE' : 'UNAVAILABLE',
      invalid ? 502 : 403,
    );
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
  }, [client, family, disabled, invalid]);
  const store = useMemo(
    () => expiryStore(query.data?.expiresAtMonotonic),
    [query.data?.expiresAtMonotonic],
  );
  const expired = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  return {
    query,
    eligible,
    disabled,
    checking: checking || query.isFetching,
    expired,
    invalid,
    response:
      enabled && !query.isError && !query.isFetching && !expired && !invalid
        ? query.data?.response
        : undefined,
  };
}
export type FundCashYieldState = ReturnType<typeof useFundCashYield>;
