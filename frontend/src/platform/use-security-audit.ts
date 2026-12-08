import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  getSecurityAuditPage,
  SecurityAuditError,
  type SecurityAuditErrorCode,
  type SecurityAuditPage,
} from './security-audit-api';

type State = {
  status: 'pending' | 'ready' | 'error' | 'expired';
  pages: SecurityAuditPage[];
  deadline: number | null;
  error: SecurityAuditErrorCode | null;
  loadingMore: boolean;
  appendError: SecurityAuditErrorCode | null;
};
const initial: State = {
  status: 'pending',
  pages: [],
  deadline: null,
  error: null,
  loadingMore: false,
  appendError: null,
};

// Private, mount-bound, read-only reader: no shared cache, persistence or polling.
export function useSecurityAudit() {
  const [state, setState] = useState<State>(initial);
  const latest = useRef(state);
  const mounted = useRef(false);
  const controller = useRef<AbortController | null>(null);
  const commit = useCallback((next: State) => {
    latest.current = next;
    setState(next);
  }, []);

  const read = useCallback(
    async (append: boolean) => {
      const before = latest.current;
      if (!mounted.current || (append && (before.status !== 'ready' || before.loadingMore))) return;
      if (append && (before.deadline === null || performance.now() >= before.deadline)) {
        commit({ ...initial, status: 'expired', error: 'EXPIRED' });
        return;
      }
      const previous = append ? before.pages.at(-1) : undefined;
      if (append && !previous?.has_more) return;
      controller.current?.abort();
      const owned = new AbortController();
      controller.current = owned;
      commit(append ? { ...before, loadingMore: true, appendError: null } : { ...initial });
      try {
        const received = await getSecurityAuditPage(owned.signal, previous);
        if (!mounted.current || owned.signal.aborted || controller.current !== owned) return;
        const deadline = append ? Math.min(before.deadline!, received.deadline) : received.deadline;
        if (performance.now() >= deadline) {
          commit({ ...initial, status: 'expired', error: 'EXPIRED' });
          return;
        }
        if (append) {
          const priorIds = new Set(
            before.pages.flatMap((page) => page.items.map((item) => item.id)),
          );
          const priorEvents = new Set(
            before.pages.flatMap((page) => page.items.map((item) => item.event.occurrence_id)),
          );
          if (
            received.page.items.some(
              (item) => priorIds.has(item.id) || priorEvents.has(item.event.occurrence_id),
            )
          )
            throw new SecurityAuditError('INVALID_RESPONSE');
        }
        commit({
          status: 'ready',
          pages: append ? [...before.pages, received.page] : [received.page],
          deadline,
          error: null,
          loadingMore: false,
          appendError: null,
        });
      } catch (error) {
        if (!mounted.current || owned.signal.aborted || controller.current !== owned) return;
        const code = error instanceof SecurityAuditError ? error.code : 'UNAVAILABLE';
        if (append && code === 'UNAVAILABLE' && performance.now() < before.deadline!) {
          commit({ ...before, loadingMore: false, appendError: code });
        } else {
          commit({ ...initial, status: code === 'EXPIRED' ? 'expired' : 'error', error: code });
        }
      } finally {
        if (controller.current === owned) controller.current = null;
      }
    },
    [commit],
  );

  useEffect(() => {
    mounted.current = true;
    void read(false);
    return () => {
      mounted.current = false;
      controller.current?.abort();
      controller.current = null;
    };
  }, [read]);

  // Ready records must not become visible before their original expiry listeners exist.
  useLayoutEffect(() => {
    if (state.status !== 'ready' || state.deadline === null) return;
    const expire = () => {
      if (latest.current.deadline === state.deadline && performance.now() >= state.deadline!) {
        controller.current?.abort();
        controller.current = null;
        commit({ ...initial, status: 'expired', error: 'EXPIRED' });
      }
    };
    const timer = window.setTimeout(expire, Math.max(0, state.deadline - performance.now()));
    document.addEventListener('visibilitychange', expire);
    window.addEventListener('pageshow', expire);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', expire);
      window.removeEventListener('pageshow', expire);
    };
  }, [state.status, state.deadline, commit]);

  return { ...state, refresh: () => void read(false), loadMore: () => void read(true) };
}
