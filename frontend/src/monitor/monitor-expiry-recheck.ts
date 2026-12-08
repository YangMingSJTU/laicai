import type { MonitorSnapshot } from './monitor-contract';
import { monitorDisplayExpiry } from './monitor-reading';

export const EXPIRY_RECHECK_TIMEOUT_MS = 10_000;

/** An identity only; never retains quotes, permissions or a successful result. */
export function monitorExpiryReadKey(snapshot: MonitorSnapshot): string | undefined {
  if (snapshot.contract === 'intraday-monitor/v1' || snapshot.quote_status !== 'ready') return;
  const expiry = monitorDisplayExpiry(snapshot);
  return expiry === undefined
    ? undefined
    : `${snapshot.source_id}:${snapshot.last_success_at}:${expiry}`;
}

export function markMonitorExpiryRead(used: Set<string>, key: string) {
  used.add(key);
  if (used.size > 100) {
    const oldest = used.values().next().value;
    if (oldest !== undefined) used.delete(oldest);
  }
}
