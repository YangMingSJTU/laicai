import { createContext, useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { changeAccount, type AccountDetail, type AccountScope } from './accounts-api';
import {
  getResumeCommand,
  type ResumeCommandIdentity,
  type ResumeCommandReceipt,
} from './resume-command-api';

type Intent = ResumeCommandIdentity & {
  status: 'submitting' | 'unknown' | 'confirmed';
  receipt: ResumeCommandReceipt | null;
  afterConfirmed?: () => void;
};
export function useResumeOperation() {
  const client = useQueryClient();
  const [intent, setIntent] = useState<Intent | null>(null);
  const current = useRef<Intent | null>(null);
  const mounted = useRef(true);
  const reader = useRef<AbortController | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [retryConfirmed, setRetryConfirmed] = useState(false);
  const [decisionRefresh, setDecisionRefresh] = useState<Intent | null>(null);
  const publish = (next: Intent | null) => {
    current.current = next;
    if (mounted.current) setIntent(next);
  };
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      reader.current?.abort();
    };
  }, []);
  const busy = intent !== null && intent.status !== 'confirmed';
  useEffect(() => {
    if (!busy) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [busy]);
  const invalidate = useCallback(
    async (original: Intent, active: boolean) => {
      const accountRead = client.invalidateQueries({
        queryKey: ['service', 'simulation-account', original.scope, original.account.id],
        refetchType: active ? 'active' : 'none',
      });
      void client.invalidateQueries({
        queryKey: ['service', 'simulation-accounts', original.scope],
        refetchType: 'none',
      });
      void client.invalidateQueries({
        queryKey: ['service', 'account-decisions', original.scope, original.account.id],
        refetchType: 'none',
      });
      if (!active) return;
      await accountRead;
      if (!mounted.current || current.current?.key !== original.key) return;
      setDecisionRefresh(original);
    },
    [client],
  );
  useEffect(() => {
    if (!decisionRefresh) return;
    const original = decisionRefresh;
    setDecisionRefresh(null);
    if (!mounted.current || current.current?.key !== original.key) return;
    const admitted = client.getQueryCache().findAll({
      queryKey: ['service', 'simulation-account', original.scope, original.account.id],
      type: 'active',
    });
    if (
      !admitted.some((query) => {
        const read = query.state.data as { account?: AccountDetail } | undefined;
        return (
          query.state.status === 'success' &&
          query.state.fetchStatus === 'idle' &&
          read?.account?.id === original.account.id &&
          read.account.data_mode === original.scope &&
          read.account.binding_hash === original.account.binding_hash &&
          (read.account.revision ?? -1) > (original.account.revision ?? -1)
        );
      })
    )
      return;
    // Commit the fresh account before refreshing a retained directory reader.
    // A focused reader remounts itself; share its read instead of cancelling it.
    void client.invalidateQueries(
      {
        queryKey: ['service', 'account-decisions', original.scope, original.account.id],
        refetchType: 'active',
      },
      { cancelRefetch: false },
    );
  }, [client, decisionRefresh]);
  const confirmed = (original: Intent, receipt: ResumeCommandReceipt | null) => {
    // A receipt acknowledges only the original command; current balances come
    // exclusively from a separate current-account read.
    const live = mounted.current && current.current?.key === original.key;
    void invalidate(original, live);
    if (!live) return;
    publish({ ...original, status: 'confirmed', receipt });
    original.afterConfirmed?.();
  };
  async function post(original: Intent) {
    reader.current?.abort();
    setChecking(false);
    setError(null);
    setRetryConfirmed(false);
    publish({ ...original, status: 'submitting' });
    try {
      // Submitted writes deliberately have no AbortSignal.
      await changeAccount(
        original.account,
        original.scope,
        { kind: 'resume', checkId: original.checkId },
        original.key,
      );
    } catch (failure) {
      if (mounted.current && current.current?.key === original.key) {
        publish({ ...original, status: 'unknown' });
        setError(failure);
      }
      return;
    }
    confirmed(original, null);
  }
  function submit(
    account: AccountDetail,
    scope: AccountScope,
    checkId: string,
    afterConfirmed?: () => void,
  ) {
    if (current.current && current.current.status !== 'confirmed') return;
    const original: Intent = {
      account: structuredClone(account),
      scope,
      checkId,
      key: crypto.randomUUID(),
      status: 'submitting',
      receipt: null,
      afterConfirmed,
    };
    void post(original);
  }
  async function check() {
    const original = current.current;
    if (!original || original.status !== 'unknown' || checking) return;
    reader.current?.abort();
    const controller = new AbortController();
    reader.current = controller;
    setChecking(true);
    setError(null);
    setRetryConfirmed(false);
    try {
      const receipt = await getResumeCommand(original, controller.signal);
      if (!mounted.current || controller.signal.aborted || current.current?.key !== original.key)
        return;
      if (receipt.status === 'found') confirmed(original, receipt);
      else publish({ ...original, receipt });
    } catch (failure) {
      if (mounted.current && !controller.signal.aborted && current.current?.key === original.key)
        setError(failure);
    } finally {
      if (mounted.current && !controller.signal.aborted && current.current?.key === original.key)
        setChecking(false);
    }
  }
  return {
    intent,
    busy,
    checking,
    error,
    retryConfirmed,
    setRetryConfirmed,
    submit,
    check,
    retry: () => {
      const original = current.current;
      if (
        original?.status === 'unknown' &&
        original.receipt?.status === 'not_found' &&
        retryConfirmed
      )
        void post(original);
    },
    holds: (scope: AccountScope, id: string) =>
      busy && intent?.scope === scope && intent.account.id === id,
    dismiss: () => {
      if (current.current?.status === 'confirmed') publish(null);
    },
  };
}
export type ResumeOperation = ReturnType<typeof useResumeOperation>;
export const ResumeOperationContext = createContext<ResumeOperation | null>(null);
