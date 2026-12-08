import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  getOperationAuditPage,
  OperationAuditError,
  validateOperationAuditPages,
  type OperationAuditErrorCode,
  type OperationAuditKind,
  type OperationAuditPage,
  type OperationAuditScope,
} from './operation-audit-api';

type State = {
  context: string;
  status: 'pending' | 'ready' | 'error' | 'expired';
  pages: OperationAuditPage[];
  deadline: number | null;
  rechecking: boolean;
  loadingMore: boolean;
  unconfirmed: boolean;
  error: OperationAuditErrorCode | null;
  appendError: OperationAuditErrorCode | null;
};
const initial = (context: string): State => ({
  context,
  status: 'pending',
  pages: [],
  deadline: null,
  rechecking: false,
  loadingMore: false,
  unconfirmed: false,
  error: null,
  appendError: null,
});

/** A private, mount-bound reader. It never shares cache, records, cursors or controllers. */
export function useOperationAudit(scope: OperationAuditScope, kind: OperationAuditKind) {
  const context = `${scope}:${kind}`;
  const [state, setState] = useState<State>(() => initial(context));
  const latest = useRef(state);
  const liveContext = useRef(context);
  liveContext.current = context;
  const mounted = useRef(false);
  const reader = useRef<{ controller: AbortController; append: boolean } | null>(null);
  const commit = useCallback((next: State) => {
    latest.current = next;
    setState(next);
  }, []);
  const read = useCallback(
    async (append: boolean) => {
      if (!mounted.current) return;
      const before = latest.current.context === context ? latest.current : initial(context);
      if (append && (before.status !== 'ready' || before.loadingMore || before.rechecking)) return;
      if (append && (before.deadline === null || performance.now() >= before.deadline)) {
        commit({ ...initial(context), status: 'expired', error: 'EXPIRED' });
        return;
      }
      const previous = append ? before.pages.at(-1) : undefined;
      if (append && !previous?.has_more) return;
      reader.current?.controller.abort();
      const owned = { controller: new AbortController(), append };
      reader.current = owned;
      const retained =
        before.pages.length > 0 && before.deadline !== null && performance.now() < before.deadline;
      commit(
        append
          ? { ...before, loadingMore: true, appendError: null }
          : retained
            ? {
                ...before,
                rechecking: true,
                loadingMore: false,
                unconfirmed: true,
                error: null,
                appendError: null,
              }
            : initial(context),
      );
      const live = () =>
        mounted.current &&
        !owned.controller.signal.aborted &&
        reader.current === owned &&
        liveContext.current === context;
      try {
        const received = await getOperationAuditPage(
          { scope, kind },
          owned.controller.signal,
          previous,
        );
        if (!live()) return;
        const pages = append ? [...before.pages, received.page] : [received.page];
        await validateOperationAuditPages(pages);
        if (!live()) return;
        const deadline = append ? Math.min(before.deadline!, received.deadline) : received.deadline;
        if (performance.now() >= deadline) throw new OperationAuditError('EXPIRED');
        commit({
          context,
          status: 'ready',
          pages,
          deadline,
          rechecking: false,
          loadingMore: false,
          unconfirmed: false,
          error: null,
          appendError: null,
        });
      } catch (failure) {
        if (!live()) return;
        const code = failure instanceof OperationAuditError ? failure.code : 'UNAVAILABLE';
        if (code === 'UNAVAILABLE' && retained && performance.now() < before.deadline!) {
          commit({
            ...before,
            rechecking: false,
            loadingMore: false,
            unconfirmed: true,
            error: append ? null : code,
            appendError: append ? code : null,
          });
        } else {
          commit({
            ...initial(context),
            status: code === 'EXPIRED' ? 'expired' : 'error',
            error: code,
          });
        }
      } finally {
        if (reader.current === owned) reader.current = null;
      }
    },
    [commit, context, scope, kind],
  );

  useEffect(() => {
    mounted.current = true;
    void read(false);
    return () => {
      mounted.current = false;
      reader.current?.controller.abort();
      reader.current = null;
    };
  }, [read]);

  // The original monotonic lease is installed before retained records paint.
  useLayoutEffect(() => {
    if (state.context !== context || state.deadline === null || !state.pages.length) return;
    const expire = () => {
      if (
        latest.current.context !== context ||
        latest.current.deadline !== state.deadline ||
        performance.now() < state.deadline!
      )
        return;
      if (reader.current && !reader.current.append) {
        // A new explicit first-page read owns a new context; only remove the old prefix.
        commit(initial(context));
      } else {
        reader.current?.controller.abort();
        reader.current = null;
        commit({ ...initial(context), status: 'expired', error: 'EXPIRED' });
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
  }, [state.context, state.deadline, state.pages.length, context, commit]);

  const current = state.context === context ? state : initial(context);
  return {
    ...current,
    refresh: () => read(false),
    loadMore: () => read(true),
    isReading: () => reader.current !== null,
  };
}
