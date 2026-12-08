import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { getMonitorSnapshot, type MonitorMode, type MonitorSnapshot } from './monitor-api';
import { monitorDemo } from './monitor-demo';
import { monitorCommands } from './monitor-command';
import { monitorDisplayExpiry } from './monitor-reading';
import {
  EXPIRY_RECHECK_TIMEOUT_MS,
  markMonitorExpiryRead,
  monitorExpiryReadKey,
} from './monitor-expiry-recheck';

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
  mode: MonitorMode;
  generation: number;
  response?: MonitorSnapshot;
  deadline?: number;
  alertDeadlines?: Record<string, number>;
  error: boolean;
  pending: boolean;
};
export function useMonitor(mode: MonitorMode) {
  const confirmedGeneration = useSyncExternalStore(
    monitorCommands.subscribe,
    monitorCommands.getConfirmedGeneration,
  );
  const realConfirmation = mode === 'real' ? confirmedGeneration : 0;
  const visibility = useMemo(() => visibilityStore(), []);
  const visible = useSyncExternalStore(visibility.subscribe, visibility.getSnapshot);
  const expiryReads = useRef(new Set<string>());
  const [refresh, setRefresh] = useState(0);
  const [state, setState] = useState<ReadState>({
    mode,
    generation: -1,
    error: false,
    pending: true,
  });
  useEffect(() => {
    if (!visible.visible) return;
    let active = true;
    let controller: AbortController | null = null;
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
              setState({ mode, generation: visible.generation, pending: false, error: true });
            }, EXPIRY_RECHECK_TIMEOUT_MS)
          : undefined;
      expiryTimeout = timeout;
      setState((previous) => ({
        ...previous,
        response:
          previous.mode === mode && previous.generation === visible.generation
            ? previous.response
            : undefined,
        mode,
        generation: visible.generation,
        error: false,
        pending: true,
      }));
      try {
        const response = mode === 'demo' ? monitorDemo() : await getMonitorSnapshot(request.signal);
        if (!active || request.signal.aborted) return;
        const displayExpiry = monitorDisplayExpiry(response);
        const received = performance.now();
        const deadline = (stamp: number) =>
          received +
          Math.max(0, Math.min(stamp - Date.parse(response.checked_at), stamp - Date.now()));
        setState({
          mode,
          generation: visible.generation,
          response,
          deadline: displayExpiry === undefined ? undefined : deadline(displayExpiry),
          alertDeadlines: Object.fromEntries(
            response.alerts.map((alert) => [alert.id, deadline(Date.parse(alert.valid_until))]),
          ),
          error: false,
          pending: false,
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
        if (!active || request.signal.aborted) return;
        setState({ mode, generation: visible.generation, error: true, pending: false });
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
  }, [mode, visible, refresh, realConfirmation]);
  const clock = useMemo(
    () =>
      clockStore([
        ...(state.deadline === undefined ? [] : [state.deadline]),
        ...Object.values(state.alertDeadlines ?? {}),
      ]),
    [state.deadline, state.alertDeadlines],
  );
  const now = useSyncExternalStore(clock.subscribe, clock.getSnapshot);
  const matching =
    state.mode === mode && state.generation === visible.generation && visible.visible;
  const response = matching && !state.error ? state.response : undefined;
  const expired = state.deadline !== undefined && now >= state.deadline;
  const expiredAlertIds = new Set(
    Object.entries(state.alertDeadlines ?? {})
      .filter(([, deadline]) => now >= deadline)
      .map(([id]) => id),
  );
  const activeAlertIds = new Set(
    response?.alerts
      .filter((alert) => alert.active && !expired && !expiredAlertIds.has(alert.id))
      .map((alert) => alert.id) ?? [],
  );
  return {
    response,
    pending: !matching || state.pending,
    error: matching && state.error,
    expired,
    expiredAlertIds,
    activeAlertIds,
    visible: visible.visible,
    refresh: () => setRefresh((value) => value + 1),
  };
}
