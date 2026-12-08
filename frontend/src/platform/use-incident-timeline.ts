import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { AlertScope } from './alerts-api';
import { IncidentApiError, incidentWithdrawn, type IncidentRow } from './incident-api';
import { getIncidentTimeline, type TimelinePage } from './incident-timeline-api';
import { withdrawIncidentReads } from './incident-read-cache';

export function useIncidentTimeline(
  scope: AlertScope,
  outer: IncidentRow,
  watermark: number,
  withdraw: (error: unknown, currentQueryKey?: readonly unknown[]) => void,
) {
  const queryClient = useQueryClient();
  const queryKey = [
    'service',
    'incident-timeline',
    scope,
    outer.incident_id,
    outer.event_id,
    watermark,
  ];
  const first = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      try {
        return await getIncidentTimeline(scope, outer, watermark, signal);
      } catch (error) {
        if (!signal.aborted) {
          withdrawIncidentReads(queryClient, scope, error, {
            incidentId: outer.incident_id,
            currentQueryKey: queryKey,
          });
          if (incidentWithdrawn(error)) withdraw(error, queryKey);
        }
        throw error;
      }
    },
    retry: false,
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
  });
  const [extra, setExtra] = useState<{ first: TimelinePage; pages: TimelinePage[] } | null>(null);
  const [failure, setFailure] = useState<{
    first: TimelinePage | undefined;
    error: unknown;
  } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const pageError = failure?.first === first.data ? failure?.error : null;
  const error = first.isError ? first.error : pageError;
  const hidden = incidentWithdrawn(error);
  const snapshot = hidden ? undefined : first.data;
  const pages = snapshot ? [snapshot, ...(extra?.first === snapshot ? extra.pages : [])] : [];
  const items = pages.flatMap((page) => page.items);
  const next = pages.at(-1)?.next_cursor;
  const changed = error instanceof IncidentApiError && [400, 409].includes(error.status);
  async function append() {
    if (!snapshot || !next || loadingMore || first.isFetching || changed || hidden) return;
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setLoadingMore(true);
    setFailure(null);
    try {
      const page = await getIncidentTimeline(scope, outer, watermark, request.signal, {
        cursor: next,
        first: snapshot,
        previous: items.at(-1)!,
        seenEventIds: items.map((entry) => entry.record.event_id),
        loadedEntries: items,
      });
      if (!request.signal.aborted) setExtra({ first: snapshot, pages: [...pages.slice(1), page] });
    } catch (caught) {
      if (!request.signal.aborted) {
        withdrawIncidentReads(queryClient, scope, caught, { incidentId: outer.incident_id });
        if (incidentWithdrawn(caught)) withdraw(caught);
        setFailure({ first: snapshot, error: caught });
      }
    } finally {
      if (controller.current === request && !request.signal.aborted) {
        controller.current = null;
        setLoadingMore(false);
      }
    }
  }
  return {
    snapshot,
    items,
    next,
    loadingMore,
    changed,
    error,
    hidden,
    pending: first.isPending,
    append,
  };
}
