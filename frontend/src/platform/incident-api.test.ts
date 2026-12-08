import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  acknowledgeIncident,
  getIncidents,
  incidentError,
  IncidentApiError,
  parseAcknowledgeReceipt,
  parseIncidentPage,
  type IncidentContinuation,
  type IncidentRow,
} from './incident-api';
import {
  acknowledged,
  CHECKED,
  firstPage,
  hashId,
  incident,
  json,
  lastPage,
  page,
  receipt,
  REQUEST_ID,
} from './incident-api.test-support';

const originalFetch = globalThis.fetch;
afterEach(() => {
  vi.stubGlobal('fetch', originalFetch);
  vi.restoreAllMocks();
});
const continuation = (): IncidentContinuation => ({
  cursor: 'cGFnZS0y',
  first: firstPage(),
  previous: incident(19),
  seenIds: Array.from({ length: 20 }, (_, i) => incident(i).incident_id),
});
function scanRow(): IncidentRow {
  const row = incident();
  return {
    ...row,
    source_occurred_at: '2026-10-16T07:01:00Z',
    binding: {
      source_scope: 'shared',
      source_type: 'scan',
      source_key: 'backtest',
      source_id: '770b0516531f01f929afba89357fd3c44c3ca6871229a46f03bbd3653789cb62',
      instrument_id: null,
    },
    snapshot: {
      task: null,
      monitor: null,
      scan: {
        record_fingerprint: hashId(7000),
        worker_mode: 'full',
        configuration_match: 'matched',
        cycle_started_at: '2026-10-16T07:00:00Z',
        item: {
          key: 'backtest',
          execution_scope: 'shared',
          state: 'late',
          started_at: '2026-10-16T07:00:00Z',
          last_scan: '2026-10-16T07:01:00Z',
          outcome: 'returned',
          reason_code: 'SCAN_OVERDUE',
        },
      },
    },
  };
}
describe('immutable incident history contract', () => {
  it('keeps acknowledgement orthogonal to open/recovered states and historical counts', () => {
    const row = acknowledged({ ...incident(), history_terminal: true });
    const value = page([row]);
    expect(parseIncidentPage(value, 'fixture', 'all')).toBe(value);
    expect(value.counts).toMatchObject({ total: 1, acknowledged: 1, open: 1, historical: 1 });
    expect(row.detected_at).toBe(incident().detected_at);
  });
  it('accepts a captured shared scan without re-aging it as current health', () => {
    const value = page([scanRow()]);
    expect(parseIncidentPage(value, 'fixture', 'all')).toBe(value);
    value.scope = 'real';
    expect(parseIncidentPage(value, 'real', 'all')).toBe(value);
  });
  it('validates reported-profile scan identity and its independent configuration failure', () => {
    const row = scanRow();
    row.binding.source_scope = 'real';
    row.binding.source_key = 'fund_profiles';
    row.binding.source_id = '230de4dee77a72cd665b47318baec50edf9e61d03ead0ede3dcbdbc938b24815';
    row.source_occurred_at = null;
    Object.assign(row.snapshot.scan!, { configuration_match: 'mismatch' });
    Object.assign(row.snapshot.scan!.item, {
      key: 'fund_profiles',
      execution_scope: 'real',
      state: 'invalid',
      reason_code: 'SCAN_CONFIGURATION_MISMATCH',
      started_at: null,
      last_scan: null,
      outcome: null,
    });
    const value = page([row]);
    value.scope = 'real';
    expect(parseIncidentPage(value, 'real', 'all')).toBe(value);
    row.binding.source_id = 'fbf9842427075aae5b488361235660348f8e71a5930fcf4f7be5df4a6e18391c';
    expect(() => parseIncidentPage(value, 'real', 'all')).toThrow(IncidentApiError);
  });
  it.each([
    ['fund_cash_sources', '1e1a3d60f428260843402e6e9e17cc9e8f13dcfcd60b3d4565c04df43ba511eb'],
    ['stock_profiles', 'be145d725deb26568bacedee2fc31785553d281d3768cb723e231829d885e602'],
    ['stock_daily', '4ebd02c9441fdb8924307ab7b2e49f5e647d059f1b42bb445f4fc47bf5a385fc'],
  ] as const)('validates %s scan identity without borrowing a fund ID', (key, sourceId) => {
    const row = scanRow();
    row.binding.source_scope = 'real';
    row.binding.source_key = key;
    row.binding.source_id = sourceId;
    row.source_occurred_at = null;
    Object.assign(row.snapshot.scan!, { configuration_match: 'mismatch' });
    Object.assign(row.snapshot.scan!.item, {
      key,
      execution_scope: 'real',
      state: 'invalid',
      reason_code: 'SCAN_CONFIGURATION_MISMATCH',
      started_at: null,
      last_scan: null,
      outcome: null,
    });
    const value = page([row]);
    value.scope = 'real';
    expect(parseIncidentPage(value, 'real', 'all')).toBe(value);
    row.binding.source_id = '230de4dee77a72cd665b47318baec50edf9e61d03ead0ede3dcbdbc938b24815';
    expect(() => parseIncidentPage(value, 'real', 'all')).toThrow(IncidentApiError);
  });
  it('keeps captured cash-source scan evidence real-only and rejects invented dispatch results', () => {
    const row = scanRow();
    Object.assign(row.binding, {
      source_scope: 'real',
      source_key: 'fund_cash_sources',
      source_id: '1e1a3d60f428260843402e6e9e17cc9e8f13dcfcd60b3d4565c04df43ba511eb',
    });
    Object.assign(row.snapshot.scan!.item, { key: 'fund_cash_sources', execution_scope: 'real' });
    const value = page([row], { scope: 'real' });
    expect(parseIncidentPage(value, 'real', 'all')).toBe(value);
    row.snapshot.scan!.item.outcome = 'dispatch_errors';
    expect(() => parseIncidentPage(value, 'real', 'all')).toThrow(IncidentApiError);
    row.snapshot.scan!.item.outcome = 'returned';
    row.binding.source_scope = 'fixture';
    expect(() => parseIncidentPage(value, 'real', 'all')).toThrow(IncidentApiError);
  });
  it('validates scan age at its original detection, not the later page clock or absence event', () => {
    const row = scanRow();
    row.snapshot.scan!.item.state = 'fresh';
    row.snapshot.scan!.item.reason_code = 'RECENT_SCAN';
    row.state = 'recovered';
    expect(() => parseIncidentPage(page([row]), 'fixture', 'all')).toThrow(IncidentApiError);
    row.state = 'unverified';
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items[0].state).toBe('unverified');
    row.state = 'recovered';
    row.detected_at = row.first_detected_at = row.recorded_at = '2026-10-16T07:03:00Z';
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items[0].state).toBe('recovered');
  });
  it('accepts a nullable opaque scan fingerprint but never missing, raw or malformed identity', () => {
    const row = scanRow();
    row.snapshot.scan!.record_fingerprint = null;
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items).toHaveLength(1);
    for (const value of ['private/raw/profile', 'F'.repeat(64), 1, undefined]) {
      const scan = scanRow();
      Object.assign(scan.snapshot.scan!, { record_fingerprint: value });
      expect(() => parseIncidentPage(page([scan]), 'fixture', 'all')).toThrow(IncidentApiError);
    }
    const missing = scanRow();
    delete (missing.snapshot.scan as unknown as Record<string, unknown>).record_fingerprint;
    expect(() => parseIncidentPage(page([missing]), 'fixture', 'all')).toThrow(IncidentApiError);
  });
  it('compares equivalent UTC source clocks with microsecond precision', () => {
    const row = incident();
    row.source_occurred_at = '2026-10-16T07:00:00.000000+00:00';
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items).toHaveLength(1);
    row.source_occurred_at = '2026-10-16T07:00:00.000001Z';
    expect(() => parseIncidentPage(page([row]), 'fixture', 'all')).toThrow(IncidentApiError);
  });
  it('accepts an unavailable-source monitor only as unverified, not recovery', () => {
    const row = incident();
    row.state = 'unverified';
    row.source_occurred_at = null;
    row.binding = {
      source_scope: 'fixture',
      source_type: 'monitor',
      source_key: 'source_snapshot',
      source_id: '8fc29b96e07343bf0b926f8baed2a3a6fdda8ad86c66aa73793443402cf734c4',
      instrument_id: null,
    };
    row.snapshot = {
      task: null,
      scan: null,
      monitor: { reason_code: 'INCIDENT_SOURCE_UNAVAILABLE' },
    };
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items[0].state).toBe('unverified');
    row.state = 'recovered';
    expect(() => parseIncidentPage(page([row]), 'fixture', 'all')).toThrow(IncidentApiError);
  });
  it('allows unverified with the preserved old active task, never synthesizing recovery', () => {
    const row = { ...incident(), state: 'unverified' as const };
    expect(parseIncidentPage(page([row]), 'fixture', 'all').items[0].snapshot.task?.state).toBe(
      'active',
    );
  });
  it.each([
    [
      'unknown field',
      (v: Record<string, unknown>) => {
        v.private_payload = 'private';
      },
    ],
    [
      'complete history',
      (v: Record<string, unknown>) => {
        v.history_complete = true;
      },
    ],
    [
      'wrong scope',
      (v: Record<string, unknown>) => {
        v.scope = 'real';
      },
    ],
    [
      'nonUTC read',
      (v: Record<string, unknown>) => {
        v.checked_at = '2026-10-16T16:00:00+08:00';
      },
    ],
    [
      'unsafe watermark',
      (v: Record<string, unknown>) => {
        v.watermark = Number.MAX_SAFE_INTEGER + 1;
      },
    ],
    [
      'boolean watermark',
      (v: Record<string, unknown>) => {
        v.watermark = true;
      },
    ],
    [
      'wrong counts',
      (v: Record<string, unknown>) => {
        (v.counts as Record<string, unknown>).acknowledged = 1;
      },
    ],
    [
      'unknown counts',
      (v: Record<string, unknown>) => {
        (v.counts as Record<string, unknown>).private = 1;
      },
    ],
    [
      'wrong filtered count',
      (v: Record<string, unknown>) => {
        v.filtered_count = 0;
      },
    ],
    [
      'invalid cursor',
      (v: Record<string, unknown>) => {
        v.next_cursor = 'private?token';
      },
    ],
  ] as const)('rejects %s without trusting arbitrary payload', (_name, change) => {
    const value = page() as unknown as Record<string, unknown>;
    change(value);
    expect(() => parseIncidentPage(value, 'fixture', 'all')).toThrow(IncidentApiError);
  });
  it.each([
    [
      'future microsecond',
      (r: IncidentRow) => {
        r.recorded_at = '2026-10-16T08:00:00.000101Z';
      },
    ],
    [
      'invalid day',
      (r: IncidentRow) => {
        r.detected_at = '2026-02-30T07:30:00Z';
      },
    ],
    [
      'reversed detection',
      (r: IncidentRow) => {
        r.detected_at = '2026-10-16T06:00:00Z';
      },
    ],
    [
      'future source',
      (r: IncidentRow) => {
        r.source_occurred_at = '2026-10-16T07:30:00.000001Z';
      },
    ],
    [
      'truthy terminal',
      (r: IncidentRow) => {
        r.history_terminal = 1 as unknown as boolean;
      },
    ],
    [
      'zero version',
      (r: IncidentRow) => {
        r.version = 0;
      },
    ],
    [
      'version past watermark',
      (r: IncidentRow) => {
        r.version = 101;
      },
    ],
    [
      'shared task',
      (r: IncidentRow) => {
        r.binding.source_scope = 'shared';
      },
    ],
    [
      'other scope identity',
      (r: IncidentRow) => {
        r.binding.instrument_id = 'XSHG:510300';
      },
    ],
    [
      'source id mismatch',
      (r: IncidentRow) => {
        r.binding.source_id = hashId(99);
      },
    ],
    [
      'source key mismatch',
      (r: IncidentRow) => {
        r.binding.source_key = 'backtest';
      },
    ],
    [
      'multiple snapshots',
      (r: IncidentRow) => {
        r.snapshot.monitor = { reason_code: 'INCIDENT_SOURCE_UNAVAILABLE' };
      },
    ],
    [
      'false task recovery',
      (r: IncidentRow) => {
        r.state = 'recovered';
      },
    ],
    [
      'nested nonUTC',
      (r: IncidentRow) => {
        r.snapshot.task!.occurred_at = '2026-10-16T15:00:00+08:00';
      },
    ],
    [
      'unknown nested field',
      (r: IncidentRow) => {
        Object.assign(r.snapshot.task!, { binding: 'private' });
      },
    ],
  ] as const)('rejects row %s', (_name, change) => {
    const row = incident();
    change(row);
    expect(() => parseIncidentPage(page([row]), 'fixture', 'all')).toThrow(IncidentApiError);
  });
  it.each(['head', 'target', 'request', 'clock', 'version'] as const)(
    'rejects bad acknowledgement %s',
    (kind) => {
      const row = acknowledged();
      if (kind === 'head') row.acknowledgement!.event_id = hashId(7);
      if (kind === 'target') row.acknowledgement!.acknowledged_event_id = row.event_id;
      if (kind === 'request') row.acknowledgement!.request_id = REQUEST_ID.toUpperCase();
      if (kind === 'clock') row.acknowledgement!.acknowledged_at = row.detected_at;
      if (kind === 'version') row.version = 1;
      expect(() => parseIncidentPage(page([row]), 'fixture', 'all')).toThrow(IncidentApiError);
    },
  );
  it('never exposes acknowledged heads in the unacknowledged filter', () => {
    const value = page([acknowledged()]);
    value.filtered_count = 0;
    expect(() => parseIncidentPage(value, 'fixture', 'unacknowledged')).toThrow(IncidentApiError);
  });
  it('keeps a fixed watermark across pages even if the current source later changes', () => {
    expect(
      parseIncidentPage(lastPage(), 'fixture', 'unacknowledged', continuation()).items,
    ).toHaveLength(1);
  });
  it.each(['clock', 'watermark', 'counts', 'duplicate', 'reorder', 'cursor'] as const)(
    'rejects cross-page %s',
    (kind) => {
      const value = lastPage();
      if (kind === 'clock') value.checked_at = '2026-10-16T08:00:00.000101Z';
      if (kind === 'watermark') value.watermark++;
      if (kind === 'counts') {
        value.counts.total++;
        value.counts.open++;
        value.counts.unacknowledged++;
        value.filtered_count++;
      }
      if (kind === 'duplicate') value.items = [incident(1)];
      if (kind === 'reorder') value.items[0].first_detected_at = '2026-10-16T07:30:00.000001Z';
      if (kind === 'cursor') value.next_cursor = 'cGFnZS0y';
      expect(() => parseIncidentPage(value, 'fixture', 'unacknowledged', continuation())).toThrow(
        IncidentApiError,
      );
    },
  );
  it.each(['binding', 'scope', 'outcome', 'clock', 'profile', 'false recovery'] as const)(
    'rejects incoherent scan %s',
    (kind) => {
      const row = scanRow(),
        scan = row.snapshot.scan!;
      if (kind === 'binding') row.binding.source_id = hashId(4);
      if (kind === 'scope') scan.item.execution_scope = 'fixture';
      if (kind === 'outcome') scan.item.outcome = 'dispatch_errors';
      if (kind === 'clock') scan.item.last_scan = '2026-10-16T07:30:00.000001Z';
      if (kind === 'profile') scan.cycle_started_at = null;
      if (kind === 'false recovery') row.state = 'recovered';
      expect(() => parseIncidentPage(page([row]), 'fixture', 'all')).toThrow(IncidentApiError);
    },
  );
});
describe('incident transport and acknowledgement identity', () => {
  it('uses only a no-store GET with a fixed limit and supplied abort signal', async () => {
    const fetch = vi.fn().mockResolvedValue(json(page()));
    vi.stubGlobal('fetch', fetch);
    const signal = new AbortController().signal;
    await getIncidents('fixture', 'unacknowledged', signal);
    expect(fetch).toHaveBeenCalledWith(
      '/api/v1/system/incidents?scope=fixture&status=unacknowledged&limit=20',
      expect.objectContaining({ method: 'GET', cache: 'no-store', signal }),
    );
    expect(fetch.mock.calls[0][1].body).toBeUndefined();
  });
  it.each([403, 404])(
    'preserves HTTP %i on HTML or empty errors and never exposes raw body',
    async (status) => {
      vi.stubGlobal(
        'fetch',
        vi
          .fn()
          .mockResolvedValue(
            new Response(status === 403 ? '<html>private</html>' : null, { status }),
          ),
      );
      await expect(getIncidents('fixture', 'all')).rejects.toMatchObject({ status });
      expect(incidentError(new IncidentApiError('private', status))).not.toContain('private');
    },
  );
  it('rejects successful malformed JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('private', { status: 200 })));
    await expect(getIncidents('fixture', 'all')).rejects.toMatchObject({
      status: 502,
      code: 'INVALID_RESPONSE',
    });
  });
  it('posts exact identity with no abort signal or optimistic local update', async () => {
    const fetch = vi.fn().mockResolvedValue(json(receipt()));
    vi.stubGlobal('fetch', fetch);
    const result = await acknowledgeIncident('fixture', incident(), REQUEST_ID);
    expect(result).toEqual(receipt());
    expect(fetch).toHaveBeenCalledWith(
      `/api/v1/system/incidents/${incident().incident_id}/acknowledgements`,
      expect.objectContaining({ method: 'POST', credentials: 'same-origin', cache: 'no-store' }),
    );
    const init = fetch.mock.calls[0][1];
    expect(JSON.parse(init.body)).toEqual({
      scope: 'fixture',
      expected_event_id: incident().event_id,
      request_id: REQUEST_ID,
    });
    expect(init.signal).toBeUndefined();
    expect(init.headers.Origin).toBeUndefined();
  });
  it.each([
    'scope',
    'incident_id',
    'source_scope',
    'version',
    'event_id',
    'acknowledged_event_id',
    'request_id',
    'acknowledged_at',
    'extra',
  ] as const)('rejects receipt %s mismatch as unknown result', (key) => {
    const value = receipt() as unknown as Record<string, unknown>;
    value[key] =
      key === 'version'
        ? 9
        : key === 'acknowledged_at'
          ? '2026-10-16T06:00:00Z'
          : key === 'event_id'
            ? incident().event_id
            : 'private';
    expect(() =>
      parseAcknowledgeReceipt(value, incident(), {
        scope: 'fixture',
        expected_event_id: incident().event_id,
        request_id: REQUEST_ID,
      }),
    ).toThrow(IncidentApiError);
  });
  it('validates a microsecond receipt boundary without rounding', () => {
    const row = { ...incident(), recorded_at: CHECKED, detected_at: CHECKED };
    const value = { ...receipt(row), acknowledged_at: '2026-10-16T08:00:00.000099Z' };
    expect(() =>
      parseAcknowledgeReceipt(value, row, {
        scope: 'fixture',
        expected_event_id: row.event_id,
        request_id: REQUEST_ID,
      }),
    ).toThrow(IncidentApiError);
  });
  it.each(['scope', 'cursor', 'request'] as const)(
    'rejects invalid %s before any fetch',
    async (kind) => {
      const fetch = vi.fn();
      vi.stubGlobal('fetch', fetch);
      if (kind === 'scope')
        await expect(getIncidents('shared' as 'real', 'all')).rejects.toMatchObject({
          status: 422,
        });
      if (kind === 'cursor')
        await expect(
          getIncidents('fixture', 'all', undefined, { ...continuation(), cursor: 'not?cursor' }),
        ).rejects.toMatchObject({ status: 422 });
      if (kind === 'request')
        await expect(
          acknowledgeIncident('fixture', incident(), REQUEST_ID.toUpperCase()),
        ).rejects.toMatchObject({ status: 422 });
      expect(fetch).not.toHaveBeenCalled();
    },
  );
});
