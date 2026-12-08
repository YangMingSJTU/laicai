import { useCallback, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import type { QueryClient } from '@tanstack/react-query';
import { dispatchMarketQueryReadingFocus } from './market-query-reading-focus';

/** Return focus only when the subtree being removed still owns it. */
export function useRemovedMarketFocus(
  target: RefObject<HTMLElement | null>,
  fallback?: RefObject<HTMLElement | null>,
) {
  const reserve = fallback ?? target;
  return useCallback(
    (element: HTMLElement | null) => {
      if (!element) return;
      return () => {
        if (!element.contains(element.ownerDocument.activeElement)) return;
        const next = target.current?.isConnected ? target.current : reserve.current;
        if (next?.isConnected) next.focus({ preventScroll: true });
      };
    },
    [target, reserve],
  );
}

/** Own only an exact reader, including Activity's effect disconnect/reconnect. */
export function useOwnedMarketReader(client: QueryClient, key: readonly unknown[], enabled = true) {
  useLayoutEffect(() => {
    if (!enabled) void client.cancelQueries({ queryKey: key, exact: true }, { revert: true });
    return () => {
      void client.cancelQueries({ queryKey: key, exact: true }, { revert: true });
    };
  }, [client, key, enabled]);
}

/** Signal explicit append completion; App alone decides whether scrolling is still allowed. */
export function useMarketAppendReading({
  control,
  context,
  enabled,
  pageCount,
  fetching,
  nextError,
  next,
  error,
  fetchingNow,
}: {
  control: RefObject<HTMLButtonElement | null>;
  context: string;
  enabled: boolean;
  pageCount: number;
  fetching: boolean;
  nextError: boolean;
  next: boolean;
  error: boolean;
  fetchingNow: () => boolean;
}) {
  const lock = useRef<object | null>(null);
  const [appendedFor, setAppendedFor] = useState('');
  const visibility = useRef<{
    token: object;
    context: string;
    pageCount: number;
    control: HTMLButtonElement;
  } | null>(null);
  const cancel = useCallback(() => {
    const flight = visibility.current;
    if (!flight) return;
    visibility.current = null;
    dispatchMarketQueryReadingFocus({
      phase: 'cancel',
      token: flight.token,
      control: flight.control,
    });
  }, []);
  useLayoutEffect(() => {
    const flight = visibility.current;
    if (!flight) return;
    if (
      !enabled ||
      flight.context !== context ||
      flight.control !== control.current ||
      !flight.control.isConnected ||
      document.activeElement !== flight.control
    ) {
      cancel();
      return;
    }
    if (fetching || fetchingNow()) return;
    if (pageCount > flight.pageCount || nextError) {
      visibility.current = null;
      dispatchMarketQueryReadingFocus({
        phase: 'settled',
        token: flight.token,
        control: flight.control,
      });
    } else cancel();
  });
  useLayoutEffect(() => {
    const focusChanged = () => {
      if (visibility.current && document.activeElement !== visibility.current.control) cancel();
    };
    window.addEventListener('focusin', focusChanged);
    return () => {
      window.removeEventListener('focusin', focusChanged);
      cancel();
    };
  }, [cancel]);
  const append = (request: () => Promise<unknown> | void) => {
    if (!enabled || !context || !next || fetching || fetchingNow() || lock.current) return;
    const token = {};
    lock.current = token;
    setAppendedFor(context);
    if (control.current && document.activeElement === control.current) {
      visibility.current = { token, context, pageCount, control: control.current };
      dispatchMarketQueryReadingFocus({ phase: 'start', token, control: control.current });
    }
    const unlock = () => {
      if (lock.current === token) lock.current = null;
    };
    try {
      Promise.resolve(request()).then(unlock, unlock);
    } catch {
      unlock();
      cancel();
    }
  };
  return {
    append,
    cancel,
    show: next || (context !== '' && appendedFor === context),
    completed: context !== '' && appendedFor === context && !next && !fetching && !error,
  };
}
