import { expect, type Route } from '@playwright/test';
import { monitorFixture } from '../src/platform/incident-monitor.test-support';
import { OFFLINE_ORIGIN } from './offline-origin';

/** Explicit disabled response only for old feature specs; never proxy this API. */
export async function fulfillDisabledMonitor(route: Route, url: URL): Promise<boolean> {
  if (url.pathname !== '/api/v1/system/incident-monitor') return false;
  expect(url.origin).toBe(
    process.env.LAICAI_DEFERRED_WORKSPACE_REGRESSION_E2E === '1'
      ? OFFLINE_ORIGIN
      : 'http://127.0.0.1:5173',
  );
  expect(route.request().method()).toBe('GET');
  expect([...url.searchParams.keys()]).toEqual(['scope']);
  const scope = url.searchParams.get('scope');
  expect(['real', 'fixture']).toContain(scope);
  await route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(
      monitorFixture(scope === 'fixture' ? 'fixture' : 'real', '2026-10-16T08:00:00Z'),
    ),
  });
  return true;
}
