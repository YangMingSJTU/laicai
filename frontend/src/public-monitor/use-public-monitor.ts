import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { MonitorSnapshot } from '../monitor/monitor-contract';
import type { PublicMonitorConfig } from './config';
import { getPublicMonitor } from './public-api';
import { monitorDisplayExpiry } from '../monitor/monitor-reading';
import {
  EXPIRY_RECHECK_TIMEOUT_MS,
  markMonitorExpiryRead,
  monitorExpiryReadKey,
} from '../monitor/monitor-expiry-recheck';

function visibilityStore() {
  let snapshot = { visible: document.visibilityState !== 'hidden', generation: 0 };
  return {
    getSnapshot: () => snapshot,
    subscribe(notify: () => void) {
      const change = () => {
        snapshot = {
          visible: document.visibilityState !== 'hidden',
          generation: snapshot.generation + 1,
        };
        notify();
      };
      document.addEventListener('visibilitychange', change);
      return () => document.removeEventListener('visibilitychange', change);
    },
  };
}
function clockStore(deadlines: number[]) {
  let now = performance.now();
  return {
    getSnapshot: () => now,
    subscribe(notify: () => void) {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const schedule = () => {
        const next = deadlines
          .filter((deadline) => deadline > performance.now())
          .sort((a, b) => a - b)[0];
        if (next !== undefined)
          timer = setTimeout(
            () => {
              now = performance.now();
              notify();
              schedule();
            },
            Math.max(1, next - performance.now()),
          );
      };
      schedule();
      return () => clearTimeout(timer);
    },
  };
}
type ReadState = {
  key: string;
  generation: number;
  pending: boolean;
  error: boolean;
  response?: MonitorSnapshot;
  quoteDeadline?: number;
  alertDeadlines?: Record<string, number>;
};
export function usePublicMonitor(config: PublicMonitorConfig) {
  const key = `${config.public_api_origin}${config.base_path}`;
  const visibility = useMemo(() => visibilityStore(), []);
  const visible = useSyncExternalStore(visibility.subscribe, visibility.getSnapshot);
  const expiryReads = useRef(new Set<string>());
  const [refresh, setRefresh] = useState(0);
  const [state, setState] = useState<ReadState>({
    key,
    generation: -1,
    pending: true,
    error: false,
  });
  useEffect(() => {
    if (!visible.visible) return;
    let active = true;
    let controller: AbortController | undefined;
    let expiryTimer: ReturnType<typeof setTimeout> | undefined;
    let expiryTimeout: ReturnType<typeof setTimeout> | undefined;
    let inFlight = false;
    const load = async (reason: 'interval' | 'expiry' = 'interval') => {
      if (reason === 'expiry' && inFlight) return;
      inFlight = true;
      controller?.abort();
      const request = new AbortController();
      controller = request;
      const timeout =
        reason === 'expiry'
          ? setTimeout(() => {
              if (!active || controller !== request) return;
              request.abort();
              setState({ key, generation: visible.generation, pending: false, error: true });
            }, EXPIRY_RECHECK_TIMEOUT_MS)
          : undefined;
      expiryTimeout = timeout;
      setState((previous) => ({
        ...previous,
        key,
        generation: visible.generation,
        pending: true,
        error: false,
        response:
          previous.key === key && previous.generation === visible.generation
            ? previous.response
            : undefined,
      }));
      try {
        const response = await getPublicMonitor(config, request.signal);
        if (!active || request.signal.aborted) return;
        const displayExpiry = monitorDisplayExpiry(response);
        const now = performance.now();
        const deadline = (stamp: number) =>
          now + Math.max(0, Math.min(stamp - Date.parse(response.checked_at), stamp - Date.now()));
        setState({
          key,
          generation: visible.generation,
          pending: false,
          error: false,
          response,
          quoteDeadline: displayExpiry === undefined ? undefined : deadline(displayExpiry),
          alertDeadlines: Object.fromEntries(
            response.alerts
              .filter((alert) => alert.active)
              .map((alert) => [alert.id, deadline(Date.parse(alert.valid_until))]),
          ),
        });

        clearTimeout(expiryTimer);
        const expiryKey = monitorExpiryReadKey(response);
        if (
          expiryKey !== undefined &&
          displayExpiry !== undefined &&
          deadline(displayExpiry) > performance.now() &&
          !expiryReads.current.has(expiryKey)
        ) {
          expiryTimer = setTimeout(
            () => {
              if (!active || expiryReads.current.has(expiryKey)) return;
              markMonitorExpiryRead(expiryReads.current, expiryKey);
              void load('expiry');
            },
            Math.max(1, deadline(displayExpiry) - performance.now()),
          );
        }
      } catch {
        clearTimeout(expiryTimer);
        if (active && !request.signal.aborted)
          setState({ key, generation: visible.generation, pending: false, error: true });
      } finally {
        clearTimeout(timeout);
        if (expiryTimeout === timeout) expiryTimeout = undefined;
        if (controller === request) inFlight = false;
      }
    };
    void load();
    const timer = setInterval(() => void load(), 60_000);
    return () => {
      active = false;
      controller?.abort();
      clearInterval(timer);
      clearTimeout(expiryTimer);
      clearTimeout(expiryTimeout);
    };
  }, [config, key, visible, refresh]);
  const clock = useMemo(
    () =>
      clockStore([
        ...(state.quoteDeadline === undefined ? [] : [state.quoteDeadline]),
        ...Object.values(state.alertDeadlines ?? {}),
      ]),
    [state.quoteDeadline, state.alertDeadlines],
  );
  const now = useSyncExternalStore(clock.subscribe, clock.getSnapshot);
  const matching = state.key === key && state.generation === visible.generation && visible.visible;
  const response = matching && !state.error ? state.response : undefined;
  const current =
    !!response &&
    response.quote_status === 'ready' &&
    (state.quoteDeadline === undefined
      ? response.instruments.every((item) => item.availability === 'closed')
      : now < state.quoteDeadline);
  return {
    response,
    current,
    visible: visible.visible,
    pending: !matching || state.pending,
    error: matching && state.error,
    activeAlertIds: new Set(
      response && current
        ? response.alerts
            .filter((alert) => alert.active && now < (state.alertDeadlines?.[alert.id] ?? 0))
            .map((alert) => alert.id)
        : [],
    ),
    refresh: () => setRefresh((value) => value + 1),
  };
}
