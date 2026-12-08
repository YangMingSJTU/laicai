import { apiFetch } from '../platform/api-fetch';
import {
  MonitorApiError,
  parseMonitorReceipt,
  parseMonitorSnapshot,
  parseMonitorRejection,
  type MonitorCommand,
  type MonitorReceipt,
  type MonitorSnapshot,
} from './monitor-contract';
export * from './monitor-contract';

async function readJson(response: Response): Promise<unknown> {
  if (
    !response.headers.get('content-type')?.toLowerCase().includes('application/json') ||
    !response.headers
      .get('cache-control')
      ?.toLowerCase()
      .split(',')
      .some((v) => v.trim() === 'no-store')
  )
    throw new MonitorApiError('INVALID_RESPONSE', response.status);
  try {
    return await response.json();
  } catch {
    throw new MonitorApiError('INVALID_RESPONSE', response.status);
  }
}
export async function getMonitorSnapshot(signal?: AbortSignal): Promise<MonitorSnapshot> {
  const response = await apiFetch('/api/v1/monitor', {
    signal,
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) throw new MonitorApiError('UNAVAILABLE', response.status);
  return parseMonitorSnapshot(await readJson(response));
}
export async function submitMonitorCommand(command: MonitorCommand): Promise<MonitorReceipt> {
  const path =
    command.kind === 'create'
      ? '/api/v1/monitor/rules'
      : `/api/v1/monitor/rules/${command.rule_id}/enabled`;
  const body =
    command.kind === 'create'
      ? { request_id: command.request_id, ...command.body }
      : {
          request_id: command.request_id,
          expected_version: command.expected_version,
          enabled: command.enabled,
        };
  const response = await apiFetch(path, {
    method: 'POST',
    cache: 'no-store',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const value = await readJson(response);
    const rejection = parseMonitorRejection(value, response.status);
    if (rejection) throw new MonitorApiError('REJECTED', response.status, rejection);
    throw new MonitorApiError('UNAVAILABLE', response.status);
  }
  return parseMonitorReceipt(await readJson(response), command);
}
export async function findMonitorCommand(command: MonitorCommand): Promise<MonitorReceipt> {
  const response = await apiFetch(`/api/v1/monitor/commands/${command.request_id}`, {
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok)
    throw new MonitorApiError(
      response.status === 404 ? 'NOT_FOUND' : 'UNAVAILABLE',
      response.status,
    );
  return parseMonitorReceipt(await readJson(response), command);
}
