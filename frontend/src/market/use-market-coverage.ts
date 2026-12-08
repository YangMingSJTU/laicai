import { useMemo, useSyncExternalStore } from 'react';
import { marketCoverageDeadline, type MarketCoverage } from './market-coverage-api';

export function useMarketCoverage(coverage: MarketCoverage | undefined) {
  const store = useMemo(() => {
    const deadline = coverage ? marketCoverageDeadline(coverage) : undefined;
    let expired = deadline === undefined || performance.now() >= deadline;
    return {
      getSnapshot: () => {
        expired ||= deadline === undefined || performance.now() >= deadline;
        return expired;
      },
      getServerSnapshot: () => true,
      subscribe(notify: () => void) {
        if (deadline === undefined) return () => {};
        let active = true,
          timer: ReturnType<typeof setTimeout> | undefined;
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
  }, [coverage]);
  return {
    expired: useSyncExternalStore(store.subscribe, store.getSnapshot, store.getServerSnapshot),
  };
}
