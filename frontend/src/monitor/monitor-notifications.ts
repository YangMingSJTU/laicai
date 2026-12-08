import type { MonitorAlert } from './monitor-contract';

/** Each mounted reader baselines its first response and bounds notification deduplication. */
export class MonitorNotificationCursor {
  private initialized = false;
  private seen = new Set<string>();

  consume(alerts: MonitorAlert[], now: number, armedAt: number | null): MonitorAlert[] {
    const first = !this.initialized;
    this.initialized = true;
    const result = alerts.filter((alert) => {
      const unseen = !this.seen.has(alert.id);
      this.seen.add(alert.id);
      return (
        alert.active &&
        !first &&
        unseen &&
        armedAt !== null &&
        Date.parse(alert.triggered_at) > armedAt &&
        Date.parse(alert.triggered_at) <= now &&
        Date.parse(alert.valid_until) > now
      );
    });
    if (this.seen.size > 500) this.seen = new Set([...this.seen].slice(-500));
    return result;
  }
}
