import { useCallback, useLayoutEffect, useRef } from 'react';

export type ExportReadLease = { controller: AbortController; identity: string };
/** Only this component's explicit export GETs and object URLs. No writes or query caches. */
export function useExportReader(identity: string, allowed: boolean, onWithdraw: () => void) {
  const latest = useRef({ identity, allowed, onWithdraw });
  useLayoutEffect(() => {
    latest.current = { identity, allowed, onWithdraw };
  });
  const mounted = useRef(false);
  const initialized = useRef(false);
  const binding = useRef({ identity, allowed });
  const active = useRef<ExportReadLease | null>(null);
  const urls = useRef(new Map<string, ReturnType<typeof setTimeout> | undefined>());
  const revoke = useCallback((url: string) => {
    clearTimeout(urls.current.get(url));
    if (urls.current.delete(url)) URL.revokeObjectURL(url);
  }, []);
  const cancel = useCallback(() => {
    active.current?.controller.abort();
    active.current = null;
    for (const url of [...urls.current.keys()]) revoke(url);
  }, [revoke]);
  useLayoutEffect(() => {
    mounted.current = true;
    if (initialized.current) latest.current.onWithdraw();
    initialized.current = true;
    const hidden = () => {
      if (document.hidden) {
        cancel();
        latest.current.onWithdraw();
      }
    };
    document.addEventListener('visibilitychange', hidden);
    return () => {
      mounted.current = false;
      document.removeEventListener('visibilitychange', hidden);
      cancel();
    };
  }, [cancel]);
  useLayoutEffect(() => {
    if (binding.current.identity !== identity || binding.current.allowed !== allowed) {
      binding.current = { identity, allowed };
      cancel();
      latest.current.onWithdraw();
    }
  }, [identity, allowed, cancel]);
  const current = (lease: ExportReadLease) =>
    mounted.current &&
    active.current === lease &&
    latest.current.identity === lease.identity &&
    latest.current.allowed &&
    !lease.controller.signal.aborted &&
    !document.hidden;
  return {
    begin(): ExportReadLease | null {
      if (!mounted.current || !latest.current.allowed || active.current || document.hidden)
        return null;
      const lease = { controller: new AbortController(), identity: latest.current.identity };
      active.current = lease;
      return lease;
    },
    current,
    finish(lease: ExportReadLease) {
      if (!current(lease)) return false;
      active.current = null;
      return true;
    },
    retain(url: string) {
      urls.current.set(url, undefined);
    },
    retire(url: string) {
      if (!urls.current.has(url)) return;
      urls.current.set(
        url,
        setTimeout(() => revoke(url), 1000),
      );
    },
    revoke,
  };
}
