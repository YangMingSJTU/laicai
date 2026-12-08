import { useMemo, useSyncExternalStore } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { AlertScope } from './alerts-api';
import { getScans, type ScanItem } from './scans-api';

const needsAttention = (item: ScanItem) =>
  ['failed', 'late', 'missing', 'invalid'].includes(item.state) ||
  item.outcome === 'dispatch_errors';

function expiryStore(deadline: number | undefined) {
  let initialized = false;
  let expired = false;
  return {
    getSnapshot() {
      if (!initialized) {
        expired = deadline !== undefined && performance.now() >= deadline;
        initialized = true;
      }
      return expired;
    },
    getServerSnapshot: () => deadline !== undefined,
    subscribe(notify: () => void) {
      if (deadline === undefined) return () => {};
      let active = true;
      let timer: ReturnType<typeof setTimeout> | undefined;
      function check() {
        if (!active) return;
        const remaining = deadline! - performance.now();
        const next = remaining <= 0;
        if (!initialized || next !== expired) {
          initialized = true;
          expired = next;
          notify();
        }
        if (!next) timer = setTimeout(check, Math.ceil(remaining));
      }
      // Recheck immediately: the first cached render may precede the deadline,
      // while subscribing may follow it. Only subscription/timer updates cache.
      check();
      return () => {
        active = false;
        clearTimeout(timer);
      };
    },
  };
}

export function useScanStatus(scope: AlertScope) {
  const query = useQuery({
    queryKey: ['service', 'system-scans', scope],
    queryFn: ({ signal }) => getScans(scope, signal),
    retry: false,
    staleTime: 0,
    refetchInterval: 60_000,
    refetchOnWindowFocus: 'always',
    structuralSharing: false,
  });
  const deadline = query.data?.expiresAtMonotonic;
  const store = useMemo(() => expiryStore(deadline), [deadline]);
  const expired = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot);
  const response = !query.isError && !expired ? query.data?.response : undefined;
  const pending = !query.data && !query.isError;
  const attention =
    pending ||
    query.isError ||
    expired ||
    response?.configuration_match === 'mismatch' ||
    !!response?.items.some(needsAttention);
  return { query, response, expired, pending, attention };
}
