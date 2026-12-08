import type { SystemAlert } from './alerts-api';
import type { AcknowledgeReceipt, IncidentPage, IncidentRow } from './incident-api';

export const CHECKED = '2026-10-16T08:00:00.000100Z';
export const REQUEST_ID = 'a1234567-1234-1234-1234-123456789abc';
export const hashId = (index: number) => index.toString(16).padStart(64, '0');
export function task(index = 0): SystemAlert {
  return {
    id: hashId(1000 - index),
    kind: 'market_research',
    object_id: REQUEST_ID,
    instrument_id: 'TEST:sample',
    occurred_at: '2026-10-16T07:00:00Z',
    severity: 'warning',
    state: 'active',
    reason_code: 'SOURCE_TEMPORARILY_UNAVAILABLE',
    message: '来源暂不可读取',
    suggested_action: '核对来源并等待下一次检查。',
    attempt: 1,
    source_status: 'retry_wait',
    recovery: null,
    confirmation: null,
    account_job: null,
    comparison_job: null,
    prediction: null,
    decision_window: null,
  };
}
export function incident(index = 0): IncidentRow {
  const snapshot = task(index);
  return {
    incident_id: hashId(1000 - index),
    binding: {
      source_scope: 'fixture',
      source_type: 'task',
      source_key: snapshot.kind,
      source_id: snapshot.id,
      instrument_id: snapshot.instrument_id,
    },
    first_detected_at: '2026-10-16T07:30:00Z',
    version: 1,
    event_id: hashId(2000 - index),
    state: 'open',
    snapshot: { task: snapshot, scan: null, monitor: null },
    source_occurred_at: snapshot.occurred_at,
    detected_at: '2026-10-16T07:30:00Z',
    recorded_at: '2026-10-16T07:30:00Z',
    acknowledgement: null,
    history_terminal: false,
  };
}
export function acknowledged(row = incident()): IncidentRow {
  return {
    ...row,
    version: row.version + 1,
    event_id: hashId(3000),
    recorded_at: '2026-10-16T07:45:00Z',
    acknowledgement: {
      event_id: hashId(3000),
      request_id: REQUEST_ID,
      acknowledged_event_id: row.event_id,
      acknowledged_at: '2026-10-16T07:45:00Z',
    },
  };
}
export function page(items = [incident()], overrides: Partial<IncidentPage> = {}): IncidentPage {
  return {
    scope: 'fixture',
    checked_at: CHECKED,
    history_complete: false,
    watermark: 100,
    counts: {
      total: items.length,
      unacknowledged: items.filter((row) => !row.acknowledgement).length,
      acknowledged: items.filter((row) => !!row.acknowledgement).length,
      open: items.filter((row) => row.state === 'open').length,
      waiting: items.filter((row) => row.state === 'waiting').length,
      recovered: items.filter((row) => row.state === 'recovered').length,
      closed: items.filter((row) => row.state === 'closed').length,
      unverified: items.filter((row) => row.state === 'unverified').length,
      historical: items.filter((row) => row.history_terminal).length,
    },
    filtered_count: items.length,
    items,
    next_cursor: null,
    ...overrides,
  };
}
export function firstPage(): IncidentPage {
  const all = page(Array.from({ length: 21 }, (_, index) => incident(index)));
  return { ...all, items: all.items.slice(0, 20), next_cursor: 'cGFnZS0y' };
}
export function lastPage(): IncidentPage {
  return { ...firstPage(), items: [incident(20)], next_cursor: null };
}
export function receipt(row = incident(), requestId = REQUEST_ID): AcknowledgeReceipt {
  return {
    scope: 'fixture',
    incident_id: row.incident_id,
    source_scope: row.binding.source_scope,
    version: row.version + 1,
    event_id: hashId(3000),
    acknowledged_event_id: row.event_id,
    request_id: requestId,
    acknowledged_at: '2026-10-16T08:01:00Z',
  };
}
export const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((success, failure) => {
    resolve = success;
    reject = failure;
  });
  return { promise, resolve, reject };
}
