import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { AlertScope } from './alerts-api';
import {
  getIncidents,
  IncidentApiError,
  incidentWithdrawn,
  type IncidentFilter,
  type IncidentPage,
} from './incident-api';
import { withdrawIncidentReads } from './incident-read-cache';

// Mounted only after the user opens history; never polls or changes the current-task query.
export function useIncidents(scope: AlertScope, status: IncidentFilter) {
  const queryClient = useQueryClient();
  const queryKey = ['service', 'incident-history', scope, status];
  const first = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      try {
        return await getIncidents(scope, status, signal);
      } catch (error) {
        if (!signal.aborted)
          withdrawIncidentReads(queryClient, scope, error, { currentQueryKey: queryKey });
        throw error;
      }
    },
    retry: false,
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
  });
  const [extra, setExtra] = useState<{ first: IncidentPage; pages: IncidentPage[] } | null>(null);
  const [failure, setFailure] = useState<{
    first: IncidentPage | undefined;
    error: unknown;
  } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const pageError = failure?.first === first.data ? failure?.error : null;
  const hidden = incidentWithdrawn(first.error) || incidentWithdrawn(pageError);
  const snapshot = hidden ? undefined : first.data;
  const pages = snapshot ? [snapshot, ...(extra?.first === snapshot ? extra.pages : [])] : [];
  const items = pages.flatMap((page) => page.items);
  const next = pages.at(-1)?.next_cursor;
  const changed = pageError instanceof IncidentApiError && [400, 409].includes(pageError.status);
  async function append() {
    if (!snapshot || !next || loadingMore || first.isFetching || changed) return;
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setLoadingMore(true);
    setFailure(null);
    try {
      const page = await getIncidents(scope, status, request.signal, {
        cursor: next,
        first: snapshot,
        previous: items.at(-1)!,
        seenIds: items.map((item) => item.incident_id),
      });
      if (!request.signal.aborted) setExtra({ first: snapshot, pages: [...pages.slice(1), page] });
    } catch (error) {
      if (!request.signal.aborted) {
        withdrawIncidentReads(queryClient, scope, error);
        setFailure({ first: snapshot, error });
      }
    } finally {
      if (controller.current === request && !request.signal.aborted) {
        controller.current = null;
        setLoadingMore(false);
      }
    }
  }
  async function refresh() {
    controller.current?.abort();
    controller.current = null;
    setLoadingMore(false);
    // Keep a refusal latched until a verified replacement arrives, including while pending.
    const result = await first.refetch();
    if (result.isSuccess) {
      setFailure(null);
      setExtra(null);
    }
  }
  function withdraw(error: unknown, currentQueryKey?: readonly unknown[]) {
    if (incidentWithdrawn(error)) {
      controller.current?.abort();
      controller.current = null;
      setLoadingMore(false);
      withdrawIncidentReads(queryClient, scope, error, { currentQueryKey });
      setFailure({ first: first.data, error });
    }
  }
  return {
    snapshot,
    items,
    next,
    loadingMore,
    changed,
    append,
    refresh,
    withdraw,
    error: first.isError ? first.error : pageError,
    pending: first.isPending,
    refreshing: first.isFetching,
    hidden,
  };
}
