import {
  MonitorApiError,
  parseMonitorSnapshot,
  type MonitorSnapshot,
} from '../monitor/monitor-contract';
import { validatedPublicMonitorConfig, type PublicMonitorConfig } from './config';

/** A separate native-fetch transport: no cookies, local auth hooks or private endpoints. */
export async function getPublicMonitor(
  config: PublicMonitorConfig,
  signal?: AbortSignal,
): Promise<MonitorSnapshot> {
  const valid = validatedPublicMonitorConfig(config);
  const endpoint = `${valid.public_api_origin}/api/v1/monitor`;
  const response = await fetch(endpoint, {
    method: 'GET',
    credentials: 'omit',
    mode: 'cors',
    cache: 'no-store',
    redirect: 'error',
    referrerPolicy: 'no-referrer',
    headers: { Accept: 'application/json' },
    signal,
  });
  if (!response.ok) throw new MonitorApiError('UNAVAILABLE', response.status);
  if (
    (response.url && response.url !== endpoint) ||
    response.redirected ||
    !response.headers.get('content-type')?.toLowerCase().includes('application/json') ||
    !response.headers
      .get('cache-control')
      ?.toLowerCase()
      .split(',')
      .some((part) => part.trim() === 'no-store')
  )
    throw new MonitorApiError('INVALID_RESPONSE');
  const value: unknown = await response.json();
  if (signal?.aborted) throw new DOMException('Read cancelled', 'AbortError');
  return parseMonitorSnapshot(value);
}
