import { expect, it } from 'vitest';
import { monitorDemo } from './monitor-demo';
import { MonitorNotificationCursor } from './monitor-notifications';

it('baselines the initial history, deduplicates new events and excludes expired or pre-permission alerts', () => {
  const now = Date.now();
  const cursor = new MonitorNotificationCursor();
  const old = monitorDemo(now).alerts[0];
  expect(cursor.consume([old], now, now - 5_000)).toEqual([]);
  const fresh = {
    ...old,
    active: true,
    id: 'd'.repeat(64),
    triggered_at: new Date(now + 1_000).toISOString(),
    valid_until: new Date(now + 60_000).toISOString(),
  };
  expect(cursor.consume([fresh, old], now + 2_000, now)).toEqual([fresh]);
  expect(cursor.consume([fresh], now + 3_000, now)).toEqual([]);
  const expired = {
    ...fresh,
    id: 'e'.repeat(64),
    valid_until: new Date(now + 1_000).toISOString(),
  };
  const beforePermission = {
    ...fresh,
    id: 'f'.repeat(64),
    triggered_at: new Date(now - 1_000).toISOString(),
  };
  expect(cursor.consume([expired, beforePermission], now + 3_000, now)).toEqual([]);
  const whileDisabled = { ...fresh, id: '1'.repeat(64) };
  expect(cursor.consume([whileDisabled], now + 3_000, null)).toEqual([]);
  expect(cursor.consume([whileDisabled], now + 4_000, now)).toEqual([]);
});
