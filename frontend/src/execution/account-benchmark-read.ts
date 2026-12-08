import { useId, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { AccountDetail, AccountScope } from './accounts-api';
import { accountScopeMatches } from './accounts-api';
import { getBenchmark, type BenchmarkReport } from './benchmark-api';

export type AccountBenchmarkRead = {
  identity: string | null;
  generation: string;
  query: {
    data: BenchmarkReport | undefined;
    error: Error | null;
    isPending: boolean;
    isFetching: boolean;
    isError: boolean;
  };
  refresh: () => void;
};

export function benchmarkReadIdentity(
  account: AccountDetail,
  scope: AccountScope,
  readVersion: number,
): string {
  return JSON.stringify([
    scope,
    account.id,
    account.instrument_id,
    account.currency,
    account.release_id,
    account.binding_hash,
    account.revision,
    account.state_hash,
    readVersion,
  ]);
}

export function useAccountBenchmarkRead(
  account: AccountDetail | undefined,
  scope: AccountScope,
  readVersion: number,
  enabled = true,
  accountReadEpoch = 0,
): AccountBenchmarkRead {
  const owner = useId();
  const readSequence = useRef(0);
  const [generation, setGeneration] = useState(0);
  const identity = account ? benchmarkReadIdentity(account, scope, readVersion) : null;
  const active = enabled && account !== undefined && accountScopeMatches(account, scope);
  const query = useQuery({
    // A real mount owns a fresh reader. Results are shared only by the two
    // projections of this owner, never reused as admission for another request.
    queryKey: [
      'service',
      'account-benchmark-read',
      owner,
      identity,
      accountReadEpoch,
      generation,
      active ? 'active' : 'suspended',
    ],
    queryFn: async ({ signal }) => {
      if (!account || signal.aborted) throw new DOMException('Request aborted', 'AbortError');
      const value = await getBenchmark(account, scope, signal);
      if (signal.aborted) throw new DOMException('Request aborted', 'AbortError');
      // Admit the facts and their private read identity together. Even when an
      // unchanged account is refreshed within one millisecond, report-directory
      // readers must belong to this fresh admission rather than an older cache.
      readSequence.current += 1;
      return {
        report: value,
        admission: JSON.stringify([
          owner,
          identity,
          accountReadEpoch,
          generation,
          readSequence.current,
        ]),
      };
    },
    enabled: active,
    gcTime: 0,
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  return {
    identity,
    generation:
      query.data?.admission ?? JSON.stringify([owner, identity, accountReadEpoch, generation]),
    query: {
      data: query.data?.report,
      error: query.error,
      isPending: query.isPending,
      isFetching: query.isFetching,
      isError: query.isError,
    },
    refresh: () => setGeneration((value) => value + 1),
  };
}
